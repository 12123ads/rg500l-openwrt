"""Build a time-limited A boot for a previously initialized RG500L UBI.

Only the disposable QEMU media can be written here. The verified M4 package
and ubi-1 evidence are local inputs. No device connection or slot confirmation.
"""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile

from kernel.mtk import require
from . import (WORK, disk, image, install, mtdpolicy, persistcheck, persistusb, root,
               ubi, ubiprobe, ubitrial, upgrade)
from .sim import persistent

LAB = WORK / "persist-boot"
VERIFIED = b"RG-OVERLAY verified persistent trial"


def trial_volume(parts):
    volume = ubiprobe.fixed_volume(parts[29])
    # Enforce the immutable preinit timeout and disabled generic upgrade
    # independently of the write permissions of the experimental DT.
    upgrade.check_trial(root.aligned_squash(ubi.payload(volume)))
    return volume


def initramfs(folder, volume, *, simulated, policy=None, preinit=None):
    flags = ["-DSIMULATED"] if simulated else []
    marker = VERIFIED
    if policy is not None:
        require(not simulated, "resident init requires a physical boot")
        flags = ["-DRESIDENT", f"-DRESIDENT_WRITABLE_MASK={mtdpolicy.mask(policy)}"]
        marker = b"RG-OVERLAY verified resident"
        if preinit is None:
            preinit = ubiprobe.SRC / "01_rg500l_resident"
        script = upgrade.read(preinit, 16384)
    cc, env = ubiprobe.toolchain()
    user = image.TREE / "staging_dir/target-aarch64_cortex-a53_musl/usr"
    digest = hashlib.sha256(volume).hexdigest()
    init = folder / "init"
    subprocess.run([cc, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Os", "-static", "-s",
                    *flags, f'-DROOT_DIGEST="{digest}"',
                    f"-DROOT_BYTES={len(volume)}", "-I", user / "include", ubiprobe.SRC / "persistboot.c",
                    "-L", user / "lib", "-lmbedcrypto", "-o", init], check=True, env=env)
    lines = [f"dir /{d} 755 0 0" for d in ("dev", "proc", "sys", "data", "new", "bin", "lib")]
    lines += ["nod /dev/console 600 0 0 c 5 1", f"file /init {init} 755 0 0",
              "slink /lib/ld-musl-aarch64.so.1 libc.so 777 0 0"]
    if simulated:
        # BusyBox switch_root checks that /init is a regular file even with rdinit.
        lines.append("slink /persist init 777 0 0")
    if policy is not None:
        lines.append(f"file /resident-preinit {preinit} 444 0 0")
    # Use the exact BusyBox and libraries already authenticated inside M4.
    original = gzip.decompress((disk.KERNEL / "usr/initramfs_inc_data").read_bytes())
    rootfs = image.kernel_dir().parent / "root-mediatek"
    for path in ("bin/busybox", "lib/libc.so", "lib/libgcc_s.so.1"):
        data = (rootfs / path).read_bytes()
        require(data.startswith(b"\x7fELF") and original.count(data) == 1,
                "unverified switch_root dependency: " + path)
        local = folder / Path(path).name
        local.write_bytes(data)
        lines.append(f"file /{path} {local} 755 0 0")
    listing = folder / "init.list"
    listing.write_text("\n".join(lines) + "\n")
    archive = subprocess.check_output([disk.KERNEL / "usr/gen_init_cpio", "-t", "0", listing])
    binary = init.read_bytes()
    require(archive.count(binary) == 1 and digest.encode() in binary and marker in binary,
            "unexpected overlay initramfs")
    if policy is not None:
        require(archive.count(script) == 1, "wrong resident preinit")
    return gzip.compress(archive, mtime=0)


def load_boot(key, parts):
    """Accept only a signed boot bound to this exact trial DT, init and root."""
    require(re.fullmatch("[0-9a-f]{64}", key), "expected a pinned persistent kernel digest")
    boot = upgrade.read(LAB / key / "boot-verified.img", upgrade.LIMITS[upgrade.BOOT] - 1)
    kernel = image.validated(boot, ubiprobe.tree("persistent"))
    require(hashlib.sha256(kernel).hexdigest() == key, "wrong persistent kernel")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        ramdisk = initramfs(Path(tmp), trial_volume(parts), simulated=False)
        ubiprobe.check_kernel(kernel, ramdisk)
    return boot


def build(volume):
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        folder = Path(tmp)
        ramdisk = initramfs(folder, volume, simulated=False)
        kernel = ubiprobe.link_kernel(folder, ramdisk)
        key = hashlib.sha256(kernel).hexdigest()
        if not (LAB / key).exists():
            dtb = ubiprobe.tree("persistent")
            boot = image.sign(kernel, dtb)
            require(image.validated(boot, dtb) == kernel, "overlay boot verification failed")
            out = folder / "signed"
            out.mkdir()
            (out / "boot-verified.img").write_bytes(boot)
            out.rename(LAB / key)
        return key


