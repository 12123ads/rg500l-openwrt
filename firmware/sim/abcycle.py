"""Authenticated two-way AB256 drills on persistent, disposable QEMU NAND."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from kernel.mtk import require
from firmware import (TOP, WORK, abbuild, abhealth, abrelease as ar, abseed, abupdate,
                      check, dual, fullimage, mtdpolicy, persistcheck, ubi, ubiprobe, upgrade)
from firmware.sim import ab, cycle

SRC = cycle.SRC
PENDING = bytes.fromhex("0f0500000e000100")
CUTS = ("cut-root", "cut-sig", "cut-boot")
COPIES = ("copy3", "copy2", "copy1", "copy0")
FAULTS = ("config", "table", "fast-timeout", "peer3", "peer4", "repair-failure",
          *CUTS, *COPIES, "sync", "io", "ecc")
CASES = ("rollback", "bootstrap", "baseline", "upgrade-b", "upgrade-a", *FAULTS)
FORMAT = "rg500l-abcycle-v1"


def digest(path):
    with upgrade.regular(path, cycle.SIZE) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def publish(path, obj):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(abseed._json(obj))
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def read_json(path):
    return json.loads(ar._read(path, 1 << 20), object_pairs_hook=ar._unique)


def read_pin(path):
    raw = upgrade.read(path, 65)
    require(re.fullmatch(rb"[a-f0-9]{64}\n", raw), "invalid independent release pin")
    return raw[:-1].decode()


def bridge_policy(loader):
    """Exercise both compiled policy variants, with no MTD or reboot code linked."""
    source = abbuild.NAND / "abbridge.c"
    code = r"""
