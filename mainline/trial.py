"""RG500L-EU only. Write the inactive B slot from a verified A, then start an unconfirmed trial."""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path

from rg500l import devicecheck, layout, mtk, phy13_boot, vendor
from rg500l import rootfs as fs
from rg500l.rootfs import require

from . import verify
from .image import base_images
from .upstream import HERE, VERSION
from .verify import SLOTS

DEV = HERE / "device"
TRY = "0e0001000f000000"
B = "0e0001000f000100"


def read(cmd):
    return subprocess.check_output([DEV, "exec-out", cmd], timeout=185)


def run(cmd):
    ret = read("( set -e; " + cmd + " ) && echo RG_DONE")
    require(ret.endswith(b"RG_DONE\n"), "device command failed: " + repr(ret[-450:]))
    return ret[:-8].decode().strip()


def control():
    return decode_control(read("dd if=/dev/mtd3ro bs=262144 count=4 2>/dev/null"))


def decode_control(data):
    require(len(data) == 1048576, "misc read")
    copies = [data[i + 2048 : i + 2064].hex() for i in range(0, len(data), 262144)]
    require(
        len(set(copies)) == 1 and copies[0].startswith("00414230ffffffff"),
        "boot control mirrors: " + str(copies),
    )
    return copies[0][16:]


def choose(previous, new):
    require(re.fullmatch("[0-9a-f]{16}", new) is not None, "invalid control data")
    require(control() == previous, "unexpected boot state")
    args = " ".join("1 " + new[i : i + 2] for i in range(0, 16, 2))
    # Vendor dd-nand preserves the rest of each erase block and updates all four copies.
    print(
        run(
            "set +e; . /lib/functions.sh; . /lib/upgrade/platform.sh; . /lib/upgrade/bootctrl.sh; FLASH_TYPE=nand; "
            f'test "$(get_bootctrl_string)" = {previous} || exit 1; set_bootctrl_string {args}; sync; '
            f'test "$(get_bootctrl_string)" = {new}'
        ),
        flush=True,
    )
    require(control() == new, "boot control readback")


def inspect(pkg):
    images = verify.images(pkg)
    require(
        phy13_boot.embedded_id(images[40])
        == phy13_boot.chip_id(read("cat /sys/bus/nvmem/devices/mtk-devinfo0/nvmem")),
        "chip",
    )
    pmt = vendor.partitions(vendor.DATA, None)
    for i, k in SLOTS.items():
        part = k + "_b"
        attrs = run(
            "cat "
            + " ".join(
                f"/sys/class/mtd/mtd{i}/{v}"
                for v in [
                    "name",
                    "offset",
                    "size",
                    "writesize",
                    "erasesize",
                    "bad_blocks",
                    "ecc_failures",
                ]
            )
        ).split()
        require(
            attrs == [part, *map(str, pmt[part]), "4096", "262144", "0", "0"]
            and 0 < len(images[i]) <= pmt[part][1],
            part + " layout or ECC",
        )
    return images


def can_update(state):
    return bool(re.fullmatch("0f0[0-6]01000e0[0-6]0[01]00", state))


def inactive():
    devicecheck.check_slot(read("cat /proc/cmdline"), read(devicecheck.LAYOUT))
    state = control()
    require(
        b"42" not in read("cat /sys/class/ubi/ubi*/mtd_num").split() and can_update(state),
        "B attached or A not confirmed",
    )
    return state


def preflight(pkg):
    verify.verify(pkg)
    inactive()
    base = base_images()
    devicecheck.compare_slot(base[40], base[41], fs.read_ubi(base[42], fresh=True), read)
    return inspect(pkg)


def flash(pkg):
    images = preflight(pkg)
    require(read(f"head -c {len(images[40])} /dev/mtd27ro") == images[40], "live boot mismatch")
    tmp = run("mktemp -d /tmp/rg500l.XXXXXXXX")
    require(re.fullmatch(r"/tmp/rg500l\.[A-Za-z0-9]+", tmp), "temporary path")
    for i, k in SLOTS.items():
        subprocess.run([DEV, "push", pkg / layout.IMAGES[k], f"{tmp}/{i}"], check=True)
        require(run(f"sha256sum {tmp}/{i}").split()[0] == mtk.sha(images[i]).hex(), "upload")
    for i in (42, 41, 40):
        inactive()
        print("Writing and checking mtd" + str(i), flush=True)
        run(f"flash_erase -q /dev/mtd{i} 0 0 && nandwrite -q -p -k /dev/mtd{i} {tmp}/{i} && sync")
        total = vendor.partitions(vendor.DATA, None)[SLOTS[i] + "_b"][1]
        expected = hashlib.sha256(images[i])
        for off in range(len(images[i]), total, 1048576):
            expected.update(b"\xff" * min(1048576, total - off))
        require(
            run(f"sha256sum /dev/mtd{i}ro").split()[0] == expected.hexdigest(), "partition readback"
        )
        require(run(f"cat /sys/class/mtd/mtd{i}/ecc_failures") == "0", "ECC")
        print("PASS: full partition", i, total, flush=True)
    run(f"rm -f {tmp}/40 {tmp}/41 {tmp}/42 && rmdir {tmp}")
    choose(inactive(), TRY)
    print("PASS: B trial scheduled, A remains successful", flush=True)
    subprocess.run([DEV, "reboot"], check=True)


def check_running(pkg):
    start = read(devicecheck.BOOT_ID).strip()
    require(len(start) == 36, "boot ID")
    flags = read("cat /proc/cmdline").split()
    for value in (b"bootslot=b", b"ubi.mtd=42"):
        prefix = value.split(b"=")[0] + b"="
        require([f for f in flags if f.startswith(prefix)] == [value], "not running B")
    require(
        run("cat /sys/class/ubi/ubi0/mtd_num /sys/class/ubi/ubi0_0/name").split()
        == ["42", "rootfs"],
        "unexpected B root",
    )
    images = inspect(pkg)
    for i in (40, 41):
        require(read(f"head -c {len(images[i])} /dev/mtd{i}ro") == images[i], f"mtd{i} differs")
    require(read("cat /dev/ubi0_0") == fs.read_ubi(images[42], fresh=True), "B root differs")
    require(VERSION in run("cat /etc/openwrt_release"), "wrong release")
    run("test -f /tmp/rg500l-boot-complete && grep -q ' /overlay ubifs rw,' /proc/mounts")
    require(read(devicecheck.BOOT_ID).strip() == start, "device rebooted")
    print("PASS: running B matches signed boot, root signature and read-only volume")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "trial-b", "verify-b"))
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    if args.action == "check":
        preflight(args.package)
        print("PASS: device, signatures, A active, B idle, geometry and ECC")
    elif args.action == "verify-b":
        check_running(args.package)
    else:
        flash(args.package)


if __name__ == "__main__":
    main()
