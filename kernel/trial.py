"""Check an active, confirmed B before a one-attempt, boot_a-only diagnostic."""
import argparse
import hashlib
from pathlib import Path
import re
import shlex
import struct
import subprocess

from . import mtk, pack
from .mtk import require

DEV = pack.HERE / "device"
BOOT_ID = "cat /proc/sys/kernel/random/boot_id"
TRY_A = "0f0500000e000100"
PMT = "e12b4466cb8024855b4f4f9ae922cc60af1230ebc9371839dc827f1cb08970d5"
# Pin the verified rollback slot by content. No local B image or writable overlay is needed.
B_BOOT = "a1d6cd417659284239729c603c97c6e3fcb6020eb61b9560d4df13eb11f8c35e"
B_SIGNATURE = "625f07d0b6870c4b070b6a5f72f91e6fdf5e113dee7b68f9aa821ade90ac8e8c"
B_VOLUME = "9a973756afab046c9951d7b8d3bd8a7f98bd57eeda0309cab64f640adb56a941"
GEOMETRY = {
    3: ("misc", 0x00700000, 1 << 20),
    27: ("boot_a", 0x11500000, pack.BOOT_SIZE),
    29: ("rootfs_a", 0x13600000, 256 << 20),
    40: ("boot_b", 0x29b00000, 32 << 20),
    41: ("rootfs_sig_b", 0x2bb00000, 1 << 20),
    42: ("rootfs_b", 0x2bc00000, 256 << 20),
}


HOST_TAINT = Path("/proc/sys/kernel/tainted")


def check_host():
    # Linux TAINT_MACHINE_CHECK, BAD_PAGE, DIE and SOFTLOCKUP. An oops
    # may leave RCU and USB enumeration wedged even if adb still responds.
    value = HOST_TAINT.read_text().strip()
    require(value.isascii() and value.isdecimal(), "missing Linux host health data")
    require(not int(value) & ((1 << 4) | (1 << 5) | (1 << 7) | (1 << 14)),
            "host kernel fault; stop flashing, reboot host and verify again")


def read(cmd):
    return subprocess.check_output([DEV, "exec-out", cmd], timeout=185)


def shell(cmd):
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


def choose_a(previous):
    check_host()
    require(is_confirmed_b(previous) and control() == previous, "expected confirmed B")
    args = " ".join("1 " + TRY_A[i : i + 2] for i in range(0, 16, 2))
    # shell() runs its subshell in an && list, which suppresses errexit.
    # Run the vendor function unconditionally in a fresh shell so a failed
    # dd-nand stops the mirror loop even when the function masks its status.
    script = f"""
. /lib/functions.sh
. /lib/upgrade/platform.sh
. /lib/upgrade/bootctrl.sh
FLASH_TYPE=nand
set -e
before=$(get_bootctrl_string)
test "$before" = {previous}
set_bootctrl_string {args}
sync
after=$(get_bootctrl_string)
test "$after" = {TRY_A}
"""
    print(shell("sh -c " + shlex.quote(script)), flush=True)
    require(control() == TRY_A, "boot control readback")


def check_running():
    flags = read("cat /proc/cmdline").split()
    for value in (b"bootslot=b", b"ubi.mtd=42"):
        prefix = value.split(b"=")[0] + b"="
        require([f for f in flags if f.startswith(prefix)] == [value], "not running B")
    require(shell("cat /sys/class/ubi/ubi0_0/name") == "rootfs", "unexpected B root")
    boot = read("head -c 6407808 /dev/mtd40ro")
    require(hashlib.sha256(boot).hexdigest() == B_BOOT, "B boot differs")
    ids = re.findall(rb" androidboot[.]chipid=0x([0-9a-f]{32})\x00", mtk.boot_tree(boot))
    devinfo = read("cat /sys/bus/nvmem/devices/mtk-devinfo0/nvmem")
    require(len(devinfo) == 800, "invalid devinfo")
    chip = ("%08x%08x%08x%08x" % struct.unpack_from("<4I", devinfo, 48)).encode("ascii")
    require(ids == [chip], "wrong device")
    require(hashlib.sha256(read("head -c 3680 /dev/mtd41ro")).hexdigest() == B_SIGNATURE,
            "B root signature differs")
    require(hashlib.sha256(read("cat /dev/ubi0_0")).hexdigest() == B_VOLUME, "B root differs")
    require("r39359-16caa1fe55" in shell("cat /etc/openwrt_release"), "wrong release")
    shell("test -f /tmp/rg500l-boot-complete && grep -q ' /overlay ubifs rw,' /proc/mounts")
    print("PASS: running B matches verified boot, root signature and read-only volume")


def is_confirmed_b(ctrl):
    return bool(re.fullmatch(r"0e0[0-6]0[01]000f0[0-6]0100", ctrl))


def guard(start, ctrl):
    require(read(BOOT_ID).strip() == start and len(start) == 36, "boot changed")
    require(is_confirmed_b(ctrl) and control() == ctrl,
            "expected confirmed B")
    attached = shell("cat /sys/class/ubi/ubi*/mtd_num").split()
    require("42" in attached and "29" not in attached, "B missing or A mounted")
    require(shell("cat /sys/class/ubi/ubi0/mtd_num") == "42", "not B")
    for i, (name, offset, size) in GEOMETRY.items():
        attrs = ("name", "offset", "size", "writesize", "erasesize", "bad_blocks", "ecc_failures")
        values = shell("cat " + " ".join(f"/sys/class/mtd/mtd{i}/{k}" for k in attrs)).split()
        require(values == [name, str(offset), str(size), "4096", "262144", "0", "0"], name)
    require(shell("sha256sum /dev/mtd49ro").split()[0] == PMT, "unexpected partition table")


def run(write=False):
    return trial_image(pack.BOOT, pack.verify, write=write)


def trial_image(path, verify, *, write=False, reuse=False):
    if write:
        check_host()
    raw = path.read_bytes()
    verify(raw)
    start = read(BOOT_ID).strip()
    ctrl = control()
    guard(start, ctrl)
    check_running()
    guard(start, ctrl)
    print("PASS: confirmed B, idle A, PMT, geometry, ECC and signed candidate", ctrl)
    if not write:
        return
    if reuse:
        expected = hashlib.sha256(raw.ljust(pack.BOOT_SIZE, b"\xff")).hexdigest()
        require(shell("sha256sum /dev/mtd27ro").split()[0] == expected,
                "existing boot_a differs, refusing to reuse")
        print("PASS: existing boot_a matches", expected)
    else:
        tmp = shell("mktemp /tmp/rgkernel.XXXXXXXX")
        require(re.fullmatch(r"/tmp/rgkernel\.[a-zA-Z0-9]{8}", tmp), "tempfile")
        subprocess.run([DEV, "push", path, tmp], check=True)
        require(shell(f"sha256sum {tmp}").split()[0] == hashlib.sha256(raw).hexdigest(), "upload")
        guard(start, ctrl)
        check_host()
        shell(f"flash_erase -q /dev/mtd27 0 0 && nandwrite -q -p -k /dev/mtd27 {tmp} && sync")
        shell(f"rm -f {tmp}")
        print("PASS: wrote and synced boot_a")
    guard(start, ctrl)
    choose_a(ctrl)
    print("PASS: unconfirmed A, counter 5, confirmed B. Rebooting.")
    subprocess.run([DEV, "reboot"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-boot-a-and-reboot", action="store_true")
    run(parser.parse_args().write_boot_a_and_reboot)
