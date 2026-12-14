"""Optional, read-only ADB check of the running A slot. No dumps are saved."""
import subprocess
import zipfile

from . import firmware as fw, mtk, phy13, phy13_boot, release, rootfs
from .rootfs import require

BOOT_ID = "cat /proc/sys/kernel/random/boot_id"
LAYOUT = ("cat /sys/class/mtd/mtd27/name /sys/class/mtd/mtd28/name /sys/class/mtd/mtd29/name "
          "/sys/class/ubi/ubi0/mtd_num /sys/class/ubi/ubi0_0/name")


def read(command):
    return subprocess.check_output(["adb", "exec-out", command], timeout=90)


def check_slot(cmdline, mapping):
    flags = cmdline.split()
    for flag in (b"bootslot=a", b"ubi.mtd=29"):
        key = flag.split(b"=")[0] + b"="
        require([f for f in flags if f.startswith(key)] == [flag], "not running from A / mtd29")
    require(mapping.split() == [b"boot_a", b"rootfs_sig_a", b"rootfs_a", b"29", b"rootfs"],
            "unexpected MTD or UBI layout")


def compare_slot(boot, signature, volume, reader=read):
    start = reader(BOOT_ID).strip()
    require(len(start) == 36, "cannot read boot ID")
    check_slot(reader("cat /proc/cmdline"), reader(LAYOUT))
    identity = phy13_boot.chip_id(reader("cat /sys/bus/nvmem/devices/mtk-devinfo0/nvmem"))
    require(phy13_boot.embedded_id(boot) == identity, "wrong device")
    for part, payload in ((27, boot), (28, signature)):
        pages = (len(payload) + rootfs.PAGE - 1) // rootfs.PAGE
        data = reader(f"dd if=/dev/mtd{part}ro bs=4096 count={pages} 2>/dev/null")
        require(len(data) == pages * rootfs.PAGE and data[:len(payload)] == payload,
                f"mtd{part} read failure or content mismatch")
    require(reader("cat /dev/ubi0_0") == volume, "read-only root volume mismatch")
    require(reader(BOOT_ID).strip() == start, "device rebooted during comparison")


def main():
    name = phy13.NAME + "_Matched"
    path = release.ARTIFACTS / phy13.RUNNING_ZIP[:16] / (name + ".zip")
    require(path.is_file() and fw.digest(path) == phy13.RUNNING_ZIP,
            "missing or changed running release: run make")
    with zipfile.ZipFile(path) as archive:
        boot, signature, ubi = (archive.read(name + "/" + phy13.TARGETS[part])
                                for part in ("boot_a", "rootfs_sig_a", "rootfs_a"))
    mtk.segments(boot, "boot")
    mtk.check_pair(signature, fw.squash_payload(ubi), b"")
    volume = rootfs.read_ubi(ubi, fresh=True)
    compare_slot(boot, signature, volume)
    print(f"PASS: A slot matches signed boot ({len(boot)} B), root signature "
          f"({len(signature)} B), and read-only UBI volume ({len(volume)} B)")


if __name__ == "__main__":
    main()