#define BRIDGE_POLICY_ONLY
#include "abbridge.c"
static image_t img;
int main(void)
{
    unsigned char input[10];
    while (fread(input,1,sizeof(input),stdin)==sizeof(input)) {
        for (unsigned i=0;i<COPIES;i++) {
            memset(img[i],i+1,BLOCK);
            memcpy(img[i]+HEADER,"\0AB0\xff\xff\xff\xff",8);
            memcpy(img[i]+HEADER+8,input,8);
            memset(img[i]+HEADER+16,0x5a,16);
        }
        if (input[9]) img[2][HEADER+31]^=1;
        if (!transition(img,(enum action)input[8],0)) {
            puts("reject");
            continue;
        }
        for (int i=COPIES-1;i>=0;i--) {
            mutate(img[i]);
            if (memcmp(img[i]+HEADER+8,next,8)) return 1;
            for (unsigned j=0;j<BLOCK;j++) {
                if (j>=HEADER+8 && j<HEADER+16) continue;
                if (j>=HEADER && j<HEADER+8) {
                    if (img[i][j]!=((const unsigned char *)"\0AB0\xff\xff\xff\xff")[j-HEADER]) return 2;
                } else if (img[i][j]!=(j>=HEADER+16 && j<HEADER+32 ? 0x5a : i+1)) return 3;
            }
        }
        for (int i=0;i<8;i++) printf("%02x",next[i]);
        puts("");
    }
    return ferror(stdin);
}
"""
    old = [bytes((15, n, 1, 0, 14, 0, 1, 0)) for n in range(4)]
    switch = bytes.fromhex("0e0001000f000100")
    slot, selected = decide(loader, switch)
    require(slot == "b" and selected.hex() == "0e0001000f010100", "bridge loader mismatch")
    isolated = bytes.fromhex("0e0600000f010100")
    with tempfile.TemporaryDirectory(dir=loader) as name:
        binary = Path(name) / "policy"
        for init in (True, False):
            inputs = [v + bytes(2) for v in old] + [old[0] + bytes((0, 1))]
            expected = [switch.hex()] * 3 + ["reject"] * 2
            if not init:
                inputs.extend((selected + bytes((1, 0)), isolated + bytes((2, 0))))
                expected.extend((isolated.hex(), PENDING.hex()))
            flags = ["-DAB_BRIDGE_INIT"] if init else []
            subprocess.run(["cc", "-std=gnu11", "-O2", "-I", source.parent, *flags, "-x", "c",
                            "-", "-o", binary], input=code.encode(), check=True, timeout=15)
            result = subprocess.check_output([binary], input=b"".join(inputs), timeout=10)
            require(result.decode().splitlines() == expected, "bridge policy mismatch")
    return dict(source=digest(source), loader=ab.GFH, from_a={v.hex(): r for v, r in
                zip(old, expected[:4], strict=True)}, conflict=expected[4], selected=selected.hex(),
                isolate=expected[5], trial=expected[6])


def bridge_receipt(loader, run, pin):
    raw = ar._read(run / "bootstrap/manifest.json", 4096)
    manifest = json.loads(raw, object_pairs_hook=ar._unique)
    require(manifest["release"] == pin and manifest["format"] == "rg500l-ab256-bootstrap-v1",
            "wrong bootstrap receipt")
    files = manifest["files"]
    require(set(files) == {"bridge.img", "rollback.img", "abbridge"} and
            all(digest(run / "bootstrap" / n) == h for n, h in files.items()),
            "changed bootstrap files")
    return dict(format="rg500l-bridge-v1", release=pin, manifest=fullimage.sha(raw),
                files=files, policy=bridge_policy(loader))


def verify_receipt(lab, pin):
    lab = mtdpolicy.private_dir(Path(lab))
    return check_report(lab, pin, read_json(lab / "acceptance.json"))


def check_report(lab, pin, report):
    require(type(report) is dict and set(report) == {"format", "release", "batch", "serial",
            "tests", "cases", "bridge"} and report["format"] == FORMAT and report["release"] == pin
            and type(report["serial"]) is int and report["serial"] == 8
            and type(report["cases"]) is dict and set(report["cases"]) == set(CASES)
            and type(report["tests"]) is dict and set(report["tests"]) == {"8", "9"}
            and all(isinstance(v, str) and re.fullmatch("[a-f0-9]{64}", v) for v in
                    (pin, *report["tests"].values(), *report["cases"].values()))
            and len({pin, *report["tests"].values()}) == 3, "incomplete simulation")
    raw = ar._read(lab.parent / "release/manifest.json", ar.LIMIT)
    field = json.loads(raw, object_pairs_hook=ar._unique)
    require(fullimage.sha(raw) == pin and field["format"] == ar.FORMAT and field["serial"] == 8
            and field["batch"] == report["batch"], "wrong field release")
    batches = {"field": report["batch"]}
    for serial, test_pin in report["tests"].items():
        folder = lab / "test" / serial
        require(read_pin(folder / "release.pin") == test_pin, "test PIN changed")
        _, data, _ = ar.authenticate(folder / "release", lab / "test/public", test_pin)
        require(data["serial"] == int(serial), "wrong test serial")
        batches[serial] = data["batch"]
    require(len(set(batches.values())) == 3, "reused release batch")
    with tempfile.TemporaryDirectory(dir=lab) as name:
        loader = Path(name)
        ab.preloader(loader, lab / "program")
        require(digest(lab / "bridge.json") == report["bridge"] and
                read_json(lab / "bridge.json") == bridge_receipt(loader, lab.parent, pin),
                "bridge evidence mismatch")
        for case in CASES:
            verify_case(lab, case, pin, report["tests"], report["cases"][case], loader, batches)
    return report


def verify_case(lab, case, pin, tests, expected, loader, batches):
    folder = mtdpolicy.private_dir(lab / case)
    path = folder / "result.json"
    result = read_json(path)
    source_tests = {} if case in ("rollback", "bootstrap") else tests
    require(type(result) is dict and digest(path) == expected and result["case"] == case
            and type(result["boots"]) is list and result["boots"] and result["release"] == pin
            and result["tests"] == source_tests, "stale case receipt")
    parent = dependency(case)
    if parent:
        base = read_json(lab / parent / "result.json")
        require(result["origin"] == base["snapshot"]["flash"] and result["identity"] == base["identity"],
                "changed source snapshot")
        prior = base["boots"][-1]["after"]
    else:
        prior = PENDING.hex()
    if case in ("baseline", "peer4"):
        snapshot = result["snapshot"]
        require(set(snapshot) == {"flash", "disk-id.h", "nandsim.ko"} and
                all(digest(folder / "nand" / n) == h for n, h in snapshot.items()),
                "changed baseline disk")
    ids = set()
    schedule = steps(case)
    require(len(result["boots"]) == len(schedule), "missing boot evidence")
    for n, (event, spec) in enumerate(zip(result["boots"], schedule, strict=True)):
        slot, action, fault, auth, target, phase, refuse, conflict, generation = spec
        log = folder / f"{n:03d}" / "serial"
        require(type(event) is dict and set(event) == {"action", "after", "before", "config",
                "copies", "done", "elapsed", "fault", "login", "restart", "selected",
                "serial_sha256", "slot", "status", "writes"} and type(event["restart"]) is bool
                and digest(log) == event["serial_sha256"] and
                read_json(log.parent / "boot.json") == event and
                (event["slot"], event["action"], event["fault"]) == (slot, action, fault)
                and type(event["elapsed"]) in (float, int) and 0 < event["elapsed"] <= 605,
                "changed boot evidence")
        before = bytes.fromhex(event["before"])
        if conflict:
            require(prior is None and event["copies"] == result["boots"][n-1]["copies"]
                    and event["after"] is None, "conflict was overwritten")
            selected = before
        else:
            require(before.hex() == prior, "discontinuous control history")
            chosen, selected = decide(loader, before)
            require(chosen == slot, "wrong selected slot")
        require(selected.hex() == event["selected"], "wrong preloader transition")
        output = upgrade.read(log, 16 << 20).replace(b"\r", b"")
        legacy = case == "rollback" and n == 1
        if not n and case in ("rollback", "baseline", "bootstrap"):
            check_reset(output)
        actual = evidence(output, action, fault, event["elapsed"], refuse=refuse,
                          conflict=conflict, legacy=legacy)
        require(all(event[k] == v for k, v in actual.items()) and
                (conflict or b"ABCYCLE BOOT " + slot.encode() + b"\n" in output),
                "serial evidence does not match")
        verify_transition(event, spec, selected, legacy, batches[generation])
        if case in CUTS and action == "resume":
            require(event["writes"] == ["root", "sig", "boot"], "wrong resume write set")
        proof = event["login"]
        require((type(proof) is dict) if auth else proof is None, "missing authentication proof")
        if auth:
            require(b"ABCYCLE READY\n" in output and output.index(b"ABCYCLE READY\n") <
                    output.index(b"ABCYCLE AUTH "), "login before service readiness")
            changed = bool(parent) or action == "change"
            require(proof["ssh"] is True and proof["luci"] is True and
                    proof["old_rejected"] is changed and proof["changed"] is changed and
                    [proof["mac"], proof["host"]] == result["identity"] and
                    len(actual["config"]) == 1 and actual["config"][0].split()[1:] ==
                    [proof["host"], proof["mac"]] and proof["boot_id"] not in ids and
                    b"ABCYCLE AUTH " + proof["boot_id"].encode() + b"\n" in output and
                    str(uuid.UUID(proof["boot_id"])) == proof["boot_id"], "wrong login identity")
            ids.add(proof["boot_id"])
        prior = event["after"]
    return result


def verify_transition(event, spec, selected, legacy, batch):
    slot, action, fault, _, target, phase, refuse, conflict, generation = spec
    if conflict:
        return
    active = "ab".index(slot)
    good = "0f0001000e000100" if not active else "0e0001000f000100"
    isolated = "0f0001000e060000" if not active else "0e0600000f000100"
    pending = "0e0001000f050000" if not active else PENDING.hex()
    after = event["after"]
    if fault in COPIES and fault != "copy0":
        n = int(fault[-1])
        require(after is None and event["copies"] == [selected.hex()]*n + [isolated]*(4-n)
                and not event["writes"], "invalid interrupted copy sequence")
        return
    require(event["copies"] == [after]*4, "inconsistent post-boot copies")
    if target:
        require(after == pending and event["restart"], "peer not selected")
        require(event["writes"] == ["root", "sig", "boot"], "incomplete programming")
    elif fault in CUTS + ("sync", "io", "copy0"):
        require(after == isolated, "unsafe partial installation")
        limit = CUTS.index(fault)+1 if fault in CUTS else 0 if fault == "copy0" else 1
        require(event["writes"] == ["root", "sig", "boot"][:limit], "write continued after fault")
    else:
        require(not event["writes"], "unexpected system programming")
        expected = selected.hex()
        if action == "reconcile" and not fault and not refuse:
            expected = good
        if fault == "peer3":
            expected = "0e0301000f000100"
        if legacy:
            require(expected == "0e0600000f010100", "legacy rollback not observed")
        require(after == expected, "unexpected final control")
    if phase:
        require(len(event["status"]) == 1, "missing or ambiguous status")
        status = event["status"][-1]
        require(type(status) is dict and type(status["model"]) is int and
                type(status["serial"]) is int and status["matched_pairs"] is None and
                status["evidence"] == "receipt" and status["result"] == "ok"
                and status["model"] == 8 and status["phase"] == phase
                and status["active"] == slot and status["batch"] == batch and
                status["serial"] == (9 if generation == "9" else 8) and status["control"] == after
                and status["trust"] == "verified" and (phase != "complete" or
                (not status["reason"] and status["state"] == "confirmed")),
                "wrong signed generation or incomplete status")


def dependency(case):
    if case in ("rollback", "bootstrap", "baseline"):
        return None
    return "peer4" if case == "upgrade-a" else "baseline"


def steps(case):
    generation = "field" if case in ("rollback", "bootstrap") else "8"
    sequence = []

    def add(slot, action, fault="", *, auth=False, target=None, phase=None, refuse=False,
            conflict=False):
        sequence.append((slot, action, fault, auth, target, phase, refuse, conflict, generation))

    if case == "rollback":
        add("a", "reconcile", "timeout")
        add("b", "status")
    elif case in ("bootstrap", "baseline"):
        add("a", "reconcile", phase="await-return")
        add("a", "reserve", auth=True)
        add("a", "finish", target=generation, auth=True)
        add("b", "reconcile", phase="complete")
        add("b", "status", auth=True, phase="complete")
        if case == "baseline":
            add("b", "change", auth=True)
    elif case == "peer3":
        add("b", "reconcile", case)
    elif case in ("peer4", "repair-failure"):
        add("b", "reconcile", "peer4", target="8")
        if case == "peer4":
            add("a", "reconcile", phase="complete", auth=True)
        else:
            add("a", "reconcile", "fast-timeout")
            add("b", "reconcile", phase="failed", refuse=True)
            add("b", "status", phase="failed")
    elif case in ("config", "table", "fast-timeout"):
        add("b", "apply", auth=True, target="9")
        generation = "9"
        add("a", "reconcile", case)
        generation = "8"
        add("b", "reconcile", target="8", auth=True)
        add("a", "reconcile", phase="complete", auth=True)
    elif case.startswith("upgrade-") or case in CUTS:
        source = "a" if case == "upgrade-a" else "b"
        peer = "b" if source == "a" else "a"
        if case.startswith("upgrade-"):
            add(source, "apply", auth=True, target="9")
        else:
            add(source, "apply", case, auth=True)
            add(source, "resume", target="9", auth=True)
        generation = "9"
        add(peer, "reconcile", target="9", auth=True)
        add(source, "reconcile", phase="complete", auth=True)
        add(source, "status", phase="complete", auth=True)
    else:
        add("b", "apply", case, auth=True)
        conflict = case in COPIES and case != "copy0"
        add("b", "resume", conflict=conflict, refuse=not conflict)
    return sequence


def decide(folder, control):
    require(len(control) == 8 and {control[0], control[4]} == {14, 15}
            and all(control[i+1] <= 6 and control[i+2] <= 1 and not control[i+3]
                    for i in (0, 4)), "invalid AB0 state")
    active = 0 if control[0] == 15 else 1
    if control[4*active+1] == 6:
        active ^= 1
    slot = "ab"[active]
    selected = ab.selection(folder, control, slot)
    require(selected[4*active] == 15, "loader priority mismatch")
    return slot, selected


class Partition:
    def __init__(self, medium, slot):
        self.medium = medium
        self.start = mtdpolicy.geometry()[abupdate.SLOTS[slot][0]][1]
        self.offset = 0

    def read(self, size):
        require(self.offset + size <= ubi.ROOT_LIMIT, "read outside root")
        data = self.medium.read(self.start + self.offset, size)
        self.offset += size
        return data


def inspect(medium, candidate, *, interrupted=False):
    medium.verify_loader_input(candidate.bundle)
    return persistcheck.verify_stream(Partition(medium, candidate.bundle.slot),
                                      candidate.volume, expanded=True, interrupted=interrupted)


def records(medium):
    start = mtdpolicy.geometry()[3][1] + 2048
    copies = [medium.read(start + i * ubi.PEB, 32) for i in range(4)]
    require(all(c[:8] == b"\0AB0" + b"\xff"*4 and c[16:] == copies[0][16:]
                for c in copies), "bad AB0 envelope")
    return [c[8:16] for c in copies]


def prepare_tests(opts, refs):
    dest = opts.lab / "test"
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=opts.lab) as name:
            tmp = Path(name)
            out = tmp / "test"
            out.mkdir()
            key, pub = tmp / "key", out / "public"
            subprocess.run([upgrade.USIGN, "-G", "-s", key, "-p", pub], check=True)
            for name in ("initial", "changed"):
                (out / name).write_text(secrets.token_hex(18))
            for serial in ("8", "9"):
                target = out / serial
                target.mkdir()
                subprocess.run([sys.executable, "-B", "-m", "firmware.abrelease", "build",
                                opts.package, opts.accepted, opts.backup, pub, key,
                                target / "release", "--serial", serial], check=True, cwd=TOP,
                               env=dict(os.environ, RG500L_TRIAL_SECRET=(out / "initial").read_text()))
            out.rename(dest)
    mtdpolicy.private_dir(dest)
    pub = dest / "public"
    require(upgrade.read(pub, 4096) != upgrade.read(opts.public, 4096), "reused field key")
    opts.initial, opts.changed = (ar._read(dest / n, 64).decode() for n in ("initial", "changed"))
    require(opts.initial != opts.changed and all(re.fullmatch("[0-9a-f]{36}", v)
            for v in (opts.initial, opts.changed)), "invalid simulation credentials")
    for serial in ("8", "9"):
        folder = dest / serial
        pin = read_pin(folder / "release.pin")
        pair = ar.verify(folder / "release", pub, pin, opts.backup)
        require(pair[0]["serial"] == int(serial), "wrong test generation")
        opts.tests[serial] = pin
        opts.releases[serial] = pair
    abseed.verify_bootstrap(dest / "8", opts.releases["8"], pub, opts.tests["8"],
                            opts.backup, refs)


def scanner(folder, candidate, rollback):
    b = candidate.bundle
    tmp = folder / ("scanner-" + b.slot)
    tmp.mkdir()
    dual.release_initramfs(tmp, ubi.payload(candidate.volume), candidate.volume, b.slot,
                           rollback=rollback)
    # The physical boot hook includes OpenWrt's original set_state definition.
    # Keep it in the guest too, after adapting only the early ROM path and I/O.
    prefix = (abbuild.NAND / "01_rg500l_ab").read_bytes()
    mode = mtdpolicy.release_action(b.slot, rollback)
    prefix = prefix.replace(b"@SLOT@", b.slot.encode()).replace(b"@ACTION@", mode.encode())
    script = (tmp / "preinit").read_bytes()
    require(script.startswith(prefix + b"\n") and b"set_state" in script[len(prefix):],
            "incomplete OpenWrt preinit")
    with (folder / "hook").open("ab") as out:
        out.write(script[len(prefix):])
    src = folder / ("scan-" + b.slot + ".c")
    src.write_text(f"""#define RESIDENT
