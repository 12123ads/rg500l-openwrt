"""Pack and independently inspect per-slot roots from the installed native OpenWrt tree."""
import os
import re
import stat
import subprocess

from kernel.mtk import require
from . import HERE, abrelease as ar, abtools, adb, fullimage, image, root, ubi, upgrade

TARGET_ROOT = image.TREE / "build_dir" / image.TARGET / "root-mediatek"
MODULE_DIR = "lib/modules/6.18.67"
PPE_MODULES = ("nf_conntrack.ko", "nf_flow_table.ko")
MODULE_PATHS = tuple(f"{MODULE_DIR}/{name}" for name in PPE_MODULES)
LOCAL_FILES = ("etc/dropbear/authorized_keys", "root/.ssh/authorized_keys", "etc/rg500l/macs",
               "etc/rg500l-trial", "lib/preinit/01_rg500l_trial", "etc/rg500l-test-version")
FORBIDDEN = (*LOCAL_FILES, "sbin/rgfull", "etc/rg500l/peer", "etc/rg500l/simulated",
             "usr/sbin/rg-abhealth", "etc/rg500l/release-keys")
REQUIRED = ("usr/sbin/dropbear", "usr/sbin/uhttpd", "www/luci-static/resources/luci.js",
            "sbin/upgraded", "usr/bin/fwtool", "usr/sbin/rg-ab", "bin/uclient-fetch",
            "opt/rg500l/vendor/usr/bin/mipc_wan_cli", "opt/rg500l/vendor/usr/bin/ql_datacall")
STOCK_EXEC = ("sbin/sysupgrade", "usr/libexec/validate_firmware_image", "lib/upgrade/stage2",
              "lib/upgrade/do_stage2", "sbin/procd", "etc/init.d/rg-identity")
STOCK = (*STOCK_EXEC, "lib/upgrade/fwtool.sh", "lib/upgrade/common.sh", "lib/upgrade/platform.sh",
         "etc/uci-defaults/99-rg500l-ppe", "lib/rg500l/config.sh", "www/luci-static/resources/view/system/flash.js",
         "usr/share/rpcd/acl.d/luci-mod-system.json")
AB_SCRIPTS = ("etc/init.d/rg-ab", "lib/rg500l/download-check")
TOOL_DIRS = ("usr/lib/rg-ab", "usr/lib/rg-ab/bin", "usr/lib/rg-ab/lib")
LINKS = {"etc/rc.d/S10rg-identity": "../init.d/rg-identity", "etc/rc.d/S99rg-ab": "../init.d/rg-ab"}


def root_files(public, expected):
    return {"etc/rg500l/model": (ar.MODEL, 0o600),
            "etc/rg500l/release": (expected, 0o444),
            "etc/rg500l/maintenance.pub": (upgrade.read(public, 4096), 0o444)}


PCIE_ENTRY = "usr/sbin/rg-pcie-trial"
PCIE_MODULES = ("drivers/phy/mediatek/phy-mtk-pcie.ko", "drivers/pci/controller/pcie-mediatek-gen3.ko")


def pcie_trial_files():
    entry = TARGET_ROOT / PCIE_ENTRY
    selected = re.findall(r'^/include/ "ports-pcie[0-3]\.dtsi"$', image.BOARD.read_text(), re.M)
    require(len(selected) <= 1 and bool(selected) == entry.is_file(),
            "PCIe board preset and installed maintenance entry disagree")
    if not selected:
        return {}
    script = upgrade.read(HERE / "target/pcie-trial.sh", 16384)
    require(entry.read_bytes() == script, "stale PCIe maintenance entry")
    linux = image.kernel_dir() / "linux-6.18.67"
    config = (linux / ".config.set").read_text().splitlines()
    require({"CONFIG_PHY_MTK_PCIE=m", "CONFIG_PCIE_MEDIATEK_GEN3=m"} <= set(config),
            "PCIe maintenance requires two native modules")
    reference = upgrade.read(TARGET_ROOT / MODULE_DIR / PPE_MODULES[0], 1 << 20)
    vermagic = re.search(rb"(?:^|\x00)(vermagic=6\.18\.67 [^\x00]+\x00)", reference)
    require(vermagic, "missing native module ABI")
    files = {PCIE_ENTRY: (script, 0o700)}
    for source in PCIE_MODULES:
        path = linux / source
        data = upgrade.read(path, 1 << 20)
        abtools.arm64(data)
        require(vermagic[1] in data and not (TARGET_ROOT / MODULE_DIR / path.name).exists(),
                "PCIe maintenance module ABI or search path mismatch: " + path.name)
        files["usr/lib/rg500l-pcie/" + path.name] = (data, 0o400)
    return files


