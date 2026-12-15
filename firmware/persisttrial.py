"""Run one bounded A-slot OpenWrt trial with a persistent UBIFS overlay.

The default mode only reads local artifacts and the confirmed B system.  The
explicit write mode replaces the verified trial boot_a once and schedules a
single unconfirmed A boot; the device itself must return to B at its fixed
trial timeout.  The expanded MTD29 is snapshotted and verified before and
after.  Safe recovery restores only the original trial boot_a and never
rewrites a root partition, changes the boot control, or confirms A.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

from kernel import trial
from kernel.mtk import require
from . import (WORK, backup, bench, disk, install, nfitrial, persistimage,
               persistusb, ubitrial, ubiprobe)

PHASES = ("observe", "save", "check", "clean")
WINDOW = 360
ENABLED = b"lab kernel: guarded rootfs_a UBI writes enabled"
VERIFIED = b"RG-OVERLAY verified persistent trial"
SWITCH = b"mount_root: switching to ubifs overlay"
STARTED = b"RG500L trial started"
TIMEOUT = b"RG500L unconfirmed trial timeout"
BBT_PAGES = (262080, 262016)
ERRORS = re.compile(
    rb"(?:RG-OVERLAY FAIL|RG-NAND FAIL|\bUBI error\b|\bUBIFS error\b|"
    rb"\bubi\d*:? error\b|\bKernel panic\b|\bOops:|\bBUG: unable|\bCall trace:)", re.I)
TMPFS = re.compile(rb"(?:mount_root: switching to tmpfs|fallback to ramoverlay)", re.I)
FORBIDDEN = re.compile(ERRORS.pattern + rb"|" + TMPFS.pattern, re.I)


def trial_boot(key, parts):
    boot = persistimage.load_boot(key, parts)
    require(isinstance(boot, bytes) and 0 < len(boot) <= backup.SIZES[27],
            "invalid persistent trial boot")
    return boot


def check_evidence(console):
    """Accept only this trial's persistent-overlay launch and automatic return."""
    require(not FORBIDDEN.search(console), "rejected kernel, UBI, UBIFS or tmpfs evidence")
    for marker in (ENABLED, VERIFIED, SWITCH, STARTED, TIMEOUT):
        require(console.count(marker) == 1, "missing or duplicate " + marker.decode())
    tables = re.findall(rb"Bad block table found at page (\d+), version (\S+)", console)
    require(len(tables) == len(BBT_PAGES)
            and set(tables) == {(str(page).encode(), b"0x01") for page in BBT_PAGES},
            "bad block table missing or changed")
    require(console.index(STARTED) < console.index(TIMEOUT), "trial markers out of order")


def record(directory, mode, key, boot, boot_digest, root_digest, want, saved, *,
           phase="", management="not run", evidence="not run"):
    """Keep the complete rollback state and the snapshot digest for the next round."""
    path = directory / "result"
    if path.exists() or path.is_symlink():
        require(path.is_file() and not path.is_symlink() and path.resolve() == path,
                "unsafe result record")
        if mode == "inspect":
            return
    lines = [
        "mode " + mode,
        "kernel.sha256 " + key,
        "trial boot " + hashlib.sha256(boot).hexdigest(),
        ("target boot_a " if mode in ("write", "restore") else "boot_a ") + boot_digest,
        "rootfs_sig_a " + want[28],
        "MTD29 " + root_digest,
        "fallback mtd40 " + saved[40],
        "fallback mtd41 " + saved[41],
        "management " + (("PASS " + phase) if management is None else "FAIL: " + management),
        "console " + ("PASS" if evidence is None else "FAIL: " + str(evidence)),
        "next snapshot " + root_digest,
    ]
    path.write_text("\n".join(lines) + "\n")