#define RESIDENT_WRITABLE_MASK RG_EXPECTED_MASK
#define ROOT_BYTES {len(candidate.volume)}
#define ROOT_DIGEST "{fullimage.sha(candidate.volume)}"
#define main unused_init_{b.slot}
#include "{tmp}/model.c"
#undef main
void scan_{b.slot}(int fd)
{{
    log_fd = STDERR_FILENO;
    check_root_mtd(fd);
    check_initialized(fd);
}}
""")
    return src


def make_inputs(opts, folder, pair, initial, active, before, selected, cmd, fault, cpio, *, factory=False):
    pebs = ab.PEBS
    nand_args = cycle.NAND_ARGS
    if factory:
        pm = mtdpolicy.geometry()
        end = 0
        for _, offset, size in pm:
            require(offset == end and size % ubi.PEB == 0, "noncontiguous factory NAND geometry")
            end += size
        require(0 < end < cycle.PAGE * cycle.PAGES, "missing NAND spare tail")
        pebs = (*[size // ubi.PEB for _, _, size in pm], (cycle.PAGE * cycle.PAGES - end) // ubi.PEB)
        nand_args = nand_args.split("parts=")[0] + "parts=" + ",".join(map(str, pebs[:-1]))
    rows = [f'#define EXPECTED_CMD "{cmd}\\n"', f'#define INITIAL {int(initial)}',
            f'#define ACTIVE {active}', f'#define FAULT "{fault}"',
            f'#define ROOT_LEBS {len(pair[active].volume)//ubi.LEB}',
            f'#define NAND_ARGS "{nand_args}"',
            "static const unsigned sizes[] = {" + ",".join(map(str, pebs)) + "};",
            "static const unsigned char transitions[][8] = {" +
            ",".join("{" + ",".join(map(str, v)) + "}" for v in (before, selected)) + "};"]

    if factory:
        rows.append("#define FACTORY_OTA 1")

    def member(name, data):
        if initial:
            (folder / name).write_bytes(data)
            cpio.append(f"file /mnt/{name} {folder}/{name} 400 0 0")
        return f'{{"/mnt/{name}",{len(data)},"{fullimage.sha(data)}"}}'

    parts = ["{" + ",".join(member(f"{c.bundle.slot}{i}", raw)
             for i, raw in enumerate(c.bundle.parts())) + "}" for c in pair]
    rows += ["static const struct piece parts[2][3] = {" + ",".join(parts) + "};",
             "static const char *roots[] = {" +
             ",".join(f'"{fullimage.sha(c.volume)}"' for c in pair) + "};"]
    if initial:
        layout = mtdpolicy.geometry()
        items = sorted((index, name, b) for name, (a, b) in ar.slot_pairs().items()
                       if name not in ar.SYSTEM for index in (a, b))
        blobs, offsets, shared = [], [], {}
        for index, name, source in items:
            _, offset, size = layout[index]
            key = source if factory else index
            if key not in shared:
                data = upgrade.read(opts.backup / f"mtd{source}", size)
                require(len(data) == size and fullimage.sha(data) == opts.pins[name],
                        "wrong simulated baseline " + name)
                shared[key] = member(f"mtd{key}", data)
            blobs.append(shared[key])
            offsets.append(str(offset))
        rows += ["static const struct piece pinned[] = {" + ",".join(blobs) + "};",
                 "static const unsigned offsets[] = {" + ",".join(offsets) + "};"]
    (folder / "inputs.h").write_text("\n".join(rows) + "\n")


def ramdisk(opts, disk, tmp, pair, initial, active, before, selected, cmd, action, fault, auth=False):
    mode = mtdpolicy.release_action("ab"[active], fault == "timeout")
    factory = action in ("factory-submit", "factory-confirm")
    prepare = "--prepare-factory" if factory else "--prepare-virtual"
    probe = SRC / ("abfactory-check" if factory else "abcycle-check")
    subprocess.run(["bash", SRC / "abcycle-check", prepare, tmp, "ab"[active], mode], cwd=TOP, check=True)
    cpio = [f"dir /{n} 755 0 0" for n in ("dev", "proc", "sys", "mnt", "base", "rw", "new")]
    cpio += ["nod /dev/console 600 0 0 c 5 1", f"file /init {tmp}/init 755 0 0",
             f"file /sim.ko {disk}/nandsim.ko 400 0 0", f"file /probe {probe} 700 0 0",
             f"file /hook {tmp}/hook 444 0 0", f"file /mnt/manager {tmp}/rg-ab 700 0 0"]
    fields = {"token": opts.token, "action": action, "fault": fault, "auth": str(int(auth))}
    if action == "change":
        fields["new-login"] = opts.changed
    for name, value in fields.items():
        (tmp / name).write_text(value + "\n")
        cpio.append(f"file /mnt/{name} {tmp}/{name} 400 0 0")
    if action == "apply":
        source = opts.lab / "test/9/release"
        ar.authenticate(source, opts.lab / "test/public", opts.tests["9"])
        for name in ("incoming", "incoming/a", "incoming/b"):
            cpio.append(f"dir /mnt/{name} 700 0 0")
        for name in ("manifest.json", "manifest.sig", *(f"{s}/{p}" for s in "ab" for p in abupdate.NAMES)):
            cpio.append(f"file /mnt/incoming/{name} {source}/{name} 600 0 0")
    if factory:
        abbuild.program(tmp, "modem-cli", (SRC / "abfactory-modem.c",),
                        flags=(f"-DSIM_ENDC={json.dumps(opts.endc)}",))
        cpio.append(f"file /mnt/modem-cli {tmp}/modem-cli 500 0 0")
        if action == "factory-submit":
            cpio.append(f"file /mnt/ota.tar {opts.archive} 400 0 0")
    make_inputs(opts, tmp, pair, initial, active, before, selected, cmd, fault, cpio, factory=factory)
    abbuild.headers(tmp, opts.pins, opts.refs, opts.backup)
    flags = ("-I", disk, "-I", SRC, "-Wno-unused-function", "-Wno-unused-const-variable")
    runtime = tuple(n for n in abbuild.RUNTIME if n not in ("abboard.c", "abio.c"))
    # Only annotate refusals in the disposable copy. Do not log host keys,
    # snapshots, CLI arguments, or the trial login.
    manager = tmp / "guest-manager.c"
    source = (abbuild.NAND / "abmanager.c").read_text()
    manager.write_text(source.replace("return -1;",
        r'do { dprintf(2,"ABCYCLE manager refused line %d errno %d\n",__LINE__,errno); return -1; } while (0);'))
    entry = SRC / "abfactory-entry.c" if factory else manager
    abbuild.manager(tmp, entry, flags=flags, sources=(*runtime, SRC / "abvirtual.c"))
    scans = [] if len(pair[active].volume) == 123 * ubi.LEB else [
        scanner(tmp, pair[active], fault == "timeout")]
    abbuild.program(tmp, "init", (SRC / "abcycle.c", *scans), flags=flags)
    (tmp / "list").write_text("\n".join(cpio) + "\n")
    with (tmp / "rd").open("wb") as dest, gzip.GzipFile(fileobj=dest, mode="wb", compresslevel=1,
                                                       mtime=0) as archive:
        with subprocess.Popen([opts.linux / "usr/gen_init_cpio", "-t", "0", tmp / "list"],
                              stdout=subprocess.PIPE) as p:
            shutil.copyfileobj(p.stdout, archive, 1 << 20)
            require(p.wait() == 0, "initramfs generation failed")
    require(initial or action == "apply" or (tmp / "rd").stat().st_size < 5 << 20,
            "unexpected recovery payload")



def login(tmp, ports, secret, reject, changed):
    ssh, https = ports
    helper = tmp / "ask"
    helper.write_text('#!/bin/sh\nexec cat "$RG_PIPE"\n')
    helper.chmod(0o700)
    proof = "set -e; id -u; cat /proc/sys/kernel/random/boot_id; sha256sum /etc/rg500l/macs /etc/dropbear/dropbear_ed25519_host_key"
    if changed:
        proof += "; uci get system.@system[0].hostname; uci get network.wan.apn"
    args = ["ssh", "-F", "/dev/null", "-o", "IdentityAgent=none", "-o", "PubkeyAuthentication=no",
            "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=5",
            "-o", "GlobalKnownHostsFile=/dev/null", "-o", f"UserKnownHostsFile={tmp}/hosts",
            "-o", "StrictHostKeyChecking=accept-new", "-o", "LogLevel=ERROR",
            "-p", str(ssh), "root@127.0.0.1", proof]

    def attempt(value, command=proof):
        rd, wr = os.pipe()
        try:
            os.write(wr, value.encode() + b"\n")
        finally:
            os.close(wr)
        try:
            env = dict(os.environ, SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE="force",
                       DISPLAY=":0", LC_ALL="C", RG_PIPE=f"/proc/{os.getpid()}/fd/{rd}")
            return subprocess.run([*args[:-1], command], stdin=subprocess.DEVNULL, capture_output=True,
                                  env=env, timeout=12, start_new_session=True)
        finally:
            os.close(rd)

    result = attempt(secret)
    if result.returncode:
        category = next((s for s in ("Permission denied", "Connection timed out",
                         "Connection refused", "Connection reset", "Connection closed",
                         "Host key verification failed") if s.encode() in result.stderr), "protocol")
        raise ValueError(f"guest SSH {category}, exit {result.returncode}")
    lines = result.stdout.decode().splitlines()
    require(result.returncode == 0 and len(lines) == (6 if changed else 4) and lines[0] == "0"
            and (not changed or lines[4:] == ["RG500L-AB-test", "abtest"]), "SSH login or migration failed")
    boot_id = str(uuid.UUID(lines[1]))
    hashes = [line.split()[0] for line in lines[2:4]]
    require(all(re.fullmatch("[a-f0-9]{64}", h) for h in hashes), "missing identity")
    check.login(https, secret=secret)
    if reject is not None:
        denied = attempt(reject)
        require(denied.returncode == 255 and b"Permission denied" in denied.stderr,
                "old SSH login rejection unproven")
        check.login(https, secret=reject, expect_rejection=True)
    release = attempt(secret, f'test "$(cat /proc/sys/kernel/random/boot_id)" = {boot_id} && '
                              'cat /proc/sys/kernel/random/boot_id > /tmp/ab-login-ok')
    require(release.returncode == 0, "authenticated boot changed")
    return dict(boot_id=boot_id, mac=hashes[0], host=hashes[1], ssh=True, luci=True,
                old_rejected=reject is not None, changed=changed)


def execute(opts, disk, tmp, folder, cmdline, credentials, mode):
    cmd, env, ssh, https = check.qemu_command(opts.linux / "arch/arm64/boot/Image")
    cmd[-1] = cmdline
    cmd[cmd.index("-m")+1] = "2048"
    # virtio discovery order is not stable across QEMU machine versions.
    cmd[cmd.index("-netdev")+1] = "user,id=lan,restrict=on,ipv6=off"
    cmd[cmd.index("virtio-net-device,netdev=lan")] += ",mac=02:00:00:00:78:01"
    mgmt = ("user,id=usb,restrict=on,ipv6=off,net=192.168.77.0/24,host=192.168.77.2,"
            f"hostfwd=tcp:127.0.0.1:{ssh}-192.168.77.1:22,"
            f"hostfwd=tcp:127.0.0.1:{https}-192.168.77.1:443")
    cmd += ["-no-user-config", "-initrd", tmp / "rd", "-drive",
            f"file={disk}/flash,format=raw,if=none,id=nand", "-device", "virtio-blk-device,drive=nand",
            "-netdev", mgmt, "-device", "virtio-net-device,netdev=usb,mac=02:00:00:00:77:01"]
    dtb = tmp / "virt.dtb"
    subprocess.run([*cmd, "-machine", f"dumpdtb={dtb}"], env=env, cwd=tmp, check=True, timeout=20)
    subprocess.run(["fdtput", "-t", "s", dtb, "/chosen", "rg500l,action", mode], check=True)
    cmd.extend(("-dtb", dtb))
    start = time.monotonic()
    trace = folder / "serial"
    auth = None
    with trace.open("xb") as log, subprocess.Popen(cmd, env=env, cwd=tmp, stdin=subprocess.DEVNULL,
                                                   stdout=log, stderr=subprocess.STDOUT) as proc:
        try:
            with trace.open("rb") as stream:
                tail = b""
                while proc.poll() is None:
                    require(time.monotonic() - start < 600, "guest timed out")
                    if credentials and not auth:
                        tail = tail[-32:] + stream.read()
                        if b"ABCYCLE READY" in tail:
                            auth = login(tmp, (ssh, https), *credentials)
                    try:
                        proc.wait(timeout=0.25)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    output = trace.read_bytes().replace(b"\r", b"")
    require(proc.returncode == 0 and b"Kernel panic" not in output and
            (not credentials or auth), f"guest failed, see {trace}")
    return output, round(time.monotonic()-start, 3), auth


def check_reset(output):
    lines = output.splitlines()
    require(lines.count(b"ABCYCLE RESET") == 1 and lines.count(b"ABCYCLE CLEAN") == 1 and
            lines.index(b"ABCYCLE RESET") < lines.index(b"ABCYCLE CLEAN"),
            "old configuration reset not proven")


def check_cut_page(medium, slot, fault, output):
    part = abupdate.SLOTS[slot][CUTS.index(fault)]
    start = mtdpolicy.geometry()[part][1]
    index = start // cycle.PAGE // 8
    block = medium.bitmap[index:index + ubi.PEB // cycle.PAGE // 8]
    require(int.from_bytes(block, "little") == 1, "wrong interrupted NAND page map")
    first = medium.read(start, cycle.PAGE)
    require(first != b"\xff" * cycle.PAGE and
            re.findall(rb"^ABCYCLE PAGE (.+)$", output, re.M) == [fullimage.sha(first).encode()],
            "interrupted NAND page missing or changed")


def evidence(output, action, fault, elapsed, *, refuse=False, conflict=False, legacy=False):
    def matches(pattern):
        return re.findall("^ABCYCLE " + pattern + "$", output.decode(errors="replace"), re.M)

    writes = matches("WRITE (root|sig|boot)")
    require(writes == [s for s in ("root", "sig", "boot") if s in writes],
            "duplicate or out-of-order program")
    done = matches("DONE " + action + " ([0-9]+)")
    require(len(matches("CREDENTIAL-EXPORT")) == int(action == "change"),
            "missing or misplaced post-change configuration export")
    restart = b"Restarting system" in output
    require(b"ABCYCLE-STOP" not in output and b"RG-AB STOP" not in output, "guest invariant failed")
    require(matches("CUT (.+)") == ([fault] if fault else []), "wrong injected fault")
    require(len(matches("PAGE [0-9a-f]{64}")) == int(fault in CUTS),
            "missing or misplaced interrupted page evidence")
    if conflict:
        require(matches("CONFLICT") and not writes and not restart, "control conflict accepted")
    elif legacy:
        require(matches("OLD-B") and not writes and not restart, "missing old B verification")
    elif refuse:
        require(len(done) == 1 and done != ["0"] and not restart and not writes, "unsafe retry")
    elif fault in CUTS + COPIES:
        require(not done and not restart, "interrupted guest kept running")
    elif fault in ("config", "table", "timeout", "fast-timeout"):
        if fault == "table":
            require(b"RG-OVERLAY uninitialized\nRG-OVERLAY FAIL\n" in output and
                    b"ABCYCLE READY" not in output, "missing pre-attach table rejection")
        if fault == "timeout":
            times = re.findall(rb"\[\s*([0-9]+[.][0-9]+)\]\s+reboot: Restarting system", output)
            require(len(times) == 1 and float(times[0]) >= 300, "short guest timeout")
        require(restart and not writes and (fault != "timeout" or elapsed >= 300),
                "missing actual rollback restart")
    elif fault in ("io", "ecc", "sync"):
        require(len(done) == 1 and done != ["0"] and not restart, "I/O failure ignored")
    else:
        require(done == ["0"] or (restart and not done), "guest action failed")
    status = [json.loads(s, object_pairs_hook=ar._unique) for s in matches("STATUS (.+)")]
    return dict(writes=writes, restart=restart, status=status, done=done,
                config=matches("CONFIG ([a-f0-9]{64} [a-f0-9]{64} [a-f0-9]{64})"))


class Run:
    def __init__(self, opts, case, folder, source=None):
        self.opts, self.case, self.folder = opts, case, folder
        self.boots = []
        self.field = case in ("rollback", "bootstrap")
        self.serial = "field" if self.field else "8"
        self.changed = source is not None
        self.disk = folder / "nand"
        self.disk.mkdir()
        self.pair = list(opts.releases[self.serial][1])
        self.origin = None
        if source is not None:
            prev = opts.lab / source
            for name in ("flash", "disk-id.h", "nandsim.ko"):
                subprocess.run(["cp", "--reflink=auto", "--sparse=always", prev / "nand" / name,
                                self.disk / name], check=True)
            receipt = read_json(prev / "result.json")
            self.identity = receipt["identity"]
            self.origin = digest(self.disk / "flash")
            require(self.origin == receipt["snapshot"]["flash"], "unexpected source flash")
        else:
            self.identity = None
            cycle.prepare_simulator(self.disk, opts.linux, opts.token)
            src = opts.release.parent if self.field else opts.lab / "test/8"
            rollback = case == "rollback"
            with tempfile.TemporaryDirectory(dir=src) as name:
                path = Path(name) / "seed.ubi"
                abseed.make(src, opts.releases[self.serial], "a", "rollback-test" if rollback else
                            "bootstrap", str(uuid.uuid4()), path)
                media = path.read_bytes()
            a = self.pair[0]
            self.pair[0] = replace(a, bundle=replace(a.bundle, media=media,
                boot=opts.extras["rollback.img"] if rollback else a.bundle.boot))
            self.pair[1] = opts.legacy
        self.initial = source is None

    def medium(self):
        return cycle.Medium(self.disk / "flash", self.opts.token)

    def step(self, slot, action, fault="", *, auth=False, target=None, phase=None, refuse=False, conflict=False):
        opts = self.opts
        folder = self.folder / f"{len(self.boots):03d}"
        folder.mkdir()
        active = "ab".index(slot)
        peer = 1-active
        legacy = len(self.pair[active].volume) == 123 * ubi.LEB
        before = PENDING
        original = None
        if not self.initial:
            medium = self.medium()
            previous = records(medium)
            before = previous[0] if conflict else medium.control()
            if legacy:
                medium.verify_loader_input(self.pair[active].bundle)
            else:
                inspect(medium, self.pair[active], interrupted=action == "resume")
            original = medium.slot("ab"[peer])
            unchanged = medium.immutable(slot)
        chosen, selected = (slot, before) if conflict else decide(opts.lab, before)
        require(chosen == slot, "unexpected preloader slot")
        cmd = (f"console=ttyAMA0 panic=1 usbcore.nousb loglevel=5 rgtest={opts.token} "
               f"bootslot={slot} rgstage={action}")
        print(self.case, len(self.boots), slot, action, fault, before.hex(), selected.hex(), flush=True)
        credentials = None
        if auth:
            value = opts.field_login if self.field else opts.changed if self.changed else opts.initial
            require(value, "field login required for this acceptance case")
            credentials = (value, opts.initial if self.changed else None, self.changed)
        with tempfile.TemporaryDirectory(dir=folder) as name:
            tmp = Path(name)
            ramdisk(opts, self.disk, tmp, self.pair, self.initial, active, before, selected,
                    cmd, action, fault, auth)
            output, elapsed, login_proof = execute(opts, self.disk, tmp, folder, cmd, credentials,
                                            mtdpolicy.release_action(slot, fault == "timeout"))
        event = evidence(output, action, fault, elapsed, refuse=refuse, conflict=conflict, legacy=legacy)
        if not conflict:
            require(b"ABCYCLE BOOT " + slot.encode() + b"\n" in output, "wrong boot marker")
        medium = self.medium()
        copies = records(medium)
        if fault in CUTS:
            check_cut_page(medium, "ab"[peer], fault, output)
        if conflict:
            require(previous == copies and len(set(copies)) > 1, "conflicting controls overwritten")
            after = None
        elif fault in COPIES and fault != "copy0":
            n = int(fault[-1])
            require(copies[:n] == [selected]*n and copies[n:] == [copies[-1]]*(4-n)
                    and copies[-1] != selected, "wrong interrupted control copies")
            after = None
        else:
            after = medium.control()
        if not self.initial:
            require(medium.immutable(slot) == unchanged, "active boot/signature changed")
        if not event["writes"] and original is not None and fault not in CUTS + ("io", "sync"):
            require(medium.slot("ab"[peer]) == original, "silent peer modification")
        if self.initial:
            medium.verify_loader_input(self.pair[1].bundle)
            check_reset(output)
            old = self.pair[1]
            media = Partition(medium, "b").read(ubi.ROOT_LIMIT)
            require(re.findall(rb"^ABCYCLE OLD-B-MEDIA ([0-9a-f]{64})$", output, re.M) ==
                    [fullimage.sha(media).encode()] and ubi.root_volume(media) == old.volume,
                    "installed legacy B changed")
            self.pair[1] = replace(old, bundle=replace(old.bundle, media=media))
        if target:
            self.pair[peer] = opts.releases[target][1][peer]
            inspect(medium, self.pair[peer])
            require(after == (PENDING if peer == 0 else PENDING[4:] + PENDING[:4]) and event["restart"],
                    "missing pending peer reboot")
        elif fault not in CUTS + ("io", "sync"):
            require(not event["writes"], "unexpected system writes")
        if phase:
            require(event["status"], "missing guest status")
            status = event["status"][-1]
            require(status["active"] == slot and status["phase"] == phase and
                    status["batch"] == opts.releases[self.serial][0]["batch"] and
                    status["control"] == after.hex() and status["trust"] == "verified" and
                    status["evidence"] == "receipt" and status["matched_pairs"] is None,
                    "incorrect guest evidence")
        if login_proof:
            identity = [login_proof["mac"], login_proof["host"]]
            require(self.identity is None or identity == self.identity, "management identity changed")
            self.identity = identity
        event.update(slot=slot, action=action, fault=fault, elapsed=elapsed, before=before.hex(),
                     selected=selected.hex(), after=after.hex() if after else None,
                     copies=[v.hex() for v in copies], login=login_proof,
                     serial_sha256=digest(folder / "serial"))
        publish(folder / "boot.json", event)
        self.boots.append(event)
        self.initial = False
        return event

    def exercise(self):
        for spec in steps(self.case):
            slot, action, fault, auth, target, phase, refuse, conflict, self.serial = spec
            if action == "change":
                self.changed = True
            event = self.step(slot, action, fault, auth=auth, target=target, phase=phase,
                              refuse=refuse, conflict=conflict)
            verify_transition(event, spec, bytes.fromhex(event["selected"]),
                              self.case == "rollback" and slot == "b",
                              self.opts.releases[self.serial][0]["batch"])
        case = self.case
        ids = [e["login"]["boot_id"] for e in self.boots if e["login"]]
        require(len(ids) == len(set(ids)), "replayed boot identity")
        result = dict(case=case, release=self.opts.pin, tests={} if self.field else self.opts.tests,
                      boots=self.boots,
                      identity=self.identity, origin=self.origin)
        if case in ("baseline", "peer4"):
            result["snapshot"] = {n: digest(self.disk / n) for n in ("flash", "disk-id.h", "nandsim.ko")}
        else:
            shutil.rmtree(self.disk)
        publish(self.folder / "result.json", result)


def run(opts):
    opts.field_login = os.environ.pop("RG500L_TRIAL_SECRET", None)
    require(not opts.field_login or (not opts.field_login.startswith("{{") and
            not any(c in opts.field_login for c in "\r\n") and len(opts.field_login.encode()) <= 256),
            "invalid field login")
    require(opts.lab.is_relative_to(WORK) and opts.lab == opts.lab.resolve() and
            opts.release.name == "release" and opts.lab.parent == opts.release.parent and
            opts.lab.name not in ("bootstrap", "release") and
            not re.search(r"[\s,]", str(opts.lab)), "unsafe lab path")
    opts.lab.mkdir(mode=0o700, exist_ok=True)
    mtdpolicy.private_dir(opts.lab)
    with (opts.lab / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_locked(opts)


def case_groups():
    # Only baseline and peer4 supply disk snapshots to subsequent cases.
    # Every reader copies its own disk and verifies the origin before boot.
    roots = ("rollback", "bootstrap", "baseline")
    return (roots, ("peer4",), tuple(n for n in CASES if n not in (*roots, "peer4")))


def run_locked(opts):
    lab = opts.lab
    for attr, env in (("package", "RG_CELLULAR_PACKAGE"), ("accepted", "RG_RESIDENT_BOOT"),
                      ("backup", "RG_AB_BACKUP")):
        require(os.environ.get(env), f"{env} required")
        setattr(opts, attr, Path(os.environ[env]).absolute())
    opts.pin = read_pin(opts.pin_file)
    opts.refs = abhealth.references(opts.package, opts.accepted, opts.backup)
    opts.pins = ar.pins_from_backup(opts.backup)
    field = ar.verify(opts.release, opts.public, opts.pin, opts.backup)
    opts.extras = abseed.verify_bootstrap(opts.release.parent, field, opts.public, opts.pin,
                                          opts.backup, opts.refs)
    old = abupdate.Bundle("b", upgrade.read(opts.old_b / "root.squashfs", ubi.ROOT_LIMIT),
                          upgrade.read(opts.old_b / upgrade.SIG, 3680),
                          upgrade.read(opts.old_b / upgrade.BOOT, 32 << 20))
    opts.legacy = ar.Candidate(old, "", "", old.validate())
    opts.releases = {"field": field}
    opts.tests = {}
    ab.preloader(lab, opts.program)
    bridge = bridge_receipt(lab, opts.release.parent, opts.pin)
    state = lab / "session.json"
    if state.exists():
        saved = read_json(state)
        require(saved["release"] == opts.pin and re.fullmatch("ab-[0-9a-f]{24}", saved["token"]),
                "lab belongs to a different release")
        opts.token = saved["token"]
    else:
        opts.token = "ab-" + secrets.token_hex(12)
        publish(state, dict(release=opts.pin, token=opts.token))
    acceptance = lab / "acceptance.json"
    acceptance.unlink(missing_ok=True)
    publish(lab / "bridge.json", bridge)
    wanted = set(opts.case or CASES)
    if wanted - {"rollback", "bootstrap"} or (lab / "test").exists():
        prepare_tests(opts, opts.refs)
    if opts.case and "baseline" in opts.case:
        wanted.update(n for n in CASES if dependency(n) and (lab / n / "result.json").exists())
    if opts.case and "peer4" in opts.case and (lab / "upgrade-a/result.json").exists():
        wanted.add("upgrade-a")
    if "upgrade-a" in wanted:
        wanted.add("peer4")
    if wanted - {"rollback", "bootstrap"}:
        wanted.add("baseline")
    receipts = {}
    rebuilt = set()
    batches = {k: v[0]["batch"] for k, v in opts.releases.items()}

    def exercise(case):
        folder = lab / case
        path = folder / "result.json"
        parent = dependency(case)
        if path.exists() and case not in (opts.case or ()) and parent not in rebuilt:
            saved = read_json(path)
            if saved["tests"] == ({} if case in ("rollback", "bootstrap") else opts.tests):
                receipt = digest(path)
                verify_case(lab, case, opts.pin, opts.tests, receipt, lab, batches)
                return receipt, False
        if case not in wanted:
            return None, False
        if folder.exists():
            folder.rename(lab / f"{case}.previous.{time.time_ns()}")
        folder.mkdir()
        Run(opts, case, folder, parent).exercise()
        receipt = digest(path)
        verify_case(lab, case, opts.pin, opts.tests, receipt, lab, batches)
        print("PASS", case, receipt, flush=True)
        return receipt, True

    workers = getattr(opts, "jobs", 1)
    require(type(workers) is int and 1 <= workers <= 4, "invalid guest count")
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for group in case_groups():
            # No thread may advance a parent snapshot during its readers.
            results = list(pool.map(exercise, group))
            for case, (receipt, changed) in zip(group, results, strict=True):
                if receipt:
                    receipts[case] = receipt
                if changed:
                    rebuilt.add(case)
    if set(receipts) == set(CASES):
        report = dict(format=FORMAT, release=opts.pin, serial=8, batch=field[0]["batch"],
                      tests=opts.tests, cases=receipts, bridge=digest(lab / "bridge.json"))
        check_report(lab, opts.pin, report)
        publish(acceptance, report)
        print("PASS", acceptance)
    else:
        require(opts.case, "incomplete acceptance")
        print("Partial run only", sorted(receipts))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("release", "pin_file", "public", "program", "linux", "old_b", "lab"):
        parser.add_argument(name, type=lambda p: Path(p).absolute())
    parser.add_argument("--jobs", type=int, choices=range(1, 5), default=1,
                        help="isolated guests to run concurrently on independent flash copies")
    parser.add_argument("--case", choices=CASES, action="append",
                        help="rerun a case from its verified snapshot; repeat for multiple cases")
    run(parser.parse_args())


if __name__ == "__main__":
    main()
