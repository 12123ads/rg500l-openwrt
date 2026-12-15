"""Build a signed boot-only transition and a separate, signed A-only upgrade.

The offline machine owns all signing keys. The clean OpenWrt export receives
the release public key, the existing ROM defaults and verified modem files.
Only the signed transition kernel embeds the new SquashFS. It must still
authenticate the pre-existing NAND root and keep its original UBIFS upper.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from kernel import mtk, pack
from kernel.mtk import require
from firmware import (HERE, TOP, WORK, disk, fullimage, image, install, mtdpolicy,
                      nandprobe, resident, root, stage, ubi, ubiprobe, upgrade, vendor)
from . import build, inputs

INITRD = "usr/rg-aonly.cpio.gz"
DRIVER = b"RG-AONLY guarded A targets"
DEFAULTS = ("etc/dropbear/authorized_keys", "etc/shadow",
            "etc/rg500l/eth0", "etc/rg500l/eth1", "etc/rg500l/host", "etc/rg500l/usb0")


def kernel_identity(boot):
    require(pack.PAGE < len(boot) < pack.BOOT_SIZE, "invalid boot size")
    length = mtk.u32(boot, 8)
    kernel = upgrade.inflate(boot[pack.PAGE:pack.PAGE + length], inputs.LIMIT)
    image.check_kernel(kernel)
    settings = set(image.image_config(kernel))
    required = {"CONFIG_INITRAMFS_FORCE=y", "CONFIG_WATCHDOG_SYSFS=y",
                "CONFIG_UBIFS_FS=y", "CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y",
                "CONFIG_WATCHDOG_OPEN_TIMEOUT=60", "CONFIG_MTD_UBI_BEB_LIMIT=20",
                "CONFIG_SYSCON_REBOOT_MODE=y", "CONFIG_REBOOT_MODE=y",
                "CONFIG_BLK_DEV_LOOP=y", "CONFIG_SQUASHFS_XZ=y",
                f'CONFIG_INITRAMFS_SOURCE="{INITRD}"'}
    forbidden = {"CONFIG_MTD_CMDLINE_PARTS=y", "CONFIG_MTD_PARTITIONED_MASTER=y",
                 "CONFIG_MTD_UBI_FASTMAP=y", "CONFIG_MTD_NAND_NANDSIM=y",
                 "CONFIG_CMDLINE_FORCE=y"}
    require(required <= settings and not settings & forbidden and DRIVER in kernel
            and ubiprobe.ENABLED not in kernel and ubiprobe.RESIDENT_ENABLED not in kernel,
            "unexpected production kernel")
    return fullimage.sha(kernel)


def previous():
    """Verify the paired known-good boot for boot-only recovery before building."""
    mtdpolicy.check_factory()
    parts = install.candidate(disk.OUTPUT)
    label = WORK / "log/resident-up-20261215060631/2"
    key = upgrade.read(label / "kernel.sha256", 80).decode("ascii").strip()
    checked = resident.load_boot(key, parts, mtdpolicy.load(resident.RESIDENT))
    require(checked == upgrade.read(label / upgrade.BOOT, pack.BOOT_SIZE), "recovery boot")
    layout = fullimage.load_layout()
    volume = ubi.root_volume(parts[layout.ubi_index], fresh=True)
    require(fullimage.sha(volume) == "625139d4d94742bef23c889022b24d20d592236221ab1ad244099518a08ca8f0",
            "unexpected deployed root")
    return volume, parts[layout.sig_index], checked


def seed(folder, public, volume):
    _, key = fullimage.public_key(public)
    (folder / "release.pub").write_bytes(key)
    defaults = folder / "defaults"
    defaults.mkdir(mode=0o700, exist_ok=True)
    with upgrade.memory(ubi.payload(volume)) as fd:
        for name in DEFAULTS:
            path = defaults / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(inputs._read(fd, name, 65536))
    stage.verify(vendor.RUNTIME)
    runtime = folder / "vendor"
    if not runtime.exists():
        shutil.copytree(vendor.RUNTIME, runtime, symlinks=True)
    stage.verify(runtime)
    shutil.copyfile(vendor.PRIVATE / "vendor.json", folder / "vendor.json")


def provision(cellular):
    """Called only from the clean, isolated source root."""
    from .install import put
    build.guard()
    require(os.environ.get("RG_FULL_PROFILE") == "aonly", "production export required")
    directory = mtdpolicy.private_dir(TOP.parent)
    files = upgrade.directory(image.TREE / "files")
    if cellular:
        vendor.PRIVATE.mkdir(mode=0o700, parents=True, exist_ok=True)
        put(vendor.PRIVATE / "vendor.json", upgrade.read(directory / "vendor.json", 1 << 20), 0o600)
        src = upgrade.directory(directory / "vendor")
        stage.verify(src)
        dst = files / "opt/rg500l/vendor"
        if not dst.exists():
            shutil.copytree(src, dst, symlinks=True)
        stage.verify(upgrade.directory(dst))
        return
    for name in DEFAULTS:
        data = upgrade.read(directory / "defaults" / name, 65536)
        if name == "etc/shadow":
            # New packages provide their own service accounts.
            admin, = [line for line in data.splitlines() if line.startswith(b"root:$6$")]
            template = upgrade.read(image.TREE / "package/base-files/files/etc/shadow", 65536)
            old, = [line for line in template.splitlines() if line.startswith(b"root:")]
            data = template.replace(old + b"\n", admin + b"\n")
            require(admin in data.splitlines(), "invalid root default")
        put(files / name, data, 0o644 if name.startswith("etc/rg500l/") else 0o600)
    (files / "etc/dropbear").chmod(0o700)
    (files / "etc/rg500l").chmod(0o755)


def prepare_kernel(linux, layout, ramdisk):
    require(layout == fullimage.load_layout(), "unexpected physical policy")
    native = image.kernel_dir() / "linux-6.18.67"
    subprocess.run(["cp", "-a", "--reflink=auto", native, linux], check=True)
    for name in ("pio", "ubi", "resident", "aonly"):
        subprocess.run(["patch", "-s", "-p1", "--batch", "--fuzz=0", "-i",
                        HERE / "nand" / f"mt6880-{name}.patch"], cwd=linux, check=True)
    drivers = linux / "drivers/mtd/nand/raw"
    with (drivers / "rg500l-parts.h").open("x") as header:
        for name, start, size, writable in layout.parts:
            header.write(f'{{ "{name}", {start}ULL, {start + size}ULL, {str(writable).lower()} }},\n')
    with (drivers / "rg500l-roles.h").open("x") as header:
        header.write(f"#define RG_BOOT_A {layout.boot_index}\n#define RG_SIG_A {layout.sig_index}\n"
                     f"#define RG_ROOTFS_A {layout.ubi_index}\n")
    (linux / INITRD).write_bytes(ramdisk)
    nandprobe.configure_probe(linux, INITRD)
    _, env = ubiprobe.toolchain()
    subprocess.run(["scripts/config", "-e", "BLK_DEV_LOOP", "--set-val", "BLK_DEV_LOOP_MIN_COUNT",
                    "8", "-e", "BLK_DEV_INITRD", "-e", "RD_GZIP", "-e", "INITRAMFS_COMPRESSION_GZIP",
                    "-d", "INITRAMFS_COMPRESSION_NONE"], cwd=linux, env=env, check=True)
    subprocess.run(["make", "-s", "olddefconfig"], cwd=linux, env=env, check=True)


def compile_images(folder, jobs):
    """Link both kernels to this build. No private signing material here."""
    from . import early
    from .install import check
    layout = fullimage.load_layout()
    check(image.TREE, layout, TOP.parent / "release.pub", False)
    squash = root.aligned_squash(upgrade.read(image.kernel_dir() / fullimage.SQUASH, ubi.ROOT_LIMIT))
    (folder / fullimage.SQUASH).write_bytes(squash)
    volume = squash.ljust(mtk.align(len(squash), ubi.LEB), b"\xff")
    old = upgrade.read(folder / "previous.volume", ubi.ROOT_LIMIT)
    linux = folder / "native"
    _, env = ubiprobe.toolchain()
    for bridge, expected, name in ((False, volume, "system"), (True, old, "bridge")):
        disk_bytes = early.initramfs(expected, squash, layout, bridge=bridge)
        if not linux.exists():
            prepare_kernel(linux, layout, disk_bytes)
        else:
            (linux / INITRD).write_bytes(disk_bytes)
        subprocess.run(["make", "-s", f"-j{jobs}", "Image"], cwd=linux, env=env, check=True)
        native = upgrade.read(linux / "arch/arm64/boot/Image", inputs.LIMIT)
        require(native.count(disk_bytes) == 1, "incorrect linked initramfs")
        (folder / name).write_bytes(native)


def signed_boot(native, volume, sig, squash, layout, *, bridge):
    from . import early
    image.check_kernel(native)
    key = fullimage.sha(native)
    dtb = early.tree(layout, key, volume, bridge=bridge)
    boot = image.sign(native, dtb)
    require(kernel_identity(boot) == key, "kernel mismatch")
    init = early.initramfs(volume, squash, layout, bridge=bridge)
    require(inputs.check_boot(boot, sig, volume, layout, dtb, init) == native, "boot mismatch")
    return boot


def package(folder, output, factory, secret, public):
    from . import spflash
    layout = fullimage.load_layout()
    old, old_sig, recovery = previous()
    require(old == upgrade.read(folder / "previous.volume", ubi.ROOT_LIMIT), "source root changed")
    squash = upgrade.read(folder / fullimage.SQUASH, ubi.ROOT_LIMIT)
    name, key = fullimage.public_key(public)
    require(key == upgrade.read(folder / "release.pub", 4096), "different release public key")
    revision, _ = inputs.inspect_root(squash, layout, name, key)
    require(revision == upgrade.VERSION and root.aligned_squash(squash) == squash, "bad system")
    with upgrade.memory(squash) as fd:
        for path in DEFAULTS:
            current = inputs._read(fd, path, 65536)
            expected = upgrade.read(folder / "defaults" / path, 65536)
            if path == "etc/shadow":
                current, = [row for row in current.splitlines() if row.startswith(b"root:")]
                expected, = [row for row in expected.splitlines() if row.startswith(b"root:")]
            require(current == expected, "unexpected unit identity")
    container, signature, _ = root.signed(squash)
    volume = ubi.root_volume(container, fresh=True)
    require(old != volume, "unchanged root")
    system = signed_boot(upgrade.read(folder / "system", inputs.LIMIT), volume, signature,
                         squash, layout, bridge=False)
    bridge = signed_boot(upgrade.read(folder / "bridge", inputs.LIMIT), old, old_sig,
                         squash, layout, bridge=True)
    require(system != bridge and system != recovery, "unexpected boot reuse")
    # Publish only a complete directory. Neither the UBI nor recovery boot is a
    # download target. The original signed recovery boot stays in its own archive.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage_dir = Path(tmp) / "release"
        stage_dir.mkdir(mode=0o700)
        export = stage_dir / "aonly"
        export.mkdir(mode=0o700)
        for path, data in ((upgrade.BOOT, system), (upgrade.SIG, signature),
                           (fullimage.SQUASH, squash)):
            (export / path).write_bytes(data)
        package_path = stage_dir / "sysupgrade.bin"
        digest = fullimage.pack(export, package_path, secret, public)
        require(fullimage.verify(package_path, public) == digest, "release verification")
        spflash.create(stage_dir / "spflash", bridge, factory, layout)
        spflash.verify(stage_dir / "spflash", bridge, layout)
        (stage_dir / "release.pub").write_bytes(key)
        files = sorted(path for path in stage_dir.rglob("*") if path.is_file())
        with (stage_dir / "SHA256SUMS").open("x") as stream:
            for path in files:
                stream.write(f"{fullimage.sha(upgrade.read(path, fullimage.LIMIT))}  "
                             f"{path.relative_to(stage_dir)}\n")
        require(not os.path.lexists(output), "output exists")
        stage_dir.rename(output)
    print("PASS: signed boot-only SP Flash package", fullimage.sha(bridge))
    print("PASS: RG500L A-only sysupgrade", digest)
    print("PASS: A-only root LEBs", layout.capacity(len(volume))[0])


def build_root(folder, public, jobs):
    old, _, _ = previous()
    seed(folder, public, old)
    (folder / "previous.volume").write_bytes(old)
    original = os.umask(0o022)
    try:
        src = build.sources(folder)
    finally:
        os.umask(original)
    # Avoid inheriting command-line variable overrides or the secret key path.
    env = {k: os.environ[k] for k in ("PATH", "HOME", "USER", "LANG", "TERM") if k in os.environ}
    env.update(TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1", LC_ALL="C",
               SOURCE_DATE_EPOCH=str(fullimage.EPOCH), JOBS=str(jobs),
               RG_FULL_PROFILE="aonly", RELEASE_PUBLIC=str(folder / "release.pub"))
    mirror = (image.TREE / "dl").as_uri() + ";https://sources.openwrt.org"
    fw_env = f"FW_ENV=SOURCE_DATE_EPOCH={fullimage.EPOCH} DOWNLOAD_MIRROR='{mirror}'"
    subprocess.run(["make", "firmware-build", "FW_PROFILE=cellular", f"FW_JOBS={jobs}", fw_env],
                   cwd=src, env=env, check=True, umask=0o022)
    subprocess.run(["python3", "-B", "-m", "firmware.full.production", "--kernels",
                    "--jobs", str(jobs)], cwd=src, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    phases = parser.add_mutually_exclusive_group()
    for flag in ("provision", "cellular", "kernels"):
        phases.add_argument("--" + flag, action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--jobs", type=int, default=8)
    for option in ("factory", "output", "secret-key", "public-key"):
        parser.add_argument("--" + option, type=Path)
    args = parser.parse_args()
    require(0 < args.jobs <= 128, "invalid job count")
    if args.provision or args.cellular:
        provision(args.cellular)
        return
    os.umask(0o077)
    if args.kernels:
        build.guard()
        require(os.environ.get("RG_FULL_PROFILE") == "aonly", "production profile required")
        compile_images(TOP.parent, args.jobs)
        return
    if not all((args.factory, args.output, args.secret_key, args.public_key)):
        parser.error("factory, output and explicit release keys required")
    output = args.output.absolute()
    upgrade.directory(output.parent)
    require(not os.path.lexists(output), "output exists")
    public = args.public_key.absolute()
    secret = args.secret_key.absolute()
    require(not (secret.lstat().st_mode & 0o077), "private release key required")
    challenge = os.urandom(32)
    upgrade.check_signature(challenge, upgrade.sign(challenge, secret), public)
    base = upgrade.directory(WORK) / "full"
    base.mkdir(exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix="run-", dir=upgrade.directory(base)) as tmp:
        folder = Path(tmp)
        build_root(folder, public, args.jobs)
        package(folder, output, args.factory.absolute(), secret, public)


if __name__ == "__main__":
    main()
