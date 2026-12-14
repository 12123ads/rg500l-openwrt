"""Check an active, confirmed B before a one-attempt, boot_a-only diagnostic."""
import argparse
import hashlib
import re
import subprocess
from pathlib import Path

from mainline import trial
from rg500l import devicecheck, vendor
from rg500l.rootfs import require
from . import pack

TRY_A = "0f0500000e000100"
PMT = "e12b4466cb8024855b4f4f9ae922cc60af1230ebc9371839dc827f1cb08970d5"


def guard(start, ctrl):
    require(trial.read(devicecheck.BOOT_ID).strip() == start and len(start) == 36, "boot changed")
    require(re.fullmatch(r"0e0[0-6]0[01]000f0[0-6]0100", ctrl) and trial.control() == ctrl,
            "expected confirmed B")
    require(b"29" not in trial.read("cat /sys/class/ubi/ubi*/mtd_num").split(), "A mounted")
    require(trial.run("cat /sys/class/ubi/ubi0/mtd_num") == "42", "not B")
    pmt = vendor.partitions(vendor.DATA, None)
    for i, name in ((3, "misc"), (27, "boot_a"), (29, "rootfs_a"), (42, "rootfs_b")):
        attrs = ("name", "offset", "size", "writesize", "erasesize", "bad_blocks", "ecc_failures")
        values = trial.run("cat " + " ".join(f"/sys/class/mtd/mtd{i}/{k}" for k in attrs)).split()
        require(values == [name, *map(str, pmt[name]), "4096", "262144", "0", "0"], name)
    require(trial.run("sha256sum /dev/mtd49ro").split()[0] == PMT, "unexpected partition table")


def run(write=False):
    raw = pack.BOOT.read_bytes()
    pack.verify(raw)
    start = trial.read(devicecheck.BOOT_ID).strip()
    ctrl = trial.control()
    guard(start, ctrl)
    trial.check_running(Path((pack.OUT.parent / "upstream/release.path").read_text().strip()))
    guard(start, ctrl)
    print("PASS: confirmed B, idle A, PMT, geometry, ECC and signed candidate", ctrl)
    if not write:
        return
    tmp = trial.run("mktemp /tmp/rgkernel.XXXXXXXX")
    require(re.fullmatch(r"/tmp/rgkernel\.[a-zA-Z0-9]{8}", tmp), "tempfile")
    subprocess.run([trial.DEV, "push", pack.BOOT, tmp], check=True)
    require(trial.run(f"sha256sum {tmp}").split()[0] == hashlib.sha256(raw).hexdigest(), "upload")
    guard(start, ctrl)
    trial.run(f"flash_erase -q /dev/mtd27 0 0 && nandwrite -q -p -k /dev/mtd27 {tmp} && sync")
    expected = hashlib.sha256(raw + b"\xff" * ((32 << 20) - len(raw))).hexdigest()
    require(trial.run("sha256sum /dev/mtd27ro").split()[0] == expected, "boot_a readback")
    trial.run(f"rm -f {tmp}")
    guard(start, ctrl)
    print("PASS: all 32 MiB of boot_a read back", expected)
    trial.choose(ctrl, TRY_A)
    print("PASS: unconfirmed A, counter 5, confirmed B. Rebooting.")
    subprocess.run([trial.DEV, "reboot"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-boot-a-and-reboot", action="store_true")
    run(parser.parse_args().write_boot_a_and_reboot)
