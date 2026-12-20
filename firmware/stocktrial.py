"""Build the one-shot 300-second A-trial fallback for the stock 6.18.55 root.

The helper is a static AArch64 userland program started by
``/etc/init.d/rg-stock-trial`` at ``START=00`` after ``mount_root``.  It
validates the fixed AB256 layout, the signed stock-slot property/root marker,
UBI mtd29, the same-slot root/overlay and the 6.18.55 release, creates a
one-shot marker, releases ``/tmp/rg500l-slot.lock`` for the wait, and takes it
again at the deadline.  The deadline changes only the four misc control
records to the verified B-preferred/A-unconfirmed state unless A was confirmed
first.  A normal confirmed-A boot with retry 1..5 waits up to 300 s for this
boot's late ``S99zz-rg-stock-ready`` marker (READY 2 plus the 37-byte boot ID
file) and then clears only that A retry to 0, preserving priority/success and
every B field; retry 0 is left alone and a missing marker keeps the count.
``rg-stock-trial --confirm BOOT_ID`` takes the same lock and checks and writes
the confirmed A state once, before 240 s, only after READY 2 and the matching
late marker; it never reboots.

It never writes another partition and never uses WAN or LuCI.  Kernel or init
failures before ``START=00`` are outside this software timer; the Preloader
retry path and the separate ``stockrollback`` Bguard are not replaced.
"""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

from kernel.mtk import require
from . import HERE, WORK, mtdpolicy, stockrollback, ubiprobe

TRIAL_SECONDS = 300
CONFIRM_SECONDS = 240
CONFIRMED = "0f0001000e000100"
BINARY = "usr/libexec/rg-stock-trial"
INIT = "etc/init.d/rg-stock-trial"
RC = "etc/rc.d/S0000rg-stock-trial"
RC_TARGET = "../init.d/rg-stock-trial"
READY_RC = "etc/rc.d/S99zz-rg-stock-ready"
SOURCE = HERE / "stock/trial.c"
INIT_SOURCE = HERE / "stock/trial-init"
TRIAL = stockrollback.TRIAL
RETRY6 = stockrollback.RETRY6
TARGET = stockrollback.FALLBACK
SLOT_PROPERTY = "/proc/device-tree/chosen/rg500l,stock-slot"
ROOT_MARKER = "/etc/rg500l-stock/slot"
UBI_MTD = 29
KERNEL = "6.18.55"
GEOMETRY_COUNT = 50
LIMITS = (
    "The 300 s timer starts when S0000rg-stock-trial runs (START=00, after "
    "mount_root). A kernel hang, panic, initramfs failure or a boot that never "
    "starts rcS is not covered by this helper.",
    "If the helper is killed, exits early, or its init script never runs, "
    "no software fallback occurs; only the Preloader A retry/WDT path remains.",
    "Power loss or a NAND write/sync/readback error during the four-copy "
    "control write can leave mixed copies; the helper stops and never retries.",
    "The same-slot root/overlay and UBI mtd29 must be mounted; if any binding "
    "check fails, the helper stops without writing misc.",
    "The B-side automatic repair is not handled here; stockrollback Bguard "
    "must run separately on the confirmed B boot.",
    "A confirmed A makes the deadline timer exit without writing the fallback. "
    "The explicit --confirm path is never automatic and never reboots.",
    "On a normal confirmed-A boot, A retry 1..5 waits up to 300 s for READY 2 "
    "and this boot's /tmp/rg500l-stock-boot-complete marker before clearing "
    "only the A retry byte; a missing marker leaves the count unchanged. "
    "Retry 0 and retry 6 are not touched and do not wait; a write/sync/readback "
    "error stops without retrying.",
)


def _arm64(data):
    require(data[:7] == b"\x7fELF\x02\x01\x01" and data[18:20] == b"\xb7\x00",
            "expected little-endian ELF64 AArch64")
    return data


def _geometry_rows():
    source = SOURCE.read_text(encoding="ascii")
    rows = re.findall(r'\{"([a-z0-9_]+)", ([0-9]+), ([0-9]+)\},', source)
    return [(name, int(offset), int(size)) for name, offset, size in rows]


def _check_table():
    require(stockrollback.TRIAL == TRIAL and stockrollback.RETRY6 == RETRY6
            and stockrollback.FALLBACK == TARGET,
            "stockrollback control contract changed")
    stockrollback.check_trial()
    stockrollback.check_retry6()
    stockrollback.check_fallback()
    rows = _geometry_rows()
    require(len(rows) == GEOMETRY_COUNT and rows == mtdpolicy.geometry(),
            "trial.c partition table differs from the fixed AB256 layout")