def copy_state(state, raw, volume, evidence=None):
    """Copy only known, complete experiment media. Never give QEMU the originals."""
    with state.open("w+b") as out:
        if evidence is None:
            out.write(raw)
            for _ in range(ubiprobe.ROOT_END, ubi.ROOT_LIMIT // ubi.PEB):
                out.write(persistcheck.ERASED_PEB)
        else:
            ubitrial.check_evidence(upgrade.read(evidence / "console.log", 1 << 20), evidence.name)
            expected = upgrade.read(evidence / "mtd29.sha256", 128).decode("ascii").split()
            digest = hashlib.sha256()
            with upgrade.regular(evidence / "mtd29", ubi.ROOT_LIMIT) as src:
                for _ in range(ubi.ROOT_LIMIT // ubi.PEB):
                    block = src.read(ubi.PEB)
                    require(len(block) == ubi.PEB, "short experiment snapshot")
                    digest.update(block)
                    out.write(block)
                require(not src.read(1) and expected == [digest.hexdigest(), "mtd29"],
                        "experiment snapshot digest mismatch")
            out.seek(0)
            ubiprobe.verify_medium(out, raw, volume)
        out.write(volume)


def reject(state, init, folder, reason, *, before_attach):
    cmd, env, _, _ = persistent.guest_command(state, init, persistent.DEFAULT)
    result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, check=True, timeout=80)
    log = result.stdout
    (folder / (reason.replace(" ", "-") + ".log")).write_bytes(log)
    require(b"RG-OVERLAY " + reason.encode() in log and b"RG-OVERLAY FAIL" in log
            and VERIFIED not in log and b"Kernel panic" not in log
            and (b"ubi0: attaching" not in log) == before_attach,
            "unexpected rejection behavior: " + reason)
    print("PASS: rejected", reason, flush=True)


def exercise_marker(run, step):
    """Run the USB trial's actual UCI operations on the guarded QEMU guest."""
    if step == 3:
        run(persistent.GUARD + f"test ! -e /etc/config/{persistusb.CONFIG}")
        return
    boot_id = run("cat /proc/sys/kernel/random/boot_id").strip()
    for phase in {1: ("save",), 2: ("check", "clean")}[step]:
        script = persistusb.marker_script(phase, boot_id)
        require(script.count(upgrade.BOARD) == 1, "missing marker board guard")
        run(persistent.GUARD + script.replace(upgrade.BOARD, "linux,dummy-virt"))
        print("PASS: simulated UCI marker", phase, flush=True)


def simulate(raw, volume, evidence):
    logs = Path(tempfile.mkdtemp(dir=LAB, prefix="qemu-"))
    print("Private QEMU logs:", logs, flush=True)
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        folder = Path(tmp)
        init = folder / "initrd"
        init.write_bytes(initramfs(folder, volume, simulated=True))
        state = folder / "state"
        copy_state(state, raw, volume)
        reject(state, init, logs, "uninitialized", before_attach=True)
        copy_state(state, raw, volume, evidence / "seed")
        reject(state, init, logs, "probe pending", before_attach=False)
        copy_state(state, raw, volume, evidence / "verify")
        secret = secrets.token_hex(24)
        for step in (1, 2, 3):
            with state.open("rb") as stream:
                ubiprobe.verify_medium(stream, raw, volume)
                require(stream.read(len(volume) + 1) == volume, "trial reference changed")
            persistent.boot(state, init, step, secret, logs, marker=VERIFIED,
                            exercise=exercise_marker)
        with state.open("r+b") as out:
            out.seek(ubiprobe.ROOT_FIRST * ubi.PEB + 2 * ubi.PAGE)
            require(out.read(4) == b"hsqs", "unexpected physical root")
            out.seek(-4, os.SEEK_CUR)
            out.write(b"i")
        reject(state, init, logs, "root mismatch", before_attach=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--build", action="store_true")
    mode.add_argument("--verify", metavar="KERNEL_SHA256")
    parser.add_argument("--experiment", default="ubi-1", help="trusted local UBIFS trial label")
    args = parser.parse_args()
    os.umask(0o077)
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", args.experiment), "bad experiment label")
    LAB.mkdir(parents=True, exist_ok=True)
    require(LAB.resolve() == LAB, "unsafe persistent lab path")
    parts = install.candidate(disk.OUTPUT)
    key = args.verify
    if key is None:
        volume = trial_volume(parts)
        simulate(parts[29], volume, WORK / "log" / args.experiment)
        if args.build:
            key = build(volume)
    if key is not None:
        load_boot(key, parts)
        print("PASS: verified time-limited OpenWrt overlay kernel", key)


if __name__ == "__main__":
    main()
