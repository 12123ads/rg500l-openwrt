"""Preflight a first install from confirmed B without writing by default.

Ensure stable power and an independent recovery channel before writing. If a
partition write is interrupted, inspect A and use --restore-original-a from
confirmed B. Restore can be repeated and never schedules a trial.
"""
import argparse
import gzip
import hashlib
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

from kernel import trial
from kernel.mtk import require
from . import backup, disk, image, root, WORK

# The package and the snapshot are data, never a source of write destinations.
WRITE_ORDER = (29, 28, 27)
SLOTS = {29: "rootfs.ubi", 28: "root_ro.sig", 27: "boot-verified.img"}


def candidate(directory):
    require(directory.is_dir() and not directory.is_symlink(), "expected private installation directory")
    require({f.name for f in directory.iterdir()} == {*SLOTS.values(), "SHA256SUMS"},
            "unexpected package contents")
    require(all(p.is_file() and not p.is_symlink() for p in directory.iterdir()), "unexpected link")
    require(all(0 < (directory / name).stat().st_size <= backup.SIZES[n] for n, name in SLOTS.items()),
            "target partition overflow")
    parts = {n: (directory / name).read_bytes() for n, name in SLOTS.items()}
    checks = (directory / "SHA256SUMS").read_text().splitlines()
    expected = [f"{hashlib.sha256(parts[n]).hexdigest()}  {name}" for n, name in SLOTS.items()]
    require(sorted(checks) == sorted(expected), "wrong artifact digest")
    root_hash = root.verify(parts[29], parts[28])
    native = image.validated(parts[27], image.nand_tree(image.device_tree()))
    require(image.USB3_LAB not in native, "RAM-only USB3 kernel")
    image.check_kernel(native)
    require(native == (disk.KERNEL / "arch/arm64/boot/Image").read_bytes(), "unexpected kernel")
    initramfs = (disk.KERNEL / "usr/initramfs_inc_data").read_bytes()
    require(native.count(initramfs) == 1 and root_hash.encode() in gzip.decompress(initramfs),
            "boot and root volume are not bound")
    return parts


def recovery_manifest():
    directory = backup.ORIGINAL
    manifest = directory / "SHA256SUMS"
    require(directory.is_dir() and not directory.is_symlink()
            and manifest.is_file() and not manifest.is_symlink(), "unsafe recovery directory")
    lines = manifest.read_text().splitlines()
    expected = {f"mtd{i}" for i in backup.SIZES} | {"b-config.tar.gz"}
    entries = {}
    for line in lines:
        digest, _, name = line.partition("  ")
        require(re.fullmatch("[0-9a-f]{64}", digest) and name in expected and name not in entries,
                "invalid recovery manifest")
        entries[name] = digest
    require(entries.keys() == expected, "incomplete recovery manifest")
    # Also checks both original signed volumes, 22-clean, PMT, mirrored control
    # and the same pinned B boot that check_running binds to the live chip.
    backup.verify(directory)
    require(manifest.read_text().splitlines() == lines, "recovery manifest changed")
    with tarfile.open(directory / "b-config.tar.gz", "r:gz") as archive:
        require(any(item.isfile() and item.size and Path(item.name).parent == Path("etc/config")
                    for item in archive), "empty B configuration backup")
    return {i: entries[f"mtd{i}"] for i in backup.SIZES}


def check_mounts():
    # mountinfo also identifies mtdblock aliases (including /dev/root) by dev_t.
    # JFFS2 can instead report a named MTD source and an anonymous device number.
    tmp = []
    for line in trial.shell("cat /proc/self/mountinfo").splitlines():
        left, _, right = line.partition(" - ")
        fields, source = left.split(), right.split()
        require(len(fields) >= 6 and len(source) >= 3, "invalid mount information")
        require(fields[2] not in {"31:27", "31:28", "31:29"}
                and not re.fullmatch(r"(?:.*/)?(?:mtd(?:block)?[:@]?(?:27|28|29)(?:ro)?|"
                                     r"(?:mtd[:@])?(?:boot|rootfs_sig|rootfs)_a)", source[1]),
                "A partition mounted")
        if fields[4] == "/tmp":
            tmp.append(source[0])
    require(tmp == ["tmpfs"], "expected RAM staging on /tmp")


def guard(start, control):
    trial.guard(start, control)
    stats = ("name", "offset", "size", "writesize", "erasesize", "bad_blocks", "ecc_failures")
    attrs = trial.shell("cat " + " ".join("/sys/class/mtd/mtd28/" + s for s in stats)).split()
    require(attrs == ["rootfs_sig_a", str(0x13500000), "1048576", "4096", "262144", "0", "0"],
            "A root signature geometry or ECC")
    attached = trial.shell("cat /sys/class/ubi/ubi*/mtd_num").split()
    require("42" in attached and all(n.isdecimal() and int(n) not in WRITE_ORDER for n in attached),
            "A partition attached to UBI or B missing")
    # Verify the actual MTD device nodes as well as the partition names in sysfs.
    # Linux MTD char major 90, minors 2*n (write) and 2*n+1 (read-only).
    # The recovery BusyBox has no stat applet. In a non-tty exec-out session
    # ls -ln reports decimal device numbers and may sort its arguments.
    nodes = {f"/dev/mtd{i}{suffix}": 2*i+bit
             for i in WRITE_ORDER for bit, suffix in enumerate(("", "ro"))}
    for line in trial.shell("ls -ln " + " ".join(nodes)).splitlines():
        fields = line.split()
        require(len(fields) >= 8 and fields[0].startswith("c") and fields[4] == "90,"
                and fields[-1] in nodes and fields[5] == str(nodes[fields[-1]]),
                "unexpected A device node")
        del nodes[fields[-1]]
    require(not nodes, "missing A device nodes")
    check_mounts()