def build():
    """Return the static AArch64 helper for StockRoot to install.

    The root/data LEB counts are not compiled in.  The helper reads them from
    the two big-endian u32 properties in the signed boot DTB and compares them
    with the live UBI volume table.
    """
    return _compile(SOURCE)


def confirm_running_binary():
    """Explicitly confirm a ready, still-running A after the trial deadline."""
    return _compile(HERE / "stock/confirm-running.c")


def _compile(source):
    _check_table()
    cc, env = ubiprobe.toolchain()
    env = dict(env, TMPDIR=str(WORK))
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stocktrial-") as name:
        folder = Path(name)
        target = folder / "rg-stock-trial"
        command = [cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror",
                   "-static", "-s", "-Wl,--build-id=none",
                   f"-DSTOCK_TRIAL_SECONDS={TRIAL_SECONDS}",
                   "-I", str(HERE / "nand"), str(source), "-o", str(target)]
        try:
            subprocess.run(command, cwd=folder, env=env, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=120)
        except subprocess.CalledProcessError as error:
            detail = error.stderr.decode("utf-8", "replace")[-500:] if error.stderr else ""
            raise ValueError("stock trial helper build failed: " + detail) from None
        data = target.read_bytes()
    require(len(data) <= 1 << 20, "unexpected stock trial helper size")
    return _arm64(data)


def init_script():
    """Return the START=00 init script added by StockRoot."""
    data = INIT_SOURCE.read_bytes()
    require(data.startswith(b"#!/bin/sh /etc/rc.common\n")
            and b"START=00\n" in data
            and b"/usr/libexec/rg-stock-trial" in data
            and b"procd_open_instance" not in data.lower()
            and b"USE_PROCD" not in data
            and b"S99zz-rg-stock-ready" in data
            and b"/tmp/rg500l-stock-boot-complete" in data,
            "unexpected stock trial init script")
    return data


def files():
    """Bytes and modes for StockRoot's two extra root files."""
    return {
        BINARY: (build(), 0o755),
        INIT: (init_script(), 0o755),
    }


def contract():
    """Fixed values and the early-boot limits StockRoot should report."""
    return {
        "trial_seconds": TRIAL_SECONDS,
        "confirm_seconds": CONFIRM_SECONDS,
        "control": {"trial": TRIAL, "retry6": RETRY6, "target": TARGET,
                    "confirmed": CONFIRMED, "b_success": 1,
                    "update_bytes": 0},
        "normal_boot": {
            "confirmed_retry": "1..5 clears only the A retry byte to 0",
            "retry0": "no write and no wait",
            "retry6": "no write and no wait",
            "waits_for": "READY 2 plus the late boot-ID marker",
            "max_wait": TRIAL_SECONDS,
            "preserve": "A priority/success/update bytes and all B bytes",
        },
        "confirm": {
            "usage": "rg-stock-trial --confirm BOOT_ID",
            "requires": "A unconfirmed (trial or retry6), READY 2, "
                        "matching late marker, uptime < 240 s",
            "target": CONFIRMED,
            "timer": "releases the slot lock while waiting; a confirmed A "
                     "makes the deadline exit without a write",
            "reboot": "never",
        },
        "slot": {"bootslot": "a", "ubi_mtd": UBI_MTD,
                 "device_tree": SLOT_PROPERTY,
                 "root_markers": ["/rom" + ROOT_MARKER, ROOT_MARKER]},
        "ubi": {"mtd": UBI_MTD,
                "selection": "the unique /sys/class/ubi/ubi*/mtd_num=29; "
                             "other UBI devices such as user_data are ignored"},
        "kernel": KERNEL,
        "geometry": {
            "partitions": GEOMETRY_COUNT,
            "table": "fixed compile-time",
            "source": "/chosen/rg500l,stock-root-lebs and "
                      "rg500l,stock-data-lebs, each a big-endian u32",
            "sum_max": 940,
            "data_min": 128,
            "actual": "must equal the live ubi*_0/_1 reserved_ebs",
        },
        "paths": {"binary": BINARY, "init": INIT, "rc": RC, "rc_target": RC_TARGET},
        "ready_rc": READY_RC,
        "ready_marker": {
            "path": "/tmp/rg500l-stock-boot-complete",
            "content": "36-character current boot ID plus newline",
            "mode": "0600 root regular file",
            "writer": "S99zz-rg-stock-ready boot() after .fs_state=2",
        },
        "extra": "StockRoot owns the S0000 and S99zz symlinks and the "
                 "same-slot root marker",
        "limits": LIMITS,
        "covered_early_boot": False,
    }


if __name__ == "__main__":
    print(contract())
