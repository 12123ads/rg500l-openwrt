"""Run two authenticated AB256 upgrades only on an isolated QEMU NAND."""
import argparse
from dataclasses import replace
import gzip
import os
from pathlib import Path
import secrets
import subprocess
import tempfile

from firmware import HERE, TOP, WORK, abupdate, fullimage, migrate, ubi, ubiprobe, upgrade
from firmware.full import install
from firmware.sim.expanded import LINUX
from kernel.mtk import require

GFH = "44e0f2f892464987cd42d4cc1631cec6c2845b95a7c1d2bd9dba02a2cc577451"
# Preserve physical boundaries of misc and each boot / signature / rootfs.
# Coalesce untouched regions to stay within Linux nandsim's 32-partition limit.
PEBS = (16, 8, 4, 4, 1076, 128, 4, 1024, 404, 128, 4, 1024, 272)


def selection(folder, record, slot):
    sample = bytes.fromhex("0200000000200000000000") + record
    result = subprocess.check_output(["qemu-arm", "./decide"], input=sample,
                                     cwd=folder, timeout=5)
    require(len(result) == 21 and result[:12] == b"loader_ext_" + slot.encode()
            and not result[-1], "unexpected loader decision")
    return result[12:20]


def preloader(folder, path):
    data = upgrade.read(path, 228500)
    require(fullimage.sha(data) == GFH, "unexpected preloader")
    (folder / "program").write_bytes(data)
    subprocess.run(["clang", "--target=armv7a-linux-gnueabi", "-fuse-ld=lld",
                    "-nostdlib", "-static", "-Wl,--build-id=none,-Ttext=0x201000",
                    "-Wl,--section-start=.state=0x117000,--section-start=.flag=0x238000",
                    TOP / "tests/preloader.S", "-o", "decide"],
                   cwd=folder, check=True, timeout=15)

    # Exercise the real selection and WDT reset-classification instructions.
    output = []
    for target, fallback in (("a", "b"), ("b", "a")):
        def slots(active, other):
            return bytes(active + other if target == "a" else other + active)

        source = slots([14, 0, 1, 0], [15, 0, 1, 0])
        pending = slots([15, 5, 0, 0], [14, 0, 1, 0])
        attempt = selection(folder, pending, target)
        rollback = selection(folder, attempt, fallback)
        require(attempt == slots([15, 6, 0, 0], [14, 0, 1, 0]) and
                rollback == slots([14, 6, 0, 0], [15, 1, 1, 0]), "rollback failed")
        confirmed = slots([15, 0, 1, 0], [14, 0, 1, 0])
        require(selection(folder, confirmed, target) == slots([15, 1, 1, 0], [14, 0, 1, 0]),
                "confirmed trial not selected")
        output.append((source, pending, attempt, rollback, confirmed))
    return output


def config(folder):
    original = {"etc/config/system": b"config system\n\toption hostname 'AB256-lab'\n",
                "etc/config/network": b"config interface 'lab'\n\toption proto 'none'\n",
                "etc/config/not_migrated": b"ignored\n"}
    source, target = folder / "config-in", folder / "config-out"
    migrate.write_output(source, migrate.encode(original))
    migrate.migrate(source, target)
    _, selected = migrate.decode(migrate.read_archive(target))
    require(selected == {k: v for k, v in original.items() if k in migrate.CONFIG_PATHS}
            and len(selected) == 2, "wrong migration allowlist")
    return selected


def checked(folder, candidates):
    key, pub = folder / "lab.key", folder / "lab.pub"
    subprocess.run([upgrade.USIGN, "-G", "-s", key, "-p", pub], check=True, timeout=10)
    results = []
    for active, bundle in zip(("b", "a"), candidates, strict=True):
        raw = bundle.sign(key)
        for i, (packet, current) in enumerate(((raw, bundle.slot), (raw[:-1], active),
                                                (raw[:512] + bytes([raw[512] ^ 1]) + raw[513:], active))):
            try:
                abupdate.verify(packet, pub, current)
            except ValueError:
                continue
            raise ValueError(f"accepted invalid bundle {i}")
        result = abupdate.verify(raw, pub, active)
        require(result == bundle, "authenticated contents changed")
        if result.slot == "a":
            bad = bytearray(result.media)
            bad[ubi.PAGE + 6] = 0
            try:
                replace(result, media=bytes(bad)).validate()
            except ValueError:
                pass
            else:
                raise ValueError("invalid layout accepted")
        results.append(result)
    return results


