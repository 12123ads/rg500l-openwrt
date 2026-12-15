"""One-shot USB maintenance from the verified first resident A to the original B."""
import argparse
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from kernel import trial
from kernel.mtk import require
from . import (WORK, backup, install, migrate, mtdpolicy, nfitrial, persistusb, resident,
               residentaccept, residentstate, residentupgrade, residentusb, ubi,
               ubiprobe, upgrade)

_BEFORE = "0f0101000e000100"
_AFTER = residentupgrade._RETURNB_CTRL
_MARK = residentupgrade._RETURNB_STARTED
_HELPER_SHA256 = "5dce583804739b1bee68340346269c32d3a145260271b48a376c0369116b1578"
_FLAG = "--select-confirmed-b-and-reboot"

_STORAGE = r"""
test "$(cat /sys/class/ubi/ubi*/mtd_num)" = 29
test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29
test "$(cat /sys/class/ubi/ubi0/ro_mode)" = 0
test "$(cat /sys/class/ubi/ubi0_0/name)" = rootfs
test "$(cat /sys/class/ubi/ubi0_1/name)" = rootfs_data
test "$(cat /sys/class/ubi/ubi0_1/reserved_ebs)" = 916
test "$(cat /sys/class/ubi/ubi0_1/corrupted)" = 0
awk '$2=="/rom" && $1=="/dev/ubiblock0_0" && $3=="squashfs" && $4~/^ro,/ {r++}
     $2=="/overlay" && ($1=="ubi0:rootfs_data" || $1=="/dev/ubi0_1") &&
         $3=="ubifs" && $4~/^rw,/ {u++}
     $2=="/" && $3=="overlay" && $4~/^rw,/ {o++}
     END {exit !(r==1 && u==1 && o==1)}' /proc/mounts
"""
_ECC = r"""
for i in 3 27 28 29 40 41 42 49; do
    d=/sys/class/mtd/mtd$i
    for attr in bad_blocks ecc_failures corrected_bits; do
        test "$(cat "$d/$attr")" = 0
    done
done
"""
_TMP = r"""
test ! -L /tmp
awk '$5=="/tmp" {n++; ram=($(NF-2)=="tmpfs")}
     END {exit !(n==1 && ram)}' /proc/self/mountinfo
"""
_ABSENT = r"""
test ! -e /tmp/rg500l-returnb-started
test ! -L /tmp/rg500l-returnb-started
"""
_SWAPPED = r"""
exec 9</tmp/rg500l-slot.lock
flock -s 9
test "$(readlink /overlay/.fs_state)" = 2
test ! -e /tmp/rg500l-confirm-failed
test ! -L /tmp/rg500l-confirm-failed
test -f /tmp/rg500l-returnb-started
test ! -L /tmp/rg500l-returnb-started
test ! -e /tmp/rg500l-resident-state
test ! -L /tmp/rg500l-resident-state
for i in 0 1 2 3; do
    hexdump -v -s "$((i * 262144 + 2048))" -n 16 -e '16/1 "%02x"' /dev/mtd3
    echo
done
""" + _STORAGE + _ECC


def _compile():
    cc, build = ubiprobe.toolchain()
    staging = Path(build["STAGING_DIR"])
    with tempfile.TemporaryDirectory(dir=WORK) as folder:
        target = Path(folder) / "returnb"
        env = dict(TMPDIR=folder, HOME=folder, LC_ALL="C", STAGING_DIR=str(staging),
                   PATH=str(staging / "host/bin") + ":/usr/bin:/bin")
        subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static",
                        "-s", ubiprobe.SRC / "returnb.c", "-o", target], cwd=folder,
                       check=True, env=env, timeout=20, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        helper = upgrade.read(target, 1 << 20)
        require(hashlib.sha256(helper).hexdigest() == _HELPER_SHA256, "unverified helper")
        return helper