def read_medium(directory, name, raw, volume, start, ctrl, expected=None, **verification):
    """Read MTD29 once, cross-check its independent digest, then verify it."""
    trial.check_host()
    install.guard(start, ctrl)
    target = directory / name
    require(target.resolve() == target and not target.exists() and not target.is_symlink(),
            "unsafe MTD29 snapshot path")
    path = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=name + "-",
                                         suffix=".part", delete=False) as out:
            path = Path(out.name)
            subprocess.run([trial.DEV, "exec-out", "cat /dev/mtd29ro"],
                           stdout=out, check=True, timeout=190)
        require(path.stat().st_size == backup.SIZES[29], "short MTD29 snapshot")
        digest = backup.digest(path)
        require(install.device_digest(29) == digest, "MTD29 changed during readback")
        require(trial.read(trial.BOOT_ID).strip() == start, "boot changed during readback")
        report = ubitrial.verify_expanded(path, raw, volume, **verification)
        install.guard(start, ctrl)
        require(not target.exists() and not target.is_symlink(),
                "unsafe MTD29 snapshot path")
        path.replace(target)
        path = target
        (directory / (name + ".sha256")).write_text(digest + "\n")
        require(expected is None or expected == digest,
                "MTD29 does not match the given snapshot")
        return digest, report
    except BaseException:
        if path is not None and path != target and path.exists():
            path.unlink()
        raise


def verified_snapshot(directory, digest, raw, volume, **verification):
    """Re-verify an already private snapshot that matches the device digest."""
    for digest_file in sorted(directory.glob("mtd29-*.sha256")):
        require(not digest_file.is_symlink() and digest_file.resolve() == digest_file,
                "unsafe private snapshot record")
        if digest_file.read_text().strip() != digest:
            continue
        path = digest_file.with_suffix("")
        require(path.resolve() == path and path.is_file() and not path.is_symlink(),
                "missing private MTD29 snapshot")
        require(backup.digest(path) == digest, "private MTD29 snapshot changed")
        return ubitrial.verify_expanded(path, raw, volume, **verification)
    return None


def current_medium(directory, raw, volume, start, ctrl, digest, *, resident=False):
    """Prefer a verified snapshot of the unchanged state; otherwise read once."""
    require(re.fullmatch("[a-f0-9]{64}", digest), "invalid MTD29 digest")
    verification = {"resident": True} if resident else {}
    report = verified_snapshot(directory, digest, raw, volume, **verification)
    if report is not None:
        if resident:
            install.guard(start, ctrl)
        return digest, report
    return read_medium(directory, "mtd29-" + digest[:16], raw, volume, start, ctrl,
                       expected=digest, **verification)


def device_state(want, snapshot):
    """Require the original trial boot_a and the caller's known MTD29 state."""
    saved = install.recovery_manifest()
    neighbor = nfitrial.check_neighbor()
    start, ctrl, neighbor = nfitrial.inspect(
        {27: want[27], 28: want[28], 29: snapshot}, neighbor)
    require(install.device_digest(27) == want[27], "original trial boot_a differs")
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    return saved, neighbor, start, ctrl


def preflight(key, snapshot):
    """Check host, B and A without creating any persistent state."""
    os.umask(0o077)
    trial.check_host()
    parts = install.candidate(disk.OUTPUT)
    want = {i: install.padded_digest(data, backup.SIZES[i]) for i, data in parts.items()}
    boot = trial_boot(key, parts)
    require(install.padded_digest(boot, backup.SIZES[27]) != want[27],
            "trial boot does not differ from the original")
    saved, neighbor, start, ctrl = device_state(want, snapshot)
    volume = ubiprobe.fixed_volume(parts[29])
    with tempfile.TemporaryDirectory(dir=WORK, prefix="persisttrial-") as folder:
        digest, report = read_medium(Path(folder), "mtd29", parts[29], volume,
                                     start, ctrl, expected=snapshot)
    print("PASS: original trial boot_a, given MTD29 snapshot, confirmed B, four boot "
          "controls, same-machine backup, signed B, neighbor, ECC, unmounted A and "
          "host health", flush=True)
    print("INFO: MTD29 rootfs_data LEBs", report["rootfs_data_leb"],
          "mapped", report["mapped_data_leb"], flush=True)
    print("MTD29 SHA256", digest, flush=True)
    return digest, report, saved, neighbor, start, ctrl


