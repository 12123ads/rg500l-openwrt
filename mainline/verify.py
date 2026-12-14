"""Read-only checks for a signed, three-file MT6890 B release."""

import argparse
import gzip
import subprocess
import sys
import tempfile
from pathlib import Path

from rg500l import ROOT, layout, mtk, phy13_root, release, rootfs
from rg500l import firmware as fw
from rg500l.rootfs import require

from .upstream import COMMIT, HERE, VERSION

SLOTS = {40: "boot", 41: "rootfs_sig", 42: "rootfs"}
BOOT_HASH = "a1d6cd417659284239729c603c97c6e3fcb6020eb61b9560d4df13eb11f8c35e"
VENDOR_MOUNTS = {
    ("nvcfg", "nvcfg", "yaffs2"),
    ("nvdata", "nvdata", "yaffs2"),
    ("nvram", "nvram", "yaffs2"),
    ("protect1", "protect_f", "yaffs2"),
    ("protect2", "protect_s", "yaffs2"),
    ("mcf1", "mdota", "jffs2"),
    ("mcf2", "mdota2", "jffs2"),
}


def check_mounts(text, *, live=False):
    entries = []
    for line in text.splitlines():
        row = line.partition("#")[0].split()
        if len(row) < 4 or not row[1].startswith("/mnt/vendor/"):
            continue
        if live:
            require("rw" in row[3].split(","), "read-only vendor mount: " + row[1])
        entries.append(tuple(row[:3]))
    expected = {("/dev/block/" + dev, "/mnt/vendor/" + path, fs) for dev, path, fs in VENDOR_MOUNTS}
    require(len(entries) == len(expected) and set(entries) == expected, "vendor mount layout")


def images(pkg):
    require(pkg.is_dir() and not pkg.is_symlink(), "expected an extracted B release")
    require(set(release.listing(pkg)) == {layout.IMAGES[k] for k in SLOTS.values()}, "image list")
    require((pkg / "SHA256SUMS").read_text() == release.checksums(pkg), "release checksums")
    data = {i: (pkg / layout.IMAGES[k]).read_bytes() for i, k in SLOTS.items()}
    require(mtk.sha(data[40]).hex() == BOOT_HASH, "boot digest")
    mtk.segments(data[40], "boot")
    payload = fw.squash_payload(data[42])
    mtk.check_pair(data[41], payload, b"")
    rootfs.read_ubi(data[42], fresh=True)
    return data


def system(root, boot):
    check_mounts((root / "etc/fstab").read_text())
    require(COMMIT in (root / "etc/rg500l-build").read_text(), "source provenance")
    require(VERSION in (root / "etc/openwrt_release").read_text(), "wrong revision")
    require(
        (root / "etc/rc.d/S99zmtk_boot_done").resolve() == root / phy13_root.DONE, "confirmation"
    )
    require(
        (root / "etc/rc.d/S01rg500l_trial").resolve() == root / "etc/init.d/rg500l_trial", "trial"
    )
    otg = root / "etc/init.d/switch_otg_daemon"
    require(
        (root / "etc/rc.d/S13switch_otg_daemon").resolve() == otg
        and otg.stat().st_mode & 0o111
        and otg.read_bytes() == (HERE / "files/etc/init.d/switch_otg_daemon").read_bytes(),
        "USB role selection",
    )
    require((root / "lib/apk/db/installed").read_text().count("\nP:") == 106, "APK inventory")
    kernel = gzip.decompress(fw.board.kernel_info(boot)[1])
    phy13_root.verify_modules(kernel, root)
    subprocess.run([sys.executable, HERE / "check_elf.py", root], check=True)
    subprocess.run([ROOT / "scripts/smoke.sh", root], check=True)
    subprocess.run([HERE / "test-network.sh", root], check=True)


def verify(pkg):
    data = images(pkg)
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        squash = temp / "root.sqfs"
        squash.write_bytes(fw.squash_payload(data[42]))
        rootfs.extract(squash, temp / "check")
        system(temp / "check", data[40])
    print("PASS: B signatures, UBI layout, package inventory and offline boot checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    verify(parser.parse_args().package)
