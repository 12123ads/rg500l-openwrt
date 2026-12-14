"""Build an MT6890 B-slot update from official main packages and our board support."""

import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from rg500l import ROOT, layout, mtk, phy13, phy13_root, release
from rg500l import firmware as fw
from rg500l import rootfs as fs
from rg500l.rootfs import require

from . import verify
from .upstream import COMMIT as REV
from .upstream import HERE, SNAPSHOT, VERSION

WORK = ROOT / "work/upstream"
BASE = ROOT / "dist" / phy13.RUNNING_ZIP[:16] / (phy13.NAME + "_Matched")
NAME = "RG500L-EU_" + VERSION + "_AB256_B"

# Retain the Quectel boot, MTD, GPIO, serial, modem and web server integration.
KEEP = {
    "etc/fstab",
    "etc/config/usb",
    "etc/passwd",
    "etc/shadow",
    "etc/group",
    "etc/inittab",
    "etc/hotplug.json",
    "etc/rc.local",
    "etc/diag.sh",
    "etc/config/uhttpd",
    "etc/config/firewall",
    "etc/config/ucitrack",
    "etc/config/dropbear",
    "etc/config/rpcd",
    "etc/config/openssl",
    "etc/config/luci",
    "sbin/sysupgrade",
    "sbin/mtd",
    "sbin/ip",
    "sbin/firstboot",
    "etc/init.d/bootcount",
    "etc/rc.button/reset",
    "etc/rc.button/failsafe",
    "etc/uci-defaults/99_fwenv-store-ethaddr.sh",
    "etc/init.d/ubihealthd",
    "etc/uci-defaults/ubihealthd",
}


def overlay(source, root, *, upstream=False):
    for src in sorted(source.rglob("*")):
        rel = src.relative_to(source).as_posix()
        if upstream and (
            rel in KEEP
            or rel.startswith(("etc/board.d/", "lib/upgrade/", "etc/hotplug.d/firmware/"))
        ):
            continue
        if (
            upstream
            and rel.startswith("lib/preinit/")
            and not (root / rel).exists()
            and rel != "lib/preinit/82_config_generate"
        ):
            continue
        dst = root / rel
        require(dst.parent.resolve() == dst.parent, "linked parent: " + rel)
        if src.is_dir() and not src.is_symlink():
            require(not dst.is_symlink(), "linked directory: " + rel)
            dst.mkdir(exist_ok=True)
            continue
        if dst.is_symlink() or dst.is_file():
            dst.unlink()
        if src.is_symlink():
            dst.symlink_to(src.readlink())
        else:
            shutil.copy(src, dst)


