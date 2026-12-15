"""Build, stage and explicitly confirm a resident A boot from verified B."""
import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
from typing import NamedTuple

from kernel import trial
from kernel.mtk import require
from .residentcell import check_cellular
from . import (WORK, backup, bench, disk, image, install, mtdpolicy, nfitrial,
               persistimage, persisttrial, persistusb, residentaccept, residentstate,
               residentusb, ubiprobe, upgrade)

RESIDENT = WORK / "resident"
CLEAN = WORK / "log/persist-clean-1"
SNAPSHOT = "8260d14dc76df218d4d407d9869bb59df3073689c3d981e09f3c22396cd5a4cb"
NEIGHBOR = "e4e0c8bad39eb2b05930add6c56817324dc97040a54711b5f3435060946838e1"
CLEAN_RESULT = "8b4574118e430d8c0bbb6613f14a48f1e15f596de5bbc58cb3f6a6d16d2106e6"

# Count numbered nodes (not the mtdNro aliases), then visit in numeric order.
PROBE = r"""
set -- /sys/class/mtd/mtd[0-9] /sys/class/mtd/mtd*[0-9][0-9]
[ "$#" -eq 50 ] || exit 1
i=0
while [ "$i" -lt 50 ]; do
    d=/sys/class/mtd/mtd$i
    read -r name < "$d/name" && read -r offset < "$d/offset" &&
        read -r size < "$d/size" && read -r flags < "$d/flags" || exit 1
    printf '%s %s %s %s %s\n' "$i" "$name" "$offset" "$size" "$flags"
    i=$((i+1))
done
"""


@contextmanager
def exclusive():
    """Serialize resident operations on the private directory itself."""
    os.umask(0o077)
    upgrade.directory(WORK)
    RESIDENT.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(mtdpolicy.private_dir(RESIDENT), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("another resident operation is in progress") from None
        yield
    finally:
        os.close(fd)


def parse_policy(raw):
    lines = raw.splitlines()
    require(len(lines) == 50, "expected MTD metadata for mtd0 through mtd49")
    policy = []
    for i, line in enumerate(lines):
        fields = line.split()
        require(len(fields) == 5 and fields[0] == str(i)
                and re.fullmatch("[0-9]{1,10}", fields[2])
                and re.fullmatch("[0-9]{1,10}", fields[3])
                and re.fullmatch(r"(?:0x[0-9a-fA-F]{1,8}|0|[1-9][0-9]{0,9})", fields[4]),
                f"invalid MTD metadata at mtd{i}")
        flags = int(fields[4], 0)
        require(flags <= 0xffffffff, f"invalid flags at mtd{i}")
        policy.append([fields[1], int(fields[2]), int(fields[3]), bool(flags & 0x400)])
    return mtdpolicy.validate(policy)


def live_policy(start, ctrl):
    """Use the same authenticated B boot as trial.check_running or nfitrial.inspect."""
    require(re.fullmatch(rb"[a-f0-9-]{36}", start), "invalid B boot id")
    install.guard(start, ctrl)
    require(re.fullmatch(r"5\.15\.150(?:[-+][a-zA-Z0-9._+-]*)?", trial.shell("uname -r")),
            "expected the vendor 5.15.150 kernel on B")
    mtdpolicy.check_factory()
    policy = parse_policy(trial.shell(PROBE))
    install.guard(start, ctrl)
    return policy


def capture_policy():
    with exclusive():
        start = trial.read(trial.BOOT_ID).strip()
        ctrl = trial.control()
        trial.check_running()
        policy = live_policy(start, ctrl)
        mtdpolicy.save(RESIDENT, policy)
        return policy


def compile_confirm(folder):
    cc, env = ubiprobe.toolchain()
    target = folder / "confirm-a"
    subprocess.run([cc, "-std=gnu11", "-Os", "-Wall", "-Wextra", "-Werror", "-static", "-s",
                    ubiprobe.SRC / "confirm.c", "-o", target], check=True, env=env)
    return upgrade.read(target, 1 << 20)


def load_confirm(directory):
    """Return the exact bytes checked against a fresh build, never execute them here."""
    helper = upgrade.read(mtdpolicy.private_dir(directory) / "confirm-a", 1 << 20)
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        require(helper == compile_confirm(Path(tmp)), "resident confirmation helper mismatch")
    return helper


class _Package(NamedTuple):
    key: str
    parts: dict
    policy: list
    volume: bytes
    boot: bytes
    helper: bytes


def _verify_package(directory, key, parts, policy):
    mtdpolicy.compare(policy, mtdpolicy.load(directory))
    boot = upgrade.read(directory / upgrade.BOOT, upgrade.LIMITS[upgrade.BOOT] - 1)
    dtb = ubiprobe.tree("resident", policy=policy, kernel_sha256=key)
    kernel = image.validated(boot, dtb)
    require(hashlib.sha256(kernel).hexdigest() == key, "wrong resident kernel")
    volume = persistimage.trial_volume(parts)
    # Reproduce the first signed image with the exact preinit it shipped.
    preinit = None
    if key == residentusb.INITIAL_KEY:
        preinit = directory / "resident-preinit"
        require(hashlib.sha256(upgrade.read(preinit, 16384)).hexdigest() == residentusb.INITIAL_PREINIT,
                "wrong archived resident preinit")
    with tempfile.TemporaryDirectory(dir=WORK) as tmp:
        ramdisk = persistimage.initramfs(Path(tmp), volume, simulated=False, policy=policy,
                                         preinit=preinit)
        ubiprobe.check_kernel(kernel, ramdisk, policy=policy)
    return _Package(key, parts, policy, volume, boot, load_confirm(directory))


def load_boot(key, parts, policy):
    """Bind the signed boot, factory policy and confirmation helper to this candidate."""
    require(isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key),
            "expected a pinned resident kernel digest")
    return _verify_package(mtdpolicy.private_dir(RESIDENT) / key, key, parts, policy).boot