def execute(key, label, snapshot, phase):
    """Write the signed trial boot_a once and supervise the A timeout."""
    directory = WORK / "log" / label
    require(directory.resolve() == directory and not directory.exists(),
            "unsafe trial directory")
    os.umask(0o077)
    trial.check_host()
    parts = install.candidate(disk.OUTPUT)
    want = {i: install.padded_digest(data, backup.SIZES[i]) for i, data in parts.items()}
    boot = trial_boot(key, parts)
    new = install.padded_digest(boot, backup.SIZES[27])
    require(new != want[27], "trial boot does not differ from the original")
    directory.mkdir(mode=0o700)
    package, digests = bench.pin_package(directory)
    require(digests == want and install.candidate(package) == parts, "candidate changed")
    (directory / "kernel.sha256").write_text(key + "\n")
    (directory / "snapshot.sha256").write_text(snapshot + "\n")
    (directory / "boot.img").write_bytes(boot)
    (directory / "boot.sha256").write_text(hashlib.sha256(boot).hexdigest() + "\n")
    saved, neighbor, start, ctrl = device_state(want, snapshot)
    (directory / "neighbor.sha256").write_text(neighbor + "\n")
    volume = ubiprobe.fixed_volume(parts[29])
    read_medium(directory, "mtd29-before", parts[29], volume, start, ctrl,
                expected=snapshot)
    log = directory / "trial"
    log.mkdir(mode=0o700)
    previous = hashlib.sha256(bench.pstore_record("dmesg")).digest()
    baseline = hashlib.sha256(bench.pstore_record("console")).digest()
    (log / "previous.sha256").write_text(previous.hex() + "\n" + baseline.hex() + "\n")

    install.guard(start, ctrl)
    nfitrial.replace_boot(start, ctrl, want[27], boot)
    install.guard(start, ctrl)
    require(install.device_digest(29) == snapshot, "MTD29 changed before the trial")
    trial.choose_a(ctrl)
    require(trial.read(trial.BOOT_ID).strip() == start, "boot changed before reboot")
    print("Starting one unconfirmed A persistent-overlay trial", new, flush=True)
    subprocess.run([trial.DEV, "reboot"], check=True)

    managed = None
    try:
        outcome = persistusb.exercise(boot, parts, directory, phase)
        if outcome is not None:
            managed = "exercise returned an unexpected value"
    except Exception as error:  # A management failure must never block rollback.
        managed = str(error) or error.__class__.__name__
        print("FAIL: management exercise", managed, flush=True)
    after = nfitrial.wait_b(start, WINDOW)
    require(trial.read(trial.BOOT_ID).strip() == after, "boot changed after the trial")
    stale = hashlib.sha256(bench.pstore_record("console")).digest() == baseline
    faults = bench.capture(log, previous)
    console = (log / "console.log").read_bytes()
    fatal = bool(faults) or bool(ERRORS.search(console))
    problems = ["stale trial console"] if stale else []
    try:
        check_evidence(console)
    except ValueError as error:
        problems.append(str(error))
    if faults:
        problems.append("kernel fault: " + ", ".join(faults))
    evidence = ValueError("; ".join(problems)) if problems else None

    ctrl = trial.control()
    install.guard(after, ctrl)
    trial.check_running()
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    require(install.device_digest(28) == want[28], "A root signature changed")
    boot_digest = install.device_digest(27)
    require(boot_digest in (want[27], new), "unexpected boot_a after the trial")
    root_digest = install.device_digest(29)
    root_digest, _ = read_medium(directory, "mtd29-after", parts[29], volume,
                                 after, ctrl, expected=root_digest)
    require(trial.read(trial.BOOT_ID).strip() == after, "boot changed during MTD29 check")
    start, ctrl, _ = nfitrial.inspect(
        {**want, 27: boot_digest, 29: root_digest}, neighbor)
    require(start == after, "boot changed during validation")
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    if fatal:
        record(directory, "fault", key, boot, boot_digest, root_digest, want, saved,
               phase=phase, management=managed, evidence=evidence)
        print("FAIL: kernel or UBI error; trial boot_a left in place and no write "
              "performed", flush=True)
        print("MTD29 SHA256", root_digest, flush=True)
        raise ValueError("kernel or UBI error; stopped before restoring boot_a"
                         + (": " + str(evidence) if evidence else ""))
    print("PASS: storage and B recheck before restore", flush=True)
    if boot_digest != want[27]:
        nfitrial.replace_boot(start, ctrl, boot_digest, parts[27])
        print("PASS: original trial boot_a restored; expanded UBI and confirmed B "
              "retained", flush=True)
    else:
        print("PASS: original trial boot_a already present; nothing written", flush=True)
    record(directory, "write", key, boot, want[27], root_digest, want, saved,
           phase=phase, management=managed, evidence=evidence)
    print("MTD29 SHA256", root_digest, flush=True)
    errors = []
    if evidence is not None:
        errors.append("confirmation failed: " + str(evidence))
    if managed is not None:
        errors.append("management failed: " + managed)
    require(not errors, "; ".join(errors))
    print("PASS: one persistent-overlay A trial completed", flush=True)


