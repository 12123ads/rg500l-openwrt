"""Preflight and supervise the guarded rootfs_a UBIFS experiment.

The default mode only reads local artifacts and the already installed A slot.
``--write-ubi-and-reboot-twice`` replaces only the verified boot_a and runs
the seed and verify probe kernels as two unconfirmed A trials.  Each trial
must return to the confirmed B system with fresh pstore evidence before the
next step.  Success restores the original boot_a and keeps the expanded UBI
and B. Never repeat seed. Only an independently replayed seed can continue.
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
from . import WORK, backup, bench, disk, install, nfitrial, persistcheck, ubiprobe

PHASES = ubiprobe.PHASES
MARKER = ubiprobe.ENABLED
RESULTS = {"seed": b"RG-UBI seed PASS", "verify": b"RG-UBI verify PASS"}
BBT_PAGES = (262080, 262016)
FORBIDDEN = re.compile(
    rb"(?:RG-UBI FAIL|RG-UBI rejected|\bUBI error\b|\bUBIFS error\b|\bubi0 error\b|"
    rb"\bKernel panic\b|\bOops:|\bBUG: unable|\bCall trace:)", re.I)


def preflight(key):
    """Run every local and device read-only check before any write is possible."""
    trial.check_host()
    parts = install.candidate(disk.OUTPUT)
    volume = ubiprobe.fixed_volume(parts[29])
    pair = ubiprobe.load_pair(key, parts)
    saved = install.recovery_manifest()
    want = {i: install.padded_digest(raw, backup.SIZES[i]) for i, raw in parts.items()}
    start, ctrl, neighbor = nfitrial.inspect(want)
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    install.guard(start, ctrl)
    print("PASS: confirmed B, four boot control copies, same-machine backup, complete "
          "installed A, signed B, neighbor, ECC, no bad blocks, host health and blank "
          "configuration volume", flush=True)
    return parts, pair, volume, want, saved, neighbor, start, ctrl


def verify_expanded(path, original, volume, *, resident=False):
    """Verify MTD29, pinning physical root PEBs except on resident resume."""
    require(path.is_file() and not path.is_symlink(), "expected a private A snapshot")
    require(path.stat().st_size == persistcheck.SIZE, "A snapshot is not exactly 256 MiB")
    with path.open("rb") as stream:
        if not resident:
            return ubiprobe.verify_medium(stream, original, volume)
        require(ubiprobe.fixed_volume(original) == volume, "wrong resident root reference")
        report = persistcheck.verify_stream(stream, volume, initial=original, resident=True)
        require(stream.tell() == persistcheck.SIZE, "A snapshot read length changed")
        return report


def read_a(directory, original, volume, prefix):
    """Read mtd29ro once into a private file, compare both digests, then verify it."""
    trial.check_host()
    with tempfile.TemporaryDirectory(dir=directory, prefix=prefix + "-") as folder:
        path = Path(folder) / "mtd29"
        with path.open("wb") as out:
            subprocess.run([trial.DEV, "exec-out", "cat /dev/mtd29ro"],
                           stdout=out, check=True, timeout=190)
        require(path.stat().st_size == backup.SIZES[29], "short A snapshot")
        digest = backup.digest(path)
        require(install.device_digest(29) == digest, "A changed during readback")
        report = verify_expanded(path, original, volume)
    return digest, report


def check_evidence(console, phase):
    """Accept only the explicit guarded-write evidence of this trial phase."""
    require(phase in PHASES, "unknown operation")
    require(not FORBIDDEN.search(console), "rejected UBI or kernel error evidence")
    results = re.findall(rb"\bRG-UBI [^\r\n]+", console)
    require(results == [RESULTS[phase]], f"missing or conflicting {phase} result")
    require(console.count(MARKER) == 1 and console.index(MARKER) < console.index(RESULTS[phase]),
            "missing or stale guarded-write marker")
    tables = re.findall(rb"Bad block table found at page (\d+), version (\S+)", console)
    require(len(tables) == len(BBT_PAGES) and
            set(tables) == {(str(page).encode(), b"0x01") for page in BBT_PAGES},
            "bad block table missing or changed")


def finish(directory, pair, original, volume, want, saved, neighbor, start, ctrl,
           *, verify_only=False):
    """Run the remaining phases from confirmed B, then restore only boot_a."""
    for phase in (("verify",) if verify_only else PHASES):
        log = directory / phase
        log.mkdir(mode=0o700)
        trial.check_host()
        previous = hashlib.sha256(bench.pstore_record("dmesg")).digest()
        baseline = hashlib.sha256(bench.pstore_record("console")).digest()
        (log / "previous.sha256").write_text(previous.hex() + "\n" + baseline.hex() + "\n")
        print("Starting guarded rootfs_a UBI", phase, flush=True)
        want[27] = nfitrial.replace_boot(start, ctrl, want[27], pair[phase])
        install.guard(start, ctrl)
        trial.choose_a(ctrl)
        require(trial.read(trial.BOOT_ID).strip() == start, "boot changed")
        subprocess.run([trial.DEV, "reboot"], check=True)
        after = nfitrial.wait_b(start)
        require(hashlib.sha256(bench.pstore_record("console")).digest() != baseline,
                "stale console")
        faults = bench.capture(log, previous)
        check_evidence((log / "console.log").read_bytes(), phase)
        require(not faults, "kernel fault; inspect logs before continuing")
        digest, report = read_a(directory, original[29], volume, phase)
        print("PASS: guarded", phase, report["rootfs_leb"], report["rootfs_data_leb"],
              report["mapped_data_leb"], flush=True)
        want[29] = digest
        start, ctrl, _ = nfitrial.inspect(want, neighbor)
        require(start == after, "boot changed during validation")
        require(trial.read(trial.BOOT_ID).strip() == start, "boot changed")
        for i in (40, 41):
            require(install.device_digest(i) == saved[i], "fallback changed")
        print("PASS: cross-boot guarded UBI", phase, flush=True)
    nfitrial.replace_boot(start, ctrl, want[27], original[27])
    print("PASS: original A boot_a restored; expanded UBI and confirmed B retained",
          flush=True)


def inspect_interrupted(key, label, *, restore=False, verified_seed=None):
    """Classify a trial, optionally restore boot_a or finish an authenticated seed."""
    resume = verified_seed is not None
    if resume:
        require(not restore and re.fullmatch("[a-f0-9]{64}", verified_seed),
                "expected the replayed seed SHA256")
    directory = WORK / "log" / label
    require(directory.is_dir() and not directory.is_symlink()
            and directory.resolve() == directory, "unsafe interrupted trial directory")
    record = directory / "kernel.sha256"
    require(record.is_file() and not record.is_symlink()
            and record.read_text().strip() == key, "wrong interrupted trial")
    parts = install.candidate(directory / "install")
    volume = ubiprobe.fixed_volume(parts[29])
    pair = ubiprobe.load_pair(key, parts)
    neighbor = (directory / "neighbor.sha256").read_text().strip()
    require(re.fullmatch("[a-f0-9]{64}", neighbor), "missing neighbor baseline")
    saved = install.recovery_manifest()
    want = {i: install.padded_digest(raw, backup.SIZES[i]) for i, raw in parts.items()}
    probes = {p: install.padded_digest(raw, backup.SIZES[27]) for p, raw in pair.items()}
    trial.check_host()
    start = trial.read(trial.BOOT_ID).strip()
    require(re.fullmatch(rb"[a-f0-9-]{36}", start), "invalid boot id")
    ctrl = trial.control()
    install.guard(start, ctrl)
    trial.check_running()
    for i in (40, 41):
        require(install.device_digest(i) == saved[i], "fallback changed")
    require(install.device_digest(28) == want[28], "wrong root signature")
    boot = install.device_digest(27)
    boot_state = "original" if boot == want[27] else next(
        (phase for phase, digest in probes.items() if boot == digest), None)
    require(boot_state is not None, "unexpected boot_a; do not retry or overwrite")
    root_digest = install.device_digest(29)
    if resume:
        require(boot_state == "seed" and root_digest == verified_seed != want[29]
                and not (directory / "verify").exists(), "not an unconsumed seed")
    if root_digest == want[29]:
        state = "installed"
    else:
        reread, _ = read_a(directory, parts[29], volume, "interrupted")
        require(reread == root_digest, "A changed before inspection")
        state = "expanded"
    nfitrial.inspect({**want, 27: boot, 29: root_digest}, neighbor)
    print("INFO: interrupted trial boot_a", boot_state, "rootfs_a", state, flush=True)
    if not restore and not resume:
        print("PASS: interrupted state is known; no write performed", flush=True)
        return boot_state, state
    if boot_state == "original":
        print("PASS: original A boot_a already present; nothing to write", flush=True)
        return boot_state, state
    # A restore is a write, so require healthy pstore and reject new faults.
    # Missing PASS evidence is not a reason to perform this write.
    baseline = directory / boot_state / "previous.sha256"
    previous = None
    if baseline.is_file():
        require(baseline.resolve() == baseline, "unsafe pstore baseline")
        lines = baseline.read_text().splitlines()
        require(len(lines) == 2 and all(re.fullmatch("[0-9a-f]{64}", value)
                                        for value in lines), "invalid pstore baseline")
        previous = bytes.fromhex(lines[0])
    with tempfile.TemporaryDirectory(dir=directory, prefix="recheck-") as folder:
        check = Path(folder)
        faults = bench.capture(check, previous)
        require(not faults, "kernel fault; inspect pstore before writing boot_a")
        if resume:
            require(previous is not None and
                    hashlib.sha256(bench.pstore_record("console")).hexdigest() != lines[1],
                    "missing baseline or stale seed console")
            console = (check / "console.log").read_bytes()
            check_evidence(console, "seed")
            captured = directory / "seed/console.log"
            require(captured.resolve() == captured and captured.read_bytes() == console,
                    "seed console changed")
    if resume:
        install.guard(start, ctrl)
        for i in (40, 41):
            require(install.device_digest(i) == saved[i], "fallback changed")
        finish(directory, pair, parts, volume, {**want, 27: boot, 29: root_digest},
               saved, neighbor, start, ctrl, verify_only=True)
        return "original", "expanded"
    nfitrial.replace_boot(start, ctrl, boot, parts[27])
    print("PASS: restored original A boot_a only; expanded UBI and confirmed B retained",
          flush=True)
    return boot_state, state


def run(key, label, execute=False, *, interrupted=False, restore=False, verified_seed=None):
    require(re.fullmatch("[a-f0-9]{64}", key), "expected a pinned kernel digest")
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", label), "invalid label")
    require(sum((execute, interrupted, verified_seed is not None)) <= 1
            and (not restore or interrupted), "choose one mode")
    os.umask(0o077)
    if verified_seed is not None:
        return inspect_interrupted(key, label, verified_seed=verified_seed)
    if interrupted:
        return inspect_interrupted(key, label, restore=restore)
    directory = WORK / "log" / label
    if execute:
        # Refuse a reused label before touching the device or an old baseline.
        require(directory.resolve() == directory and not directory.exists(),
                "unsafe trial directory")
    parts, pair, volume, want, saved, neighbor, start, ctrl = preflight(key)
    if not execute:
        return
    require(directory.resolve() == directory and not directory.exists(),
            "unsafe trial directory")
    directory.mkdir(mode=0o700)
    (directory / "kernel.sha256").write_text(key + "\n")
    (directory / "neighbor.sha256").write_text(neighbor + "\n")
    pinned, digests = bench.pin_package(directory)
    require(digests == want and install.candidate(pinned) == parts, "candidate changed")
    finish(directory, pair, parts, volume, want, saved, neighbor, start, ctrl)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("key")
    parser.add_argument("label")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--write-ubi-and-reboot-twice", action="store_true")
    mode.add_argument("--inspect-interrupted", action="store_true")
    mode.add_argument("--continue-verify", metavar="SEED_SHA256",
                      help="only after a successful seed replay, run verify and restore boot_a")
    mode.add_argument("--restore-boot-only", action="store_true")
    args = parser.parse_args(argv)
    if args.continue_verify is not None:
        return run(args.key, args.label, verified_seed=args.continue_verify)
    run(args.key, args.label, args.write_ubi_and_reboot_twice,
        interrupted=args.inspect_interrupted or args.restore_boot_only,
        restore=args.restore_boot_only)


if __name__ == "__main__":
    main()