def build(policy):
    with exclusive():
        policy = mtdpolicy.validate(policy)
        mtdpolicy.compare(policy, mtdpolicy.load(RESIDENT))
        parts = install.candidate(disk.OUTPUT)
        volume = persistimage.trial_volume(parts)
        with tempfile.TemporaryDirectory(dir=RESIDENT) as tmp:
            folder = Path(tmp)
            ramdisk = persistimage.initramfs(folder, volume, simulated=False, policy=policy)
            kernel = ubiprobe.link_kernel(folder, ramdisk, policy=policy)
            key = hashlib.sha256(kernel).hexdigest()
            destination = RESIDENT / key
            if os.path.lexists(destination):
                load_boot(key, parts, policy)
            else:
                out = folder / "signed"
                out.mkdir(mode=0o700)
                mtdpolicy.save(out, policy)
                compile_confirm(out)
                dtb = ubiprobe.tree("resident", policy=policy, kernel_sha256=key)
                with (out / upgrade.BOOT).open("xb") as stream:
                    stream.write(image.sign(kernel, dtb))
                # Publish the three files together only after independent revalidation.
                _verify_package(out, key, parts, policy)
                out.rename(destination)
            return key


def _candidate(directory):
    # install.candidate checks filenames, hashes, signatures and boot/root binding.
    for path in mtdpolicy.private_dir(directory).iterdir():
        require(path.lstat().st_nlink == 1, "linked installation input")
    return install.candidate(directory)


def _package(key):
    return _verify_package(RESIDENT / key, key, _candidate(disk.OUTPUT),
                           mtdpolicy.load(RESIDENT))


def _check_copy(directory, package):
    require(upgrade.read(directory / "kernel.sha256", 65) == (package.key + "\n").encode(),
            "wrong saved candidate digest")
    require(_candidate(directory / "install") == package.parts, "installation package changed")
    mtdpolicy.compare(package.policy, mtdpolicy.load(directory))
    require(upgrade.read(directory / upgrade.BOOT, upgrade.LIMITS[upgrade.BOOT] - 1) == package.boot
            and upgrade.read(directory / "confirm-a", 1 << 20) == package.helper,
            "saved resident boot or helper differs from verified build")


def _pin(directory, package):
    bench.pin_package(directory)
    mtdpolicy.save(directory, package.policy)
    for name, data in (("kernel.sha256", (package.key + "\n").encode()),
                       (upgrade.BOOT, package.boot), ("confirm-a", package.helper)):
        with (directory / name).open("xb") as out:
            out.write(data)
    _check_copy(directory, package)


def _baseline(package, saved):
    want = {i: install.padded_digest(package.parts[i], backup.SIZES[i]) for i in (27, 28)}
    result = upgrade.read(mtdpolicy.private_dir(CLEAN) / "result", 4096)
    require(hashlib.sha256(result).hexdigest() == CLEAN_RESULT and
            result.decode("ascii").splitlines()[3:] == [
                "boot_a " + want[27], "rootfs_sig_a " + want[28], "MTD29 " + SNAPSHOT,
                "fallback mtd40 " + saved[40], "fallback mtd41 " + saved[41],
                "management PASS clean", "console PASS", "next snapshot " + SNAPSHOT],
            "persist-clean-1 result or installation baseline changed")
    require(upgrade.read(CLEAN / "neighbor.sha256", 65) == (NEIGHBOR + "\n").encode(),
            "persist-clean-1 neighbor record changed")
    require(persisttrial.verified_snapshot(CLEAN, SNAPSHOT, package.parts[29],
                                          package.volume) is not None,
            "missing verified clean MTD29 snapshot")
    return want