def padded_digest(data, size):
    require(0 < len(data) <= size, "bad partition payload")
    digest = hashlib.sha256(data)
    for off in range(len(data), size, 1 << 20):
        digest.update(b"\xff" * min(1 << 20, size - off))
    return digest.hexdigest()


def device_digest(i):
    path = f"/dev/mtd{i}ro"
    output = trial.shell(f"sha256sum {path}").split()
    require(len(output) == 2 and output[1] == path and re.fullmatch("[0-9a-f]{64}", output[0]),
            f"invalid readback mtd{i}")
    return output[0]


def write_partition(i, data, previous, start, ctrl, local):
    trial.check_host()
    require(i in WRITE_ORDER, "refusing non-A target")
    free = int(trial.shell("df -k /tmp | tail -n 1 | awk '{print $4}'"))
    require(free * 1024 > len(data) + (16 << 20), "not enough RAM for transfer")
    tmp = trial.shell("mktemp /tmp/rg500l.XXXXXXXX")
    require(re.fullmatch(r"/tmp/rg500l\.[a-zA-Z0-9]{8}", tmp), "unsafe temp path")
    try:
        local.write_bytes(data)
        subprocess.run([trial.DEV, "push", local, tmp], check=True)
        require(trial.shell("sha256sum " + tmp).split() == [hashlib.sha256(data).hexdigest(), tmp],
                "upload verification")
        require(device_digest(i) == previous, f"mtd{i} changed during transfer")
        guard(start, ctrl)
        print("Installing", SLOTS[i], "into", i, flush=True)
        trial.check_host()
        # The USB transport is selected afresh on each call. Bind the destructive
        # command itself to this boot, even if the connection changed after guard.
        trial.shell(f'test "$({trial.BOOT_ID})" = {start.decode()} && '
                    f"test -c /dev/mtd{i} && test ! -L /dev/mtd{i} && "
                    f"flash_erase -q /dev/mtd{i} 0 0 && nandwrite -q -p -k /dev/mtd{i} {tmp} && sync")
        guard(start, ctrl)
        print("PASS: wrote and synced", SLOTS[i], flush=True)
    finally:
        if trial.read(trial.BOOT_ID).strip() == start:
            trial.shell(f"rm -f {tmp}")


def install(*, write=False, restore=False, package=None, reuse=False):
    if write:
        trial.check_host()
    require(not (reuse and restore), "cannot reuse and restore")
    require(package is None or not restore, "cannot restore from a candidate")
    saved = recovery_manifest()
    if restore:
        parts = {i: (backup.ORIGINAL / f"mtd{i}").read_bytes() for i in WRITE_ORDER}
        for i, data in parts.items():
            require(len(data) == backup.SIZES[i] and hashlib.sha256(data).hexdigest() == saved[i],
                    f"recovery data changed on mtd{i}")
    else:
        parts = candidate(disk.OUTPUT if package is None else package)
    require(parts.keys() == set(WRITE_ORDER), "expected exactly the three A partitions")
    wanted = {i: padded_digest(parts[i], backup.SIZES[i]) for i in WRITE_ORDER}
    start = trial.read(trial.BOOT_ID).strip()
    require(re.fullmatch(rb"[a-f0-9-]{36}", start), "invalid boot id")
    ctrl = trial.control()
    guard(start, ctrl)
    trial.check_running()
    guard(start, ctrl)
    # B's overlay and the counters in misc can change. Only compare immutable
    # B partitions here; check_running checks the signed B volume separately.
    for i in (40, 41):
        require(device_digest(i) == saved[i], f"fallback differs from backup on mtd{i}")
    current = {i: device_digest(i) for i in WRITE_ORDER}
    if reuse:
        for i in WRITE_ORDER:
            require(current[i] == wanted[i], f"installed mtd{i} differs, refusing to reuse")
    elif not restore:
        for i in WRITE_ORDER:
            require(current[i] == saved[i],
                    f"unbacked changes on mtd{i}; inspect A before --restore-original-a")
    guard(start, ctrl)
    print("PASS: image set, fallback, recovery and A geometry", flush=True)
    if not write:
        return
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not reuse:
        with tempfile.TemporaryDirectory(dir=WORK) as stage:
            for i in WRITE_ORDER:
                # Interrupted installs recover via explicit restore. Never overwrite
                # an unknown A on the ordinary install path or rewrite recovered data.
                if current[i] == wanted[i]:
                    print("PASS: already matches", SLOTS[i], flush=True)
                    continue
                write_partition(i, parts[i], current[i], start, ctrl, Path(stage) / "image")
    guard(start, ctrl)
    if restore:
        print("PASS: original A restored. Remaining in confirmed B.")
        return
    trial.choose_a(ctrl)
    require(trial.read(trial.BOOT_ID).strip() == start, "boot changed before reboot")
    subprocess.run([trial.DEV, "reboot"], check=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--check-installed-a", action="store_true",
                       help="read-only comparison against the complete signed candidate")
    group.add_argument("--install-a-and-trial", action="store_true")
    group.add_argument("--restore-original-a", action="store_true")
    opts = p.parse_args()
    install(write=opts.install_a_and_trial or opts.restore_original_a,
            restore=opts.restore_original_a, reuse=opts.check_installed_a)