def inspect_interrupted(key, label, snapshot, restore):
    """Classify an interrupted trial and, only if provable, restore boot_a."""
    directory = WORK / "log" / label
    require(directory.is_dir() and not directory.is_symlink()
            and directory.resolve() == directory, "unsafe interrupted trial directory")
    kernel_record = directory / "kernel.sha256"
    require(kernel_record.is_file() and not kernel_record.is_symlink()
            and kernel_record.resolve() == kernel_record
            and kernel_record.read_text().strip() == key, "wrong interrupted trial")
    known = directory / "snapshot.sha256"
    require(known.is_file() and not known.is_symlink()
            and known.resolve() == known
            and known.read_text().strip() == snapshot, "wrong known MTD29 snapshot")
    parts = install.candidate(directory / "install")
    want = {i: install.padded_digest(data, backup.SIZES[i]) for i, data in parts.items()}
    boot_record = directory / "boot.sha256"
    boot_path = directory / "boot.img"
    require(boot_record.is_file() and not boot_record.is_symlink()
            and boot_record.resolve() == boot_record
            and boot_path.is_file() and not boot_path.is_symlink()
            and boot_path.resolve() == boot_path,
            "missing private trial boot record")
    boot = boot_path.read_bytes()
    require(hashlib.sha256(boot).hexdigest() == boot_record.read_text().strip(),
            "private trial boot changed")
    require(0 < len(boot) <= backup.SIZES[27], "oversize private trial boot")
    require(trial_boot(key, parts) == boot,
            "private trial boot does not match the signed candidate")
    new = install.padded_digest(boot, backup.SIZES[27])
    require(new != want[27], "trial boot does not differ from the original")
    neighbor_path = directory / "neighbor.sha256"
    require(neighbor_path.is_file() and not neighbor_path.is_symlink()
            and neighbor_path.resolve() == neighbor_path, "unsafe neighbor record")
    neighbor = neighbor_path.read_text().strip()
    require(re.fullmatch("[a-f0-9]{64}", neighbor), "missing neighbor baseline")
    volume = ubiprobe.fixed_volume(parts[29])
    trial.check_host()
    saved = install.recovery_manifest()
    start = trial.read(trial.BOOT_ID).strip()
    require(re.fullmatch(rb"[a-f0-9-]{36}", start), "invalid boot id")
    ctrl = trial.control()
    install.guard(start, ctrl)
    trial.check_running()
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    require(install.device_digest(28) == want[28], "wrong A root signature")
    boot_digest = install.device_digest(27)
    require(boot_digest in (want[27], new), "unexpected boot_a; do not retry or overwrite")
    require(trial.read(trial.BOOT_ID).strip() == start, "boot changed during inspection")
    root_digest = install.device_digest(29)
    root_digest, _ = current_medium(directory, parts[29], volume, start, ctrl,
                                    root_digest)
    require(trial.read(trial.BOOT_ID).strip() == start, "boot changed during MTD29 check")
    checked, ctrl, _ = nfitrial.inspect({**want, 27: boot_digest, 29: root_digest},
                                        neighbor)
    require(checked == start, "boot changed during inspection")
    print("INFO: interrupted trial boot_a",
          "original" if boot_digest == want[27] else "trial", flush=True)
    print("MTD29 SHA256", root_digest, flush=True)
    if not restore or boot_digest == want[27]:
        record(directory, "inspect", key, boot, boot_digest, root_digest, want, saved)
        print("PASS: interrupted state is known; no write performed"
              if not restore else
              "PASS: original trial boot_a already present; nothing to write",
              flush=True)
        return boot_digest, root_digest
    trial_dir = directory / "trial"
    require(trial_dir.is_dir() and not trial_dir.is_symlink()
            and trial_dir.resolve() == trial_dir, "unsafe trial baseline directory")
    console_path = trial_dir / "console.log"
    if console_path.exists() or console_path.is_symlink():
        require(console_path.is_file() and not console_path.is_symlink()
                and console_path.resolve() == console_path, "unsafe trial console")
        require(not ERRORS.search(console_path.read_bytes()),
                "kernel or UBI error; preserve the scene")
    baseline = trial_dir / "previous.sha256"
    require(baseline.is_file() and not baseline.is_symlink()
            and baseline.resolve() == baseline, "missing pstore baseline")
    lines = baseline.read_text().splitlines()
    require(len(lines) == 2 and all(re.fullmatch("[0-9a-f]{64}", value) for value in lines),
            "invalid pstore baseline")
    with tempfile.TemporaryDirectory(dir=directory, prefix="recheck-") as folder:
        faults = bench.capture(Path(folder), bytes.fromhex(lines[0]))
    require(not faults, "kernel fault; inspect pstore before restoring boot_a")
    install.guard(start, ctrl)
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    require(install.device_digest(27) == boot_digest
            and install.device_digest(29) == root_digest, "device changed during inspection")
    nfitrial.replace_boot(start, ctrl, boot_digest, parts[27])
    record(directory, "restore", key, boot, want[27], root_digest, want, saved,
           evidence=None)
    print("PASS: original trial boot_a restored; expanded UBI and confirmed B retained",
          flush=True)
    return want[27], root_digest