def _preflight(package, previous=None):
    trial.check_host()
    saved = install.recovery_manifest()
    want = _baseline(package, saved)
    new = install.padded_digest(package.boot, backup.SIZES[27])
    require(new != want[27], "resident boot matches original trial boot")
    if previous is None:
        want[29] = SNAPSHOT
    else:
        # Only reuse after a distinct B boot. MTD29 may now have legitimate
        # overlay writes, so its observed digest alone cannot authorize reuse.
        current = trial.read(trial.BOOT_ID).strip()
        require(current != previous["b_boot_id"].encode(), "no return to B observed")
        install.guard(current, trial.control())
        want[27] = new
        want[29] = install.device_digest(29)
    start, ctrl, _ = nfitrial.inspect(want, NEIGHBOR)
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "B recovery partition changed")
    if previous is not None:
        require(start == current, "B boot changed during reuse checks")
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            digest, report = persisttrial.current_medium(
                Path(tmp), package.parts[29], package.volume, start, ctrl, want[29], resident=True)
            require(digest == want[29] and report is not None, "invalid resident A medium")
    mtdpolicy.compare(package.policy, live_policy(start, ctrl))
    print("PASS: signed resident candidate, B, backup, unmounted A, MTD policy and UBI",
          flush=True)
    return start, ctrl, want[27]


def probe(key, policy, directory, *, confirmed):
    return residentusb.probe(key, policy, directory, confirmed=confirmed)


def _fallback(state):
    start = state["b_boot_id"].encode()
    after = nfitrial.wait_b(start, 360)
    require(after != start, "no return to B observed")
    trial.check_running()
    install.guard(after, trial.control())
    print("FALLBACK: confirmed B running, A left untouched", flush=True)
    return "fallback"


def _launch(directory, package, checked, *, reuse):
    start, ctrl, old = checked
    state = dict(key=package.key, b_boot_id=start.decode("ascii"), a_boot_id="",
                 b_ctrl=ctrl, ctrl=trial.TRY_A, original_hostname="", target_hostname="",
                 phase="prepared")
    residentstate.publish(directory, state)
    if not reuse:
        nfitrial.replace_boot(start, ctrl, old, package.boot)
    install.guard(start, ctrl)
    trial.choose_a(ctrl)
    require(trial.read(trial.BOOT_ID).strip() == start, "B boot changed before reboot")
    subprocess.run([trial.DEV, "reboot"], check=True)
    try:
        dev, sample = probe(package.key, package.policy, directory, confirmed=False)
        require(dev and sample["key"] == package.key and sample["state"] == "pending"
                and sample["ctrl"] in residentusb.PENDING and not sample["failed"]
                and sample["fs_state"] == "2" and sample["uptime"] < persistusb.WINDOW,
                "candidate unavailable for confirmation")
    except Exception:
        print("FAIL: A management, waiting for verified B without further writes", flush=True)
        try:
            _fallback(state)
        except Exception:
            print("UNKNOWN: B fallback could not be verified", flush=True)
            raise
        raise
    pending = dict(state, phase="pending", a_boot_id=sample["boot_id"], ctrl=sample["ctrl"])
    residentstate.publish(directory, pending)
    remaining = int(persistusb.WINDOW - sample["uptime"])
    print(f"READY: resident pending, USB LuCI login passed, {remaining}s left to confirm",
          flush=True)


def start(key, label, *, write=False):
    require(key != residentusb.INITIAL_KEY, "first resident image is for inspection only")
    with exclusive():
        parent = residentstate.label_dir(key, label)
        require(not os.path.lexists(parent), "label already in use; inspect with status")
        if not write:
            _preflight(_package(key))
            return
        directory = residentstate.create(parent)
        with residentstate.record_failure(directory, "start"):
            package = _package(key)
            _pin(directory, package)
            _launch(directory, package, _preflight(package), reuse=False)


@contextmanager
def _attempt(key, label, command):
    directory = residentstate.latest(residentstate.label_dir(key, label))
    with residentstate.record_failure(directory, command):
        state = residentstate.load(directory, key)
        package = _package(key)
        _check_copy(directory, package)
        if state["phase"] != "prepared":
            residentusb._pinned(directory.parent / "known_hosts")
        yield directory, state, package