def compose(root, packages):
    # Drop the static development archive and obsolete opkg user interface.
    for name in (root / "usr/lib/opkg/info/luci-app-opkg.list").read_text().splitlines():
        require(name.startswith(("/www/", "/usr/")) and ".." not in Path(name).parts, name)
        (root / name[1:]).unlink(missing_ok=True)
    for name in (
        "usr/lib/libre.a",
        "etc/uci-defaults/13_opkg_update",
        "etc/uci-defaults/20_migrate-feeds",
        "etc/uci-defaults/luci-i18n-opkg-zh-cn",
        "etc/uci-defaults/13_fix-group-user",
    ):
        (root / name).unlink(missing_ok=True)
    # Keep Quectel-only ABI dependencies private. OpenWrt programs keep the
    # snapshot loader, libgcc, libjson-c and the current ubus client.
    compat = root / "lib/rg500l"
    compat.mkdir()
    for lib in ("lib/libc.so", "lib/libgcc_s.so.1", "usr/lib/libjson-c.so.5", "lib/libsetlbf.so"):
        shutil.copy(root / lib, compat / Path(lib).name)
    overlay(packages, root, upstream=True)
    for program in (
        "sbin/adbd_usb",
        "usr/bin/ql_netd",
        "usr/bin/ql_ril_service",
        "usr/bin/ql_datacall",
    ):
        subprocess.run(
            [
                "patchelf",
                "--set-interpreter",
                "/lib/rg500l/libc.so",
                "--set-rpath",
                "/lib/rg500l",
                root / program,
            ],
            check=True,
        )
    overlay(HERE / "files", root)
    # Match this board's enabled USB ADB setting before usb.init starts.
    usb = root / "etc/config/usb"
    cfg = usb.read_text()
    adb = "config usb 'adb'\n"
    require(cfg.count(adb) == 1 and "service_adb_enable" not in cfg, "unexpected USB config")
    usb.write_text(cfg.replace(adb, adb + "\toption service_adb_enable '1'\n"))
    # Keep the vendor APN parser, but let SIM services finish asynchronously.
    init = root / "etc/init.d/mipc_wan.init"
    text = init.read_text()
    hook = 'check_sim "${plmn}" &'
    require(
        text.count(hook) == 1 and text.count("\tifup lan\n") == 1, "unexpected provisioning hook"
    )
    init.write_text(
        text.replace(hook, '. /lib/rg500l/sim.sh\n\t\trg500l_provision "$plmn" &').replace(
            "\tifup lan\n", ""
        )
    )
    # Upstream changed this script after the binary snapshot.
    bridge = "etc/uci-defaults/11_network-migrate-bridges"
    shutil.copyfile(HERE / "openwrt/package/base-files/files" / bridge, root / bridge)
    # Current preinit generates /tmp/board.json before the service sequence.
    (root / "lib/preinit/99_sysinfo").rename(root / "lib/preinit/03_rg500l")
    for name in ("etc/openwrt_release", "etc/openwrt_version", "usr/lib/os-release", "etc/banner"):
        path = root / name
        text = path.read_text()
        require(SNAPSHOT in text, "wrong snapshot: " + name)
        path.write_text(
            text.replace(SNAPSHOT, VERSION)
            .replace("mediatek/filogic", "mediatek/mt6890")
            .replace('OPENWRT_DEVICE_PRODUCT="Generic"', 'OPENWRT_DEVICE_PRODUCT="RG500L-EU"')
        )
    (root / "etc/rg500l-build").write_text(
        "OpenWrt main " + REV + "\nAPK snapshot " + SNAPSHOT + "\nMT6890 BSP Linux 5.15.150\n"
    )
    feeds = root / "etc/apk/repositories.d/distfeeds.list"
    feeds.write_text(
        "".join(line for line in feeds.read_text().splitlines(True) if "/targets/" not in line)
    )
    # No Filogic kernel packages. The local kernel package provides the matched drivers.
    require(
        (root / "etc/rc.d/S99zmtk_boot_done").resolve() == root / phy13_root.DONE, "confirmation"
    )
    require((root / "sbin/init").read_bytes() == (packages / "sbin/init").read_bytes(), "init")
    for f in (
        "sbin/procd",
        "sbin/netifd",
        "sbin/ubusd",
        "bin/busybox",
        "usr/bin/ucode",
        "sbin/uci",
        "usr/bin/openssl",
        "usr/sbin/nft",
    ):
        require(fw.digest(root / f) == fw.digest(packages / f), f)


def base_images():
    path = BASE.parent / (BASE.name + ".zip")
    require(fw.digest(path) == phy13.RUNNING_ZIP, "wrong A baseline")
    with zipfile.ZipFile(path) as archive:
        return {
            i: archive.read(BASE.name + "/" + layout.IMAGES[k]) for i, k in verify.SLOTS.items()
        }


def main():
    os.umask(0o022)
    base = base_images()
    boot, ubi = base[40], base[42]
    require(mtk.sha(boot).hex() == verify.BOOT_HASH, "boot input")
    require(
        mtk.sha(ubi).hex()
        == json.loads((ROOT / "port/mt6890/running.json").read_text())["rootfs_ubi"],
        "BSP",
    )
    with tempfile.TemporaryDirectory(dir=WORK) as td:
        temp = Path(td)
        sq = temp / "base.sqfs"
        sq.write_bytes(fw.squash_payload(ubi))
        root = temp / "root"
        fs.extract(sq, root)
        compose(root, WORK / "system")
        data, payload, digest = fs.pack(root, bytes(8) + (1797201928).to_bytes(4, "little"), temp)
        print("UBI", len(data), digest, flush=True)
        verify.system(temp / "check", boot)
        where = ROOT / "dist" / NAME / digest[:16]
        where.parent.mkdir(parents=True, exist_ok=True)
        if where.exists():
            # MTK RSA-PSS signatures use random salt. Reuse a verified release
            # only for the exact same payload, without overwriting it.
            previous = verify.images(where)
            require(previous[40] == boot and previous[42] == data, "release collision")
        else:
            signature = mtk.TestSigner(fw.KEYS).sign_pair(base[41], payload)
            out = temp / NAME
            out.mkdir(mode=0o700)
            for i, contents in ((40, boot), (41, signature), (42, data)):
                (out / layout.IMAGES[verify.SLOTS[i]]).write_bytes(contents)
            (out / "SHA256SUMS").write_text(release.checksums(out))
            verify.images(out)
            out.rename(where)
        # A three-file B update, never a generic sysupgrade or SPFT archive.
        old_mask = os.umask(0o077)
        try:
            release.archive(where.parent, where)
            (where.parent / (where.name + ".zip")).chmod(0o600)
        finally:
            os.umask(old_mask)
        (WORK / "release.path").write_text(str(where) + "\n")
        print("Release:", where)


if __name__ == "__main__":
    main()