def build_root(folder, public, expected, extras):
    directory = folder / "root"
    folder.mkdir()
    subprocess.run(["cp", "-a", "--reflink=auto", TARGET_ROOT, directory], check=True)
    for name in LOCAL_FILES:
        (directory / name).unlink(missing_ok=True)
    for rel in TOOL_DIRS:
        d = directory / rel
        d.mkdir(exist_ok=True)
        d.chmod(0o755)
    extras = extras | pcie_trial_files()
    for name, (data, mode) in (extras | root_files(public, expected)).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        upgrade.put(path, data, mode)
    for name, target in LINKS.items():
        link = directory / name
        if not link.is_symlink():
            link.symlink_to(target)
        require(os.readlink(link) == target, "wrong init link: " + name)
    # OpenWrt's image recipe supplies the console device as a SquashFS pseudo-file.
    output = folder / "root.sqfs"
    subprocess.run([upgrade.HOST / "mksquashfs4", directory, output, "-noappend", "-nopad",
                    "-root-owned", "-comp", "xz", "-Xpreset", "9", "-Xe", "-Xlc", "0",
                    "-Xlp", "2", "-Xpb", "2", "-b", "256k", "-no-xattrs", "-no-progress",
                    "-processors", "4", "-p", "/dev d 755 0 0", "-p", "/dev/console c 600 0 0 5 1"],
                   env=dict(os.environ, SOURCE_DATE_EPOCH=str(fullimage.EPOCH)), check=True)
    squash = root.aligned_squash(upgrade.read(output, 32 * ubi.LEB))
    with upgrade.memory(squash) as fd:
        check_release_root(fd, public, expected, extras)
    return squash


def check_release_root(fd, public, expected, extras=None):
    from . import abbuild

    supplied = extras if extras is not None else (abbuild.scripts() | abtools.files() | pcie_trial_files())
    files = supplied | root_files(public, expected)
    paths = {*STOCK, *MODULE_PATHS}
    for package in (HERE / "packages").glob("*/files"):
        paths.update(p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file())
    for name in paths:
        path = TARGET_ROOT / name
        mode = stat.S_IMODE(path.stat().st_mode)
        files[name] = (upgrade.read(path.resolve(), 4 << 20), mode)
    return _check_root(fd, files, current_scripts=True)


def check_signed_root(fd, public, expected):
    """Inspect a root whose complete volume signature and digest the caller has verified."""
    return _check_root(fd, root_files(public, expected), current_scripts=False)


def _check_root(fd, files, *, current_scripts):
    adb.check_root(fd, current_scripts=current_scripts)
    helpers = tuple(f"{abtools.PREFIX}/bin/{program}" for program in abtools.PROGRAMS)
    hook = "lib/preinit/02_default_set_state"
    entries = root.entries(fd, {hook, *helpers, *STOCK, *AB_SCRIPTS, *MODULE_PATHS, *files, *LINKS,
                                *REQUIRED, *FORBIDDEN, *TOOL_DIRS, "etc/shadow"})
    require(all(name not in entries for name in FORBIDDEN), "local identity or trial code in release")
    for name, target in LINKS.items():
        root.link(entries, name, target)
    for name in REQUIRED:
        root.regular_file(entries, name, minimum=2)
    require(entries["usr/sbin/rg-ab"][0] == "-rwx------", "wrong manager permissions")
    root.regular_file(entries, hook)
    for name in helpers:
        root.regular_file(entries, name, executable=True)
    for name in TOOL_DIRS:
        require(name in entries and entries[name][0] == "drwxr-xr-x",
                "wrong tool directory permissions: " + name)
    for name in (*STOCK, *AB_SCRIPTS, *MODULE_PATHS):
        root.regular_file(entries, name, executable=name in STOCK_EXEC or name in AB_SCRIPTS)
    for name, (data, mode) in files.items():
        root.regular_file(entries, name)
        require(entries[name][0] == stat.filemode(stat.S_IFREG | mode) and entries[name][1] == len(data)
                and root.read_file(fd, name, len(data)) == data, "changed installed file: " + name)
    for name in ("sbin/procd", *MODULE_PATHS):
        data = files[name][0] if name in files else root.read_file(fd, name, 4 << 20)
        abtools.arm64(data)
        if name == "sbin/procd":
            require(all(marker in data for marker in (b"/rom/lib/rg500l/download-check\0", b"reboot_download\0",
                        b"rg500l-download-started\0", b"/sbin/upgraded\0", b"UPGRADE_OPT_\0")),
                    "missing guarded native procd handler")
        else:
            require(b"vermagic=6.18.67 " in data, "wrong module ABI: " + name)
    return release_shadow(fd, entries)


def release_shadow(fd, index):
    root.regular_file(index, "etc/shadow", maximum=8192)
    shadow = root.read_file(fd, "etc/shadow", 8192)
    require(index["etc/shadow"][0] == "-rw-------" and
            len(re.findall(rb"^root:", shadow, re.M)) == 1 and
            re.search(rb"^root:\$6\$[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}:", shadow, re.M),
            "invalid release login")
    return shadow