def resume(key, label):
    require(key != residentusb.INITIAL_KEY, "first resident image is for inspection only")
    with exclusive():
        with _attempt(key, label, "resume") as (previous, state, package):
            require(state["phase"] in ("prepared", "pending") and not state["original_hostname"]
                    and not os.path.lexists(previous / "confirm-started")
                    and not os.path.lexists(previous / "reboot-started"),
                    "confirmation may have started; do not retry")
            checked = _preflight(package, state)
        directory = residentstate.create(previous.parent, previous)
        with residentstate.record_failure(directory, "resume"):
            _pin(directory, package)
            _launch(directory, package, checked, reuse=True)


def status(key, label):
    with exclusive(), _attempt(key, label, "status") as (directory, state, package):
        dev = persistusb._usb_link()
        if dev is None:
            return _fallback(state)
        try:
            sample = residentusb.observe(dev, directory.parent / "known_hosts",
                                         first=state["phase"] == "prepared")
        except ConnectionError:
            return _fallback(state)
        require(sample["key"] == package.key and not sample["failed"]
                and sample["boot_id"] != state["b_boot_id"], "unexpected resident A status")
        old = state["a_boot_id"]
        if sample["state"] == "pending":
            require(not old or old == sample["boot_id"], "unrecognized pending A boot")
        else:
            residentaccept._check(state, sample, old=False)
        if residentusb.is_confirmed(sample):
            print("CONFIRMED: A, normal reboot " +
                  ("pending verification" if sample["state"] == "pending" else "observed"))
            return "confirmed"
        require(state["phase"] in ("prepared", "pending") and
                (not old or sample["ctrl"] == state["ctrl"]), "unexpected pending A control")
        fresh = (state["phase"] == "pending" and sample["uptime"] < persistusb.WINDOW
                 and not os.path.lexists(directory / "confirm-started"))
        print("PENDING: unconfirmed A, " + ("within confirmation window" if fresh
                                          else "no fresh confirmation allowed"))
        return "pending"


def confirm(key, label):
    with exclusive(), _attempt(key, label, "confirm") as (directory, state, package):
        require(state["phase"] == "pending" and not state["original_hostname"]
                and not os.path.lexists(directory / "confirm-started"),
                "no fresh pending attempt; inspect with status")
        return residentaccept.confirm(directory, state, package.helper, residentstate.publish)


def _cellular(dev, hosts, boot_id, *, verified):
    try:
        return check_cellular(dev, hosts, boot_id)
    except (ValueError, ConnectionError):
        print("常驻通过，5G 待验证" if verified else "A 槽已确认，5G 待验证", flush=True)
        raise


def verify(key, label):
    with exclusive(), _attempt(key, label, "verify") as (directory, state, package):
        link = residentaccept.verify(directory, state, package.policy, probe, residentstate.publish)
        _cellular(*link, verified=True)
        return link


def cellular(key, label):
    with exclusive(), _attempt(key, label, "cellular") as (directory, state, _):
        require(state["phase"] in ("confirmed", "verified"), "expected a confirmed A attempt")
        hosts = directory.parent / "known_hosts"
        dev = residentaccept._link()
        sample = residentusb.observe(dev, hosts)
        residentaccept._check(state, sample, old=False)
        require(residentusb.is_confirmed(sample), "expected confirmed A control")
        return _cellular(dev, hosts, sample["boot_id"], verified=state["phase"] == "verified")


def reboot(key, label):
    with exclusive(), _attempt(key, label, "reboot") as (directory, state, _):
        return residentaccept.reboot(directory, state, residentstate.publish)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("capture-policy", help="record B permissions without writing NAND",
                        allow_abbrev=False)
    commands.add_parser("build", help="build and verify a resident boot offline",
                        allow_abbrev=False)
    for command, flag in (("start", "--write-boot-and-reboot"),
                          ("status", None), ("resume", "--reuse-boot-and-reboot"),
                          ("confirm", "--confirm-a"), ("verify", None),
                          ("cellular", None),
                          ("reboot", "--reboot-confirmed-a-once")):
        sub = commands.add_parser(command, allow_abbrev=False)
        sub.add_argument("key")
        sub.add_argument("label")
        if flag:
            sub.add_argument(flag, action="store_true", required=command != "start")
    args = parser.parse_args(argv)
    if args.command == "capture-policy":
        policy = capture_policy()
        print(f"PASS: factory MTD policy, {sum(row[3] for row in policy)} of 50 writable")
    elif args.command == "build":
        key = build(mtdpolicy.load(RESIDENT))
        print(f"KERNEL_SHA256={key}")
    elif args.command == "start":
        start(args.key, args.label, write=args.write_boot_and_reboot)
    else:
        actions = dict(status=status, resume=resume, confirm=confirm, verify=verify,
                       cellular=cellular, reboot=reboot)
        actions[args.command](args.key, args.label)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        raise SystemExit("STOP: " + residentstate.reason(error)) from None
