"""Validate the isolated two-boot NAND test against the installed A package."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from kernel import trial
from kernel.mtk import require
from . import WORK, backup, bench, disk, image, install, nandprobe, ubi


def expected_root(raw, programmed):
    """Only the very last, erased block of the trial image can change."""
    size = ubi.ROOT_LIMIT - ubi.PEB
    require(0 < len(raw) <= size and len(raw)%ubi.PEB == 0, "no test block")
    h = hashlib.sha256(raw)
    blank = b"\xff" * ubi.PEB
    for _ in range((size-len(raw))//ubi.PEB):
        h.update(blank)
    h.update(nandprobe.pattern() if programmed else blank)
    return h.hexdigest()


def load_pair(key):
    require(re.fullmatch("[a-f0-9]{64}",key), "expected a pinned kernel digest")
    folder = nandprobe.LAB/key
    require(folder.resolve()==folder,"probe path")
    pair = {}
    for action in nandprobe.PHASES:
        boot = (folder/(action+".img")).read_bytes()
        raw = image.validated(boot,nandprobe.tree(action))
        image.check_kernel(raw)
        require(hashlib.sha256(raw).hexdigest()==key, "wrong probe kernel")
        pair[action] = boot
    return pair


def check_neighbor(expected=None):
    # The *B kernel* still exposes the normal AB256 layout.
    base = "/sys/class/mtd/mtd30/"
    fields = "name offset size bad_blocks ecc_failures".split()
    def geometry():
        require(trial.shell("cat "+" ".join(base+f for f in fields)).split()==
                ["md1img_b",str(0x23600000),str(0x5000000),"0","0"],"neighbor geometry/ECC")
    geometry()
    value = install.device_digest(30)
    geometry()
    require(expected is None or expected==value,"neighbor changed")
    return value


def inspect(expected, neighbor=None):
    start = trial.read(trial.BOOT_ID).strip()
    require(re.fullmatch(rb"[a-f0-9-]{36}", start),"invalid boot id")
    ctrl = trial.control()
    install.guard(start,ctrl)
    trial.check_running()
    for i in (27,28,29):
        require(install.device_digest(i)==expected[i],f"unexpected mtd{i}")
    adjacent = check_neighbor(neighbor)
    install.guard(start,ctrl)
    print("PASS: B, PMT, ECC, complete A and adjacent md1img_b",flush=True)
    return start,ctrl,adjacent


def replace_boot(start, ctrl, old, data):
    # Only use the verified B system to stage boot_a. No raw root writes here.
    new = install.padded_digest(data,backup.SIZES[27])
    install.guard(start,ctrl)
    with tempfile.TemporaryDirectory(dir=WORK) as stage:
        install.write_partition(27,data,old,start,ctrl,Path(stage)/"image")
    install.guard(start,ctrl)
    return new


def wait_b(start, seconds=300):
    deadline = time.monotonic()+seconds
    while time.monotonic()<deadline:
        time.sleep(3)
        trial.check_host()
        try:
            # The device helper selects the unique USB ADB transport. Give
            # its sysfs reads a deadline too, including during disconnect.
            after = subprocess.check_output([trial.DEV, "exec-out", trial.BOOT_ID],
                                            timeout=8, stderr=subprocess.DEVNULL).strip()
            if after!=start and re.fullmatch(rb"[a-f0-9-]{36}",after):
                if trial.shell("if [ -f /tmp/rg500l-boot-complete ];then echo ok;fi")=="ok":
                    return after
        except (FileNotFoundError,subprocess.SubprocessError):
            continue
    raise TimeoutError("B did not return in time")


def check_result(console, phase):
    require(phase in nandprobe.PHASES,"unknown operation")
    marker = f"RG-NFI {phase} verified all 64 pages, zero ECC errors"
    require(marker in console and "RG-NFI PASS" in console and "RG-NFI FAIL" not in console
            and "RG-NFI rejected" not in console,"incomplete probe evidence")
    for page in (262080,262016):
        require(f"Bad block table found at page {page}, version 0x01" in console,"BBT missing or changed")


def recovery_action(boot, root, expected, probes, programmed):
    """Only known full-partition pairs can be recovered. Never repeat program."""
    require(len(set([expected[27], *probes.values()])) == 3, "ambiguous probe pair")
    if root == expected[29]:
        if boot == expected[27]:
            return "restored"
        if boot in probes.values():
            return "restore-boot"
    if root == programmed and boot == probes["program"]:
        return "erase-then-restore"
    raise ValueError("unexpected boot/root pair; do not retry or overwrite")


def prior_dmesg(directory, label):
    """Legacy runs predate previous.sha256. Never compare just redacted text."""
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,47}", label), "invalid baseline label")
    path = directory.parent/label/"dmesg.log"
    require(path.resolve()==path and path.is_file() and
            path.stat().st_mtime_ns < (directory/"kernel.sha256").stat().st_mtime_ns,
            "expected a pre-trial dmesg log")
    data = path.read_bytes()
    require(data and data == bench.pstore_record("dmesg"), "raw dmesg baseline mismatch")
    return hashlib.sha256(data).digest()


def recover(directory, pair, original, saved, execute, *, baseline=None):
    neighbor = (directory/"neighbor.sha256").read_text().strip()
    require(re.fullmatch("[a-f0-9]{64}", neighbor), "missing neighbor baseline")
    expected = {i:install.padded_digest(raw,backup.SIZES[i]) for i,raw in original.items()}
    probes = {name:install.padded_digest(raw,backup.SIZES[27]) for name,raw in pair.items()}
    programmed = expected_root(original[29],True)
    require(expected_root(original[29],False)==expected[29], "unexpected candidate tail")
    start = trial.read(trial.BOOT_ID).strip()
    ctrl = trial.control()
    install.guard(start,ctrl)
    trial.check_running()
    # Keep a separate capture each time. An interrupted run may have none.
    log = Path(tempfile.mkdtemp(prefix="recheck-",dir=directory))
    boot = install.device_digest(27)
    phase = next((p for p,d in probes.items() if boot==d),None)
    previous = None
    if baseline is not None:
        require(phase=="program" and not (directory/phase/"previous.sha256").exists(),
                "legacy baseline not applicable")
        previous = prior_dmesg(directory, baseline)
    if phase:
        record = directory/phase/"previous.sha256"
        if record.is_file():
            lines = record.read_text().splitlines()
            require(len(lines)==2 and all(re.fullmatch("[a-f0-9]{64}",v) for v in lines),
                    "invalid pstore baseline")
            previous = bytes.fromhex(lines[0])
            require(hashlib.sha256(bench.pstore_record("console")).hexdigest()!=lines[1],
                    "stale console")
    faults = bench.capture(log,previous)
    for i in (40,41):
        require(install.device_digest(i)==saved[i], "fallback changed")
    require(install.device_digest(28)==expected[28],"wrong root signature")
    root = install.device_digest(29)
    check_neighbor(neighbor)
    install.guard(start,ctrl)
    action = recovery_action(boot,root,expected,probes,programmed)
    print("Verified B and partition state:",action,"capture:",log.name,flush=True)
    require(not faults,"kernel fault; inspect logs before recovery")
    if baseline is not None:
        console = (log/"console.log").read_text(errors="replace")
        require(action=="restore-boot" and "scratch checks failed, keeping NAND read-only" in console
                and "RG-NFI FAIL" in console and "erasing one block" not in console
                and "writes enabled" not in console, "not a rejected read-only probe")
    if action == "erase-then-restore":
        check_result((log/"console.log").read_text(errors="replace"),"program")
    if not execute or action=="restored":
        return
    trial.check_host()
    want = {**expected,27:boot,29:root}
    phases = ("erase",) if action=="erase-then-restore" else ()
    finish(log, phases, pair, original, want, programmed, start, ctrl, neighbor)


def finish(directory, phases, pair, original, want, programmed, start, ctrl, neighbor):
    for phase in phases:
        log = directory/phase
        log.mkdir()
        trial.check_host()
        previous = hashlib.sha256(bench.pstore_record("dmesg")).digest()
        baseline = hashlib.sha256(bench.pstore_record("console")).digest()
        (log/"previous.sha256").write_text(previous.hex()+"\n"+baseline.hex()+"\n")
        print("Starting one-block test",phase,flush=True)
        want[27] = replace_boot(start,ctrl,want[27],pair[phase])
        install.guard(start,ctrl)
        trial.choose_a(ctrl)
        require(trial.read(trial.BOOT_ID).strip()==start,"boot changed")
        subprocess.run([trial.DEV,"reboot"],check=True)
        after = wait_b(start)
        require(hashlib.sha256(bench.pstore_record("console")).digest()!=baseline,"stale console")
        faults = bench.capture(log,previous)
        console = (log/"console.log").read_text(errors="replace")
        if phase=="program" and not faults and "RG-NFI FAIL" in console and (
                "RG-NFI rejected" in console and "erasing one block" not in console
                and "writes enabled" not in console and "RG-NFI PASS" not in console):
            # Reject before erase. Verify the entire unchanged root and BBT
            # evidence before restoring only boot_a. Do not run the erase phase.
            start,ctrl,_ = inspect(want,neighbor)
            require(after==start and all(f"Bad block table found at page {page}, version 0x01"
                    in console for page in (262080,262016)), "unexpected boot or BBT")
            replace_boot(start,ctrl,want[27],original[27])
            raise ValueError("read-only probe rejected before erase; A trial boot restored on B")
        want[29] = programmed if phase=="program" else expected_root(original[29],False)
        start,ctrl,_ = inspect(want,neighbor)
        require(after==start and not faults,"unexpected reboot or kernel fault")
        check_result(console,phase)
        print("PASS: cross-boot verification",phase,flush=True)
    replace_boot(start,ctrl,want[27],original[27])
    print("PASS: A trial image restored, remaining on B")


def run(key, label, execute=False, *, interrupted=False, baseline=None):
    require(interrupted or baseline is None, "baseline only for interrupted trials")
    require(re.fullmatch("[a-z0-9][a-z0-9-]{0,47}",label),"invalid label")
    os.umask(0o077)
    trial.check_host()
    pair = load_pair(key)
    directory = WORK/"log"/label
    require(directory.resolve()==directory, "unsafe trial directory")
    if interrupted:
        require((directory/"kernel.sha256").read_text().strip()==key,"wrong interrupted trial")
        original = install.candidate(directory/"install")
        return recover(directory,pair,original,install.recovery_manifest(),execute,baseline=baseline)
    original = install.candidate(disk.OUTPUT)
    saved = install.recovery_manifest()
    want = {i:install.padded_digest(raw,backup.SIZES[i]) for i,raw in original.items()}
    require(expected_root(original[29],False)==want[29],"missing blank block")
    programmed = expected_root(original[29],True)
    start,ctrl,neighbor = inspect(want)
    for i in (40,41):
        require(install.device_digest(i)==saved[i], "fallback changed")
    if not execute:
        return
    directory.mkdir(mode=0o700)
    (directory/"kernel.sha256").write_text(key+"\n")
    (directory/"neighbor.sha256").write_text(neighbor+"\n")
    pinned, digests = bench.pin_package(directory)
    require(digests==want and install.candidate(pinned)==original, "candidate changed")
    finish(directory,nandprobe.PHASES,pair,original,want,programmed,start,ctrl,neighbor)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument("key")
    parser.add_argument("label")
    parser.add_argument("--prior-dmesg-label", help="pre-trial raw match for legacy read-only rejection only")
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--write-scratch-and-reboot-twice",action="store_true")
    mode.add_argument("--inspect-interrupted",action="store_true")
    mode.add_argument("--finish-interrupted",action="store_true")
    args=parser.parse_args()
    run(args.key,args.label,args.write_scratch_and_reboot_twice or args.finish_interrupted,
        interrupted=args.inspect_interrupted or args.finish_interrupted,baseline=args.prior_dmesg_label)