def run(key, label, write=False, *, interrupted=False, restore=False,
        snapshot=None, phase="observe"):
    require(re.fullmatch("[a-f0-9]{64}", key), "expected a pinned kernel digest")
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", label), "invalid label")
    require(isinstance(snapshot, str) and re.fullmatch("[a-f0-9]{64}", snapshot),
            "expected the known MTD29 SHA256")
    require(phase in PHASES, "unknown management phase")
    require(sum((write, interrupted)) <= 1, "choose one mode")
    require(not restore or interrupted, "restore needs the interrupted mode")
    os.umask(0o077)
    if restore:
        return inspect_interrupted(key, label, snapshot, True)
    if interrupted:
        return inspect_interrupted(key, label, snapshot, False)
    if write:
        return execute(key, label, snapshot, phase)
    return preflight(key, snapshot)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("key")
    parser.add_argument("label")
    parser.add_argument("--snapshot-sha256", required=True,
                        help="known digest of the expanded MTD29 main area")
    parser.add_argument("--phase", choices=PHASES, default="observe",
                        help="management exercise phase for a write run")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write-boot-and-reboot", action="store_true")
    mode.add_argument("--inspect-interrupted", action="store_true")
    mode.add_argument("--restore-boot-only", action="store_true")
    args = parser.parse_args(argv)
    run(args.key, args.label, args.write_boot_and_reboot,
        interrupted=args.inspect_interrupted or args.restore_boot_only,
        restore=args.restore_boot_only, snapshot=args.snapshot_sha256,
        phase=args.phase)


if __name__ == "__main__":
    main()