def _mounts(raw):
    require(raw.strip(), "missing mounts")
    for line in raw.splitlines():
        left, _, right = line.partition(" - ")
        fields, source = left.split(), right.split()
        require(len(fields) >= 6 and len(source) >= 3, "invalid mount")
        require(not re.fullmatch(r"31:(27|28|29|40|41|42)", fields[2])
                and not re.fullmatch(r"(?:.*/)?(?:mtd(?:block)?[:@]?(?:27|28|29|40|41|42)(?:ro)?|"
                                     r"(?:mtd[:@])?(?:boot|rootfs_sig|rootfs)_[ab])", source[1]),
                "raw slot mounted")


def _partitions(read, old):
    with _step("AB256 policy"):
        mtdpolicy.compare(old.policy, resident.parse_policy(read(resident.PROBE)))
    with _step("mounts and UBI layout"):
        _mounts(read("cat /proc/self/mountinfo"))
        require(read(_STORAGE + _ABSENT) == "", "storage")
    with _step("initial ECC"):
        require(read(_ECC) == "", "ECC")
    expected = {27: install.padded_digest(old.boot, backup.SIZES[27]),
                28: install.padded_digest(old.parts[28], backup.SIZES[28]),
                40: backup.digest(backup.ORIGINAL / "mtd40"),
                41: backup.digest(backup.ORIGINAL / "mtd41"), 49: trial.PMT}
    for index, digest in expected.items():
        node = f"/dev/mtd{index}ro"
        with _step(f"MTD {index} digest"):
            require(read(f"sha256sum {node}", timeout=180).split() == [digest, node],
                    "partition digest")
    # Never attach B. Only the read-only logical volume leaves the UBI decoder.
    with _step("B volume read"):
        raw = read("cat /dev/mtd42ro", binary=True, timeout=600)
        require(len(raw) == backup.SIZES[42], "short B partition")
    with _step("post-read ECC"):
        require(read(_ECC) == "", "post-read ECC")
    with _step("B logical root volume"):
        require(hashlib.sha256(ubi.root_volume(raw)).hexdigest() == trial.B_VOLUME, "B root")


def _helper(dev, hosts, boot, helper, *, swap):
    require(0 < len(helper) <= 1 << 20, "helper size")
    option, reply = ("--swap-priorities", b"swapped") if swap else ("--check", b"checked")
    script = residentaccept._head(boot) + _ABSENT + _STORAGE + _ECC + _TMP + f"""
changes=$(uci changes && printf .)
test "$changes" = .
umask 077
trap '' HUP
dir=$(mktemp -d /tmp/rg500l-returnb.XXXXXXXX)
trap 'rm -f "$dir/returnb"; rmdir "$dir"' EXIT
cat >"$dir/returnb"
sum=$(sha256sum "$dir/returnb")
test "${{sum%% *}}" = {hashlib.sha256(helper).hexdigest()}
chmod 0700 "$dir/returnb"
"$dir/returnb" {boot} {option}
"""
    result = residentusb.remote(dev, hosts, script, data=helper, timeout=90)
    if result.returncode and isinstance(result.stderr, bytes):
        line = re.fullmatch(rb"RG-RETURNB stopped at line ([1-9][0-9]{0,3}); do not retry\n",
                            result.stderr)
        if line:
            raise _Stopped(f"helper {option} line {int(line[1])}")
    require(result.returncode == 0 and result.stdout == b"RG-RETURNB " + reply + b"\n",
            "maintenance helper")


def _observe(dev, hosts, state):
    sample = residentusb.observe(dev, hosts)
    residentaccept._check(state, sample, old=False)
    require(sample["key"] == residentusb.INITIAL_KEY and sample["state"] == "legacy"
            and residentusb.is_confirmed(sample) and sample["ctrl"] == _BEFORE,
            "unexpected source")
    return sample["boot_id"]