def exercise(folder, packages, decisions, files, *, peer=False):
    cc, env = ubiprobe.toolchain()
    usr = upgrade.HOST.parent.parent / install.TARGET / "usr"
    cmdline = ("console=ttyAMA0 panic=1 loglevel=4 rgtest=ab-" + secrets.token_hex(12) +
               " nandsim.id_bytes=0xad,0xa3,0x81,0x16,0x20 nandsim.overridesize=12"
               " nandsim.bch=12 nandsim.parts=" + ",".join(map(str, PEBS[:-1])))
    lines = [f'#define EXPECTED_CMD "{cmdline}\\n"',
             'static const unsigned sizes[] = {' + ','.join(map(str, PEBS)) + '};',
             'static const unsigned char transitions[2][5][8] = {']
    for records in decisions:
        lines.append("{" + ",".join("{" + ",".join(map(str, r)) + "}" for r in records) + "},")
    lines.extend(["};", "static const struct piece parts[2][3] = {"])
    if peer:
        require([b.slot for b in packages] == ["a", "b"], "wrong trial order")
        lines.insert(0, "#define PEER_TRIAL 1")
    cpio = [f"dir /{n} 755 0 0" for n in ("dev", "proc", "sys", "data")]
    cpio += ["nod /dev/console 600 0 0 c 5 1", f"file /init {folder}/init 755 0 0"]
    for candidate in packages:
        lines.append("{")
        for i, data in enumerate(candidate.parts()):
            label = f"{candidate.slot}{i}"
            (folder / label).write_bytes(data)
            lines.append(f'{{"/{label}",{len(data)},"{fullimage.sha(data)}"}},')
            cpio.append(f"file /{label} {folder}/{label} 400 0 0")
        lines.append("},")
    lines.extend(["};", "static const char *roots[] = {"])
    for candidate in packages:
        lines.append(f'"{fullimage.sha(ubi.root_volume(candidate.media))}",')
    lines.extend(["};", "static const struct piece configs[] = {"])
    for name, data in sorted(files.items()):
        require(name in migrate.CONFIG_PATHS, "unsafe config path")
        label = Path(name).name
        (folder / label).write_bytes(data)
        cpio.append(f"file /{label} {folder}/{label} 400 0 0")
        lines.append(f'{{"/{label}",{len(data)},"{fullimage.sha(data)}"}},')
    lines.append("};")
    (folder / "inputs.h").write_text("\n".join(lines) + "\n")
    subprocess.run([cc, "-std=gnu11", "-Os", "-static", "-Wall", "-Wextra", "-Werror",
                    "-I", folder, "-I", usr / "include", HERE / "sim/abinit.c",
                    "-L", usr / "lib", "-lmbedcrypto", "-o", folder / "init"],
                   env=env, check=True, timeout=30)
    (folder / "list").write_text("\n".join(cpio) + "\n")
    archive = subprocess.check_output([LINUX / "usr/gen_init_cpio", "-t", "0", folder / "list"])
    (folder / "rd").write_bytes(gzip.compress(archive, compresslevel=1, mtime=0))
    local = TOP / "work/qemu/usr"
    cmd = ["qemu-system-aarch64"]
    runenv = os.environ.copy()
    if (local / "bin/qemu-system-aarch64").is_file():
        cmd = [local / "bin/qemu-system-aarch64", "-L", local / "share/qemu"]
        runenv["LD_LIBRARY_PATH"] = str(local / "lib")
    cmd += ["-no-user-config", "-nodefaults", "-nographic", "-no-reboot", "-nic", "none",
            "-monitor", "none", "-serial", "stdio", "-machine", "virt,gic-version=3",
            "-cpu", "cortex-a55", "-m", "1536", "-kernel", LINUX / "arch/arm64/boot/Image",
            "-initrd", folder / "rd", "-append", cmdline]
    result = subprocess.run(cmd, cwd=folder, env=runenv, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=240)
    for line in result.stdout.splitlines():
        if line.startswith(b"RG-AB "):
            print(line.decode("ascii"))
    require(result.returncode == 0 and b"RG-AB PASS" in result.stdout and
            b"Kernel panic" not in result.stdout, result.stdout[-1300:].decode(errors="replace"))


def run(candidates, program):
    with tempfile.TemporaryDirectory(dir=WORK) as name:
        tmp = Path(name)
        packages = checked(tmp, candidates)
        print("PASS authenticated A and B, wrong target, signature, truncation and layout rejected")
        records = preloader(tmp, program)
        exercise(tmp, packages, records, config(tmp))


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for field in ("package", "fixed_boot", "original_b", "program"):
        parser.add_argument(field, type=lambda name: Path(name).absolute())
    args = parser.parse_args()
    run(abupdate.bundles(args.package, args.fixed_boot, args.original_b), args.program)