@contextmanager
def _quiet_children():
    # ADB helpers inherit fd 2 even when Python's stderr is redirected.
    with open(os.devnull, "wb") as quiet, os.fdopen(os.dup(2), "wb") as saved:
        try:
            os.dup2(quiet.fileno(), 2)
            yield
        finally:
            os.dup2(saved.fileno(), 2)


def _verify_b(boot, stage, key, label):
    previous = boot.encode()
    current = nfitrial.wait_b(previous)
    require(current != previous, "no new boot")
    ctrl = trial.control()
    evidence = residentupgrade._returnb_digest(key, label, current, ctrl)
    install.guard(current, ctrl)
    trial.check_running()
    install.guard(current, ctrl)
    require(residentupgrade._returnb_marks() == {stage / _MARK}, "maintenance record changed")
    migrate.write_output(stage / residentupgrade._RETURNB_VERIFIED, evidence)


class _Stopped(Exception):
    """Only fixed stage names may reach the CLI."""


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "STOP: invalid maintenance arguments\n")


@contextmanager
def _step(name):
    try:
        yield
    except (*residentupgrade._INPUT_ERRORS, KeyboardInterrupt):
        raise _Stopped(name) from None


def _run(key, label, write):
    with _step("prepared record"):
        trial.check_host()
        state, old, _, pin, exports = residentupgrade.load_prepared(key, label)
        parent, stage = residentupgrade._paths(key, label)
        original = residentstate.label_dir(residentusb.INITIAL_KEY, residentupgrade.SOURCE_LABEL)
        hosts = stage / "known_hosts"

    def check_pin():
        require(residentupgrade._hosts(original / "known_hosts") == pin ==
                residentupgrade._hosts(hosts), "changed pin")

    def unused():
        residentupgrade._unused(parent)
        require(not residentupgrade._returnb_marks(), "maintenance already started")

    with _step("source A"):
        unused()
        check_pin()
        dev = residentaccept._link()
        boot = _observe(dev, hosts, state)
        read = residentupgrade._reader(dev, hosts, boot)
    with _step("storage"):
        _partitions(read, old)
    with _step("configuration"):
        require(residentupgrade._exports(read) == exports, "configuration drift")
    with _step("helper check"):
        helper = _compile()
        check_pin()
        _helper(dev, hosts, boot, helper, swap=False)
    with _step("final source checks"):
        check_pin()
        require(residentupgrade._exports(read) == exports, "configuration drift")
        require(_observe(dev, hosts, state) == boot, "changed boot")
        require(read("uci changes") == "", "uncommitted UCI changes")
        check_pin()
        unused()
        trial.check_host()
    if not write:
        print("PASS: verified A and offline B contents, no slot change")
        return

    with _step("priority swap"):
        residentaccept._once(stage, _MARK)
        _helper(dev, hosts, boot, helper, swap=True)
    with _step("control readback"):
        check_pin()
        heads = read(_SWAPPED)
        require(heads == ("00414230ffffffff" + _AFTER + "\n") * 4, "control mirrors")
    with _step("normal reboot"):
        trial.check_host()
        check_pin()
        require((stage / _MARK).is_file(), "missing host marker")
        command = residentaccept._head(boot) + "test -f /tmp/rg500l-returnb-started\nreboot\n"
        try:
            result = residentusb.remote(dev, hosts, command)
        except ConnectionError:
            # The reboot may have closed SSH. Only observe the new B boot.
            print("Reboot response lost. Checking B without retry.", flush=True)
        else:
            require(result.returncode == 0 and not result.stdout, "reboot failed")
    with _step("running B"):
        _verify_b(boot, stage, key, label)
    print("PASS: original B running, both slots confirmed")


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("key")
    parser.add_argument("label")
    parser.add_argument(_FLAG, action="store_true")
    try:
        args = parser.parse_args(argv)
        with _step("resident lock"), _quiet_children(), resident.exclusive():
            _run(args.key, args.label, args.select_confirmed_b_and_reboot)
    except _Stopped as error:
        print(f"STOP: {error}. Do not retry.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
