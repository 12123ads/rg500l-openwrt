"""One-shot AB256 field acceptance. Never retry an ambiguous operation."""
import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import time
from dataclasses import dataclass

from kernel import trial
from kernel.mtk import require
from . import (abhealth, abrelease, abseed, abupdate, downloadreturn,
               mtdpolicy, resident, ubi, upgrade)


def _file(path):
    st = path.lstat()
    require(st.st_mode == stat.S_IFREG | 0o600 and st.st_nlink == 1 and
            st.st_uid == os.getuid(), "unsafe field record")
    return path


def _save(path, record):
    data = (json.dumps(record, ensure_ascii=True, sort_keys=True,
                       separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    require(len(data) <= 65536, "oversize field record")
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def _read(path):
    return json.loads(upgrade.read(_file(path), 65536).decode("ascii"),
                      object_pairs_hook=abrelease._unique)


@dataclass(frozen=True)
class Context:
    run: Path
    pin: str
    public: Path
    backup: Path
    old_b: Path
    old_hosts: Path
    spft: Path
    accepted: Path
    package: Path
    refs: object
    release: tuple
    extras: dict
    port: str = "1-1.4"

    @property
    def journal(self):
        return self.run / "field"

    def event(self, name, **fields):
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", name), "invalid field stage")
        folder = mtdpolicy.private_dir(self.journal)
        _save(folder / (name + ".json"), dict(release=self.pin, stage=name,
                                             time=int(time.time()), evidence=fields))


def _env(name):
    value = os.environ.get("RG_" + name)
    require(value and Path(value).is_absolute(), f"absolute RG_{name} required")
    return Path(value)


@dataclass(frozen=True)
class History:
    run: Path
    pin: str
    release: tuple
    port: str = "1-1.4"

    @property
    def journal(self):
        return self.run / "field"


def bind(run, *, records_only=False):
    """Read historical receipts independently of the current build recipe."""
    from .sim import abcycle

    run = mtdpolicy.private_dir(run.absolute())
    require(run.resolve() == run, "linked working directory")
    pin = abcycle.read_pin(_file(run / "release.pin"))
    public = _env("AB_PUBLIC")
    if records_only:
        _, data, bundles = abrelease.authenticate(run / "release", public, pin)
        report = abcycle.read_json(run / "lab/acceptance.json")
        require(data["serial"] == 8 and report["batch"] == data["batch"] and
                report["release"] == pin and report["format"] == abcycle.FORMAT and
                set(report["cases"]) == set(abcycle.CASES) and
                all(abcycle.digest(run / "lab" / case / "result.json") == digest
                    for case, digest in report["cases"].items()), "wrong field batch")
        bootstrap = run / "bootstrap"
        upgrade.check_signature(abrelease._read(bootstrap / "manifest.json", 4096),
                                abrelease._read(bootstrap / "manifest.sig", 256), public)
        return History(run, pin, (data, bundles))
    report = abcycle.verify_receipt(run / "lab", pin)
    backup = _env("AB_BACKUP")
    package, accepted = _env("CELLULAR_PACKAGE"), _env("RESIDENT_BOOT")
    refs = abhealth.references(package, accepted, backup)
    require(refs[2] == abhealth.KERNEL and refs[1] == abupdate.A_VOLUME,
            "wrong prior A or fixed-A variant")
    old_b = mtdpolicy.private_dir(_env("OLD_B"))
    old = abupdate.Bundle("b", upgrade.read(old_b / "root.squashfs", ubi.ROOT_LIMIT),
                          upgrade.read(old_b / "root_ro.sig", 3680),
                          upgrade.read(old_b / upgrade.BOOT, 32 << 20))
    old.validate()
    release = abrelease.verify(run / "release", public, pin, backup)
    require(release[0]["serial"] == 8 and report["batch"] == release[0]["batch"],
            "unrehearsed release")
    extras = abseed.verify_bootstrap(run, release, public, pin, backup, refs)
    return Context(run, pin, public, backup, old_b, _env("OLD_HOSTS"), _env("SPFT_HOME"),
                   accepted, package, refs, release, extras)


def _usb(ctx):
    base = Path("/sys/bus/usb/devices")
    seen = []
    for dev in base.iterdir():
        if ":" in dev.name or not (dev / "idVendor").is_file():
            continue
        vid = (dev / "idVendor").read_text().strip()
        pid = (dev / "idProduct").read_text().strip()
        if (vid, pid) in {("1d6b", "0104"), ("2c7c", "7003"),
                          ("0e8d", "0003"), ("0e8d", "2000")}:
            seen.append((dev.name, vid + ":" + pid))
    require(len(seen) == 1 and seen[0][0] == ctx.port, "missing, wrong or ambiguous USB device")
    return seen[0][1]


def _iface(ctx):
    root = Path("/sys/class/net")
    match = [p.name for p in root.iterdir() if (p / "device").exists() and
             (p / "device").resolve(strict=True).parent.name == ctx.port]
    require(len(match) == 1 and downloadreturn.usb_port(match[0]) == ctx.port,
            "no unique direct ECM path")
    return match[0]


def _wait(ctx, usb, timeout):
    """Wait for transport enumeration, never retry a device action."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if _usb(ctx) == usb:
                if usb == "1d6b:0104":
                    _iface(ctx)
                return
        except (FileNotFoundError, ValueError, subprocess.CalledProcessError):
            pass
        time.sleep(0.5)
    raise TimeoutError("no verified transport on the dedicated port")


_REQUIRED = ("start", "preflight", "independent", "recovery", "rollback-start", "rollback-dispatched",
             "trial-observed", "rollback-verified", "bootstrap-start", "bootstrap-dispatched", "a-confirmed",
             "a-reboot", "a-restarted", "download-armed", "download-request",
             "download-returned", "download-verified", "mirror-request", "b-confirmed", "b-reboot",
             "b-restarted", "accepted")


def _dispatch(ctx, phase, source, result):
    targets = [29, 28, 27] if phase == "rollback" else [29, 27]
    require(result["writes"] == targets and result["boot_id"] == source["boot_id"] and
            result["active"] == "b" and result["phase"] == phase and result["pin"] == ctx.pin and
            result["control"] == trial.TRY_A and result.get("previous") == source.get("previous") and
            result["started"] > 0, "wrong A installation receipt")


def _entry_read(ctx, records):
    from . import abentry, abservice, abtransport

    initial, control = records["preflight"], records["independent"]
    folder = ctx.run / "independent"
    before = initial["control"]
    require(records["start"] == dict(port=ctx.port) and
            control == abtransport._receipt(folder, ctx.port) and
            initial["active"] == abservice._sample(control, previous=before),
            "unverified maintenance read")
    if initial["active"] == "b":
        require(all(initial[k] == control[k] for k in ("control", "misc_sha256")),
                "legacy B changed on entry")
        return
    require(initial["writes"] == [] and re.fullmatch("0f0[012]01000e000100", before)
            and records["legacy-reboot"] == dict(boot_id=initial["boot_id"], control=before),
            "unbound legacy reboot")
    raw = upgrade.read(folder / "misc.bin", 1 << 20)
    # Preloader can count the ordinary reset before the DA reads misc.
    counted = f"0f0{int(before[3])+1}01000e000100"
    require((control["control"] == before or
             (control["handshake"] == "preloader-v3" and control["control"] == counted))
            and abentry.sha(abentry._changed(raw, before)) == initial["misc_sha256"],
            "unexpected control change during maintenance")
    return raw


def _legacy_return(initial, observed, returned, raw):
    from . import abentry
    # A high count must have been cleared by the installed health service.
    n = int(abentry._control(observed)[3])
    allowed = {count if count < 3 else 0 for count in (n, n+1)}
    control = abentry._control(raw)
    require(returned["boot_id"] != initial["boot_id"] and
            control in {f"0f0{i}01000e000100" for i in allowed} and
            abentry._changed(observed, control) == raw,
            "unexpected A return after DA")


def _exchange_chain(ctx, records):
    from . import abentry

    initial = records["preflight"]
    observed = _entry_read(ctx, records)
    recovery = records["recovery"]
    require(recovery["blocked"] == recovery["service"] == [] and
            recovery["boot_a_restore"] is True, "unverified maintenance entry")
    if initial["active"] == "a":
        raw = upgrade.read(ctx.run / "entry-exchange/before", 1 << 20)
        _legacy_return(initial, observed, records["exchange"], raw)
        require(records["exchange-start"] == dict(boot_id=records["exchange"]["boot_id"],
                                                    control=abentry._control(raw))
                and records["exchange"] == records["entry-exchange-complete"]
                and records["exchange"]["active"] == "a" and
                records["exchange"]["control"] == "0e0001000f000100", "missing legacy exchange")
    else:
        require(not any(k in records for k in ("exchange-start", "exchange", "entry-exchange-complete")),
                "unexpected legacy exchange")


def _check_chain(ctx, records, *, bootstrap=True):
    from . import abentry

    source = records["rollback-start"]
    returned = records["rollback-verified"]
    if "replacement" in records:
        origin = records["replacement"]
        require(origin["boot_id"] == source["boot_id"] and origin["pin"] != ctx.pin and
                re.fullmatch(abentry.SHA, origin["pin"]) and
                source["misc_sha256"] == origin["misc_sha256"], "wrong replacement source")
        controls = (abentry.FAILED,)
    else:
        _exchange_chain(ctx, records)
        controls = ("0e0001000f000100", "0e0001000f010100")
    require(source["active"] == returned["active"] == "b" and
            source["control"] in controls and
            returned["control"] == "0e0600000f010100", "wrong recovery source")
    phases = [("rollback", source)]
    if bootstrap:
        require(records["bootstrap-start"] == dict(boot_id=returned["boot_id"]),
                "wrong recovery source")
        phases.append(("bootstrap", returned))
    for phase, previous in phases:
        result = records[phase + "-dispatched"]
        _dispatch(ctx, phase, previous, result)
        require(records["entry-" + phase + "-writing"] ==
                dict(phase=phase, boot_id=previous["boot_id"], targets=result["writes"]) and
                records["entry-" + phase + "-complete"] == result and
                _read(ctx.run / ("entry-" + phase) / "receipt.json") == result,
                "inconsistent installation evidence")
    if "previous" in returned:
        require(returned["previous"]["27"] == records["rollback-dispatched"]["boot_sha256"],
                "wrong rollback image")
    sample = records["trial-observed"]
    trial_id = _trial_evidence(ctx, sample["sample"], source["boot_id"], sample["elapsed"])
    ids = (source["boot_id"], trial_id, returned["boot_id"])
    require(sample["boot_id"] == trial_id and len(set(ids)) == 3 and
            all(re.fullmatch(abentry.ID, i) for i in ids), "invalid rollback boot identities")
    return ids


# Keep modem identifiers and message bodies off the host. Match the two
# ramoops records used by bench.capture; a panic can survive clean reboots.
_LOGS = r"""set -eu
id=$(cat /proc/sys/kernel/random/boot_id)
printf '%s\n' "$id"
summary() {
    text=$("$@")
    test -n "$text"
    sum=$(printf '%s\n' "$text" | sha256sum)
    if printf '%s\n' "$text" | grep -Ei 'Kernel panic|(^|[^[:alnum:]_])Oops:|BUG: unable|NETDEV WATCHDOG:|UBIFS error|UBI error|uncorrectable ECC|I/O error' >/dev/null; then
        error=1
    else
        test "$?" = 1
        error=0
    fi
    printf '%s %s\n' "${sum%% *}" "$error"
}
summary dmesg
summary logread
for item in dmesg console; do
    file=/sys/fs/pstore/$item-ramoops-0
    if [ -e "$file" ]; then
        test -f "$file" && test ! -L "$file" || exit 1
        summary cat "$file"
    else
        echo absent
    fi
done
test "$(cat /proc/sys/kernel/random/boot_id)" = "$id"
"""


def _check_logs(lines, boot, baseline):
    require(len(lines) == 5 and lines[0] == boot, "wrong diagnostics boot")
    for i, row in enumerate(lines[1:], 1):
        if i > 2 and row == "absent":
            continue
        require(re.fullmatch(r"[a-f0-9]{64} [01]", row), "invalid boot diagnostics")
        require(row.endswith(" 0") or (i > 2 and row == baseline[i]),
                "new kernel, storage or watchdog fault")


def _logs(ctx, boot, legacy=False):
    if legacy:
        from . import abentry
        output = abentry._reader(ctx)(_LOGS).decode("ascii")
    else:
        from . import abaccept
        dev, adb = abaccept._connect(ctx)
        output = abaccept._run([*adb, "shell", _LOGS])
        require(abaccept._connect(ctx) == (dev, adb), "diagnostic transport changed")
    lines = output.splitlines()
    ctx.event("logs-" + boot, sample=lines)
    first = _read(ctx.journal / "rollback-start.json")["evidence"]["boot_id"]
    baseline = _read(ctx.journal / ("logs-" + first + ".json"))["evidence"]["sample"]
    _check_logs(lines, boot, baseline)


def _records(ctx):
    records = {}
    for path in sorted(mtdpolicy.private_dir(ctx.journal).iterdir()):
        row = _read(path)
        require(set(row) == {"stage", "time", "release", "evidence"} and
                row["release"] == ctx.pin and row["stage"] + ".json" == path.name and
                type(row["time"]) is int and type(row["evidence"]) is dict,
                "wrong field receipt")
        records[row["stage"]] = row["evidence"]
    return records


def _status(ctx, pending=None):
    if not os.path.lexists(ctx.journal):
        require(pending is None, "missing field journal")
        return dict(state="no-field-operation", release=ctx.pin)
    records = _records(ctx)
    if pending is not None:
        require("accepted" not in records, "duplicate acceptance")
        records["accepted"] = pending
    if "accepted" not in records:
        result = dict(state="incomplete-do-not-replay", release=ctx.pin, stages=sorted(records))
        if "rollback-verified" in records:
            dispatched = "bootstrap-dispatched" in records
            ids = _check_chain(ctx, records, bootstrap=dispatched)
            baseline = records["logs-" + ids[0]]["sample"]
            for boot in ids:
                _check_logs(records["logs-" + boot]["sample"], boot, baseline)
            result["rollback"] = dict(verified=True, source_boot_id=ids[0], trial_boot_id=ids[1],
                                      returned_boot_id=ids[2], control=records["rollback-verified"]["control"],
                                      writes=records["rollback-dispatched"]["writes"])
            if dispatched:
                result["bootstrap"] = dict(state="dispatched-unverified",
                                           writes=records["bootstrap-dispatched"]["writes"])
        if "a-accepted" in records:
            require("replacement" in records and "bootstrap-dispatched" in records
                    and "mirror-request" not in records, "unexpected A-only receipt")
            a = _new(ctx, records["a-confirmed"], "a", "await-return", 0)
            normal = _new(ctx, records["a-restarted"], "a", "await-return", 1, a)
            final = _new(ctx, records["download-returned"], "a", "await-return", 2, normal)
            require(final == records["a-accepted"] and
                    len(set(ids).union(r["boot_id"] for r in (a, normal, final))) == 6,
                    "invalid A-only boot sequence")
            for row in (a, normal, final):
                boot = row["boot_id"]
                _check_logs(records["logs-" + boot]["sample"], boot, baseline)
            before, after = ctx.run / "before.json", ctx.run / "after.json"
            _sample(ctx, normal, before)
            _sample(ctx, final, after)
            receipt = downloadreturn.verify_ab(ctx.run / "download", before, after)
            require(_return(ctx, normal, final, receipt) == records["download-verified"],
                    "unverified A download")
            result.update(state="a-accepted", bootstrap=dict(state="confirmed"),
                          boot_id=final["boot_id"], active="a")
        return result
    require(all(stage in records for stage in _REQUIRED), "missing acceptance records")
    ids = _check_chain(ctx, records)
    a = _new(ctx, records["a-confirmed"], "a", "await-return", 0)
    normal = _new(ctx, records["a-restarted"], "a", "await-return", 1, a)
    returned = _new(ctx, records["download-returned"], "a", "await-return", 2, normal)
    b = _new(ctx, records["b-confirmed"], "b", "complete", 0, returned)
    final = _new(ctx, records["b-restarted"], "b", "complete", 0, b)
    boots = (a, normal, returned, b, final)
    require(final == records["accepted"] and len(set(ids).union(row["boot_id"] for row in boots)) == 8,
            "mismatched acceptance")
    baseline = records["logs-" + ids[0]]["sample"]
    for boot in (*ids, *(row["boot_id"] for row in boots)):
        _check_logs(records["logs-" + boot]["sample"], boot, baseline)
    for row in (a, b):
        slot = row["active"]
        require(records["adbd-restart-" + slot] == dict(active=slot, boot_id=row["boot_id"]) and
                records[slot + "-reboot"] == dict(boot_id=row["boot_id"]), "wrong restart evidence")
    for row, action in ((a, "reboot"), (normal, "download"), (returned, "finish-bootstrap"),
                        (b, "reboot")):
        require(records[f"request-{action}-{row['active']}"] ==
                dict(action=action, boot_id=row["boot_id"]), "wrong request boot")
    require(records["download-armed"] == records["download-request"] == dict(boot_id=normal["boot_id"])
            and records["mirror-request"] == dict(boot_id=returned["boot_id"], batch=returned["batch"]),
            "wrong download or mirror request")
    first, last = ctx.run / "before.json", ctx.run / "after.json"
    _sample(ctx, normal, first)
    require(_sample(ctx, returned, last) == returned["uptime"], "wrong return uptime")
    receipt = _return(ctx, normal, returned, downloadreturn.verify_ab(ctx.run / "download", first, last))
    require(receipt == records["download-verified"], "inconsistent download receipt")
    return dict(state="complete", release=ctx.pin, active="b", matched_pairs=final["matched_pairs"],
                evidence=final.get("evidence", "readback"), boot_id=final["boot_id"],
                batch=final["batch"], handshake=receipt["handshake"])

def _new(ctx, data, active, phase, count, previous=None):
    """Only a fresh boot of the pinned pair counts towards acceptance."""
    index = 8 * (active == "b")
    word = f"0f0{count}0100"
    control = ("0e000100" + word) if index else (word + "0e000100")
    require(data["active"] == active and data["batch"] == ctx.release[0]["batch"]
            and type(data["serial"]) is int and data["serial"] == 8
            and data["phase"] == phase and data["control"] == control
            and downloadreturn.valid_pair_evidence(data) and re.fullmatch(downloadreturn.HEX, data["key"])
            and type(data["uptime"]) is int and data["uptime"] > 0
            and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", data["boot_id"])
            and re.fullmatch("[a-f0-9]{64}", data["config_sha256"])
            and re.fullmatch("[a-f0-9]{64}", data["identity_sha256"])
            and data["public_https"] is True, "wrong release, control, identity or network")
    if active == "b":
        require(phase == "complete", "incomplete mirror")
    else:
        require(phase == "await-return", "wrong bootstrap phase")
    if previous is not None:
        require(previous["boot_id"] != data["boot_id"] and previous["key"] == data["key"] and
                previous["config_sha256"] == data["config_sha256"] and
                previous["identity_sha256"] == data["identity_sha256"],
                "configuration changed or boot reused")
    return data


def _return(ctx, before, after, report):
    require(report["port"] == ctx.port and report["active"] == "a" and
            report["batch"] == ctx.release[0]["batch"] and report["serial"] == 8 and
            report["phase"] == "await-return" and report["before_boot_id"] == before["boot_id"]
            and report["boot_id"] == after["boot_id"] and report["control"] == after["control"]
            and report["before_control"] == before["control"] and
            report["handshake"] in ("brom", "preloader-v3") and report["da_reboot_ack"] is True
            and report["registered_5g"] is True and report["intervention"] is False
            and len(report.get("usb_events", ())) == 3 and after["public_https"] is True,
            "download or return unverified")
    return dict(handshake=report["handshake"], automatic_return=True,
                before_boot_id=before["boot_id"], boot_id=after["boot_id"],
                da_reboot_ack=True, registered_5g=True, public_https=True)


def _wait_after(ctx, usb, timeout):
    # Require the transport to go away first. A previously running A may still
    # be visible for several seconds after a reboot request.
    start = time.monotonic()
    device = Path("/sys/bus/usb/devices") / ctx.port
    while device.exists():
        require(time.monotonic() - start < timeout, "no disconnect after reboot")
        time.sleep(0.1)
    _wait(ctx, usb, timeout - (time.monotonic() - start))


def _capture(ctx, expected, dest):
    from . import abaccept
    # The sample includes the actual boot ID and uptime. Waiting cannot bless
    # an unrelated reboot, which would fail the comparison with 'expected'.
    if expected["uptime"] <= 300:
        time.sleep(301 - expected["uptime"])
    with abaccept.login_env(ctx):
        downloadreturn.capture_ab(ctx.run / "hosts", abaccept.identify(ctx), dest)
    expected["uptime"] = _sample(ctx, expected, dest)


def _sample(ctx, expected, dest):
    snapshot = downloadreturn._load(dest)
    data, _, _, row = downloadreturn.observation(snapshot, ab=True)
    require(snapshot["port"] == ctx.port and snapshot["key"] == expected["key"] and
            all(data[k] == expected[k] for k in
                ("active", "serial", "batch", "phase", "control", "matched_pairs")) and
            row[3] == ctx.release[0]["slots"][expected["active"]]["kernel"] and
            row[1] == expected["boot_id"] and int(row[2]) > 300 and
            int(row[2]) >= expected["uptime"] and row[4] == expected["config_sha256"],
            "unexpected sample identity, uptime or configuration")
    return int(row[2])


def _ready(ctx, slot, phase, count, previous=None, *, stress=False):
    from . import abaccept
    ready = abaccept.wait_ready(ctx, slot, phase, 240)
    current = abaccept.accept(ctx, slot, previous=previous, stress=stress)
    require(all(current[k] == ready[k] for k in ("boot_id", "active", "batch", "serial"))
            and current["uptime"] >= ready["uptime"],
            "boot changed during acceptance")
    _new(ctx, current, slot, phase, count, previous)
    _logs(ctx, current["boot_id"])
    return current


def _download(ctx, before):
    from . import abaccept, abtransport

    session = ctx.run / "download"
    first, last = ctx.run / "before.json", ctx.run / "after.json"
    _capture(ctx, before, first)
    ctx.event("download-armed", boot_id=before["boot_id"])
    # The recorded launcher and sample timestamps have one-second resolution.
    time.sleep(1)

    def request():
        ctx.event("download-request", boot_id=before["boot_id"])
        abaccept.request(ctx, before, "download")

    trace = abtransport.read_control(ctx, session, trigger=request)
    require(trace["port"] == ctx.port and trace["operation"] == "read-pmt-misc" and
            trace["da_reboot_ack"] is True, "DA did not complete the read-only request")
    after = _ready(ctx, "a", "await-return", 2, before)
    _capture(ctx, after, last)
    result = _return(ctx, before, after, downloadreturn.verify_ab(session, first, last))
    require(result["handshake"] == trace["handshake"], "inconsistent handshakes")
    ctx.event("download-returned", **after)
    ctx.event("download-verified", **result)
    return after


def _reboot(ctx, previous):
    from . import abaccept
    slot = previous["active"]
    ctx.event(slot + "-reboot", boot_id=previous["boot_id"])
    abaccept.request(ctx, previous, "reboot")
    _wait_after(ctx, "1d6b:0104", 240)
    return _ready(ctx, slot, previous["phase"], 1 if slot == "a" else 0, previous)


def _accept(ctx, rollback, *, a_only=False):
    from . import abaccept
    first = _ready(ctx, "a", "await-return", 0, stress=True)
    require(first["boot_id"] != rollback["boot_id"], "stale first boot")
    ctx.event("a-confirmed", **first)
    normal = _reboot(ctx, first)
    ctx.event("a-restarted", **normal)
    returned = _download(ctx, normal)
    require(returned["boot_id"] != first["boot_id"], "reused first boot after download")
    if a_only:
        ctx.event("a-accepted", **returned)
        return _status(ctx)
    ctx.event("mirror-request", boot_id=returned["boot_id"], batch=returned["batch"])
    abaccept.request(ctx, returned, "finish-bootstrap")
    _wait_after(ctx, "1d6b:0104", 240)
    second = _ready(ctx, "b", "complete", 0, returned, stress=True)
    ctx.event("b-confirmed", **second)
    final = _reboot(ctx, second)
    ctx.event("b-restarted", **final)
    return final


def _authorized_helper():
    # A desktop prompt alone does not supply an authorized legacy login.
    name = os.environ.get("SSH_ASKPASS")
    if not name:
        return False
    path = Path(name)
    if not path.is_absolute() or not path.is_file() or not os.access(path, os.X_OK):
        return False
    info = path.stat()
    return info.st_uid == os.getuid() and not info.st_mode & 0o022


def _preflight(ctx):
    from . import abentry, abtransport

    trial.check_host()
    abtransport.verify_tools(ctx)
    usb = _usb(ctx)
    if usb == "2c7c:7003":
        return abentry.inspect_b(ctx)
    require(usb == "1d6b:0104", "expected a running legacy system")
    iface = _iface(ctx)
    downloadreturn.trust(ctx.old_hosts)
    # Do not try the new login against a legacy installation.
    if _authorized_helper():
        try:
            return abentry.authorized_a(ctx, iface)
        except ValueError as exc:
            if str(exc) != "old A SSH authorization failed":
                raise
    return dict(state="physical-entry-required")


def _plan(ctx):
    from . import abservice, abtransport

    abtransport.verify_tools(ctx)
    result = abservice.inspect(ctx)
    folder = ctx.run / "service-plan"
    folder.mkdir(mode=0o700)
    _save(folder / "plan.json", dict(release=ctx.pin, plan=result))
    abtransport.prepare(ctx, folder / "read-only")
    return result


_TRIAL = r"""set -eu
[ "$(id -u)" = 0 ]
test "$(cat /tmp/rg500l-resident-state)" = pending
test "$(cat /sys/class/ubi/ubi0/mtd_num)" = 29
printf 'ab-rollback\000' | cmp -s - /proc/device-tree/chosen/rg500l,action
cat /rom/etc/rg500l/release
cat /proc/sys/kernel/random/boot_id
tr -d '\000' </proc/device-tree/chosen/rg500l,kernel-sha256
echo
tr -d '\000' </proc/device-tree/chosen/rg500l,root-sha256
echo
for off in 2048 264192 526336 788480; do
    hexdump -v -s "$off" -n 32 -e '32/1 "%02x" "\n"' /dev/mtd3ro
done
cut -d. -f1 /proc/uptime
"""


def _trial_evidence(ctx, text, old_id, elapsed=240):
    data = text.splitlines()
    descriptor = _read(ctx.run / "bootstrap/manifest.json")
    require(len(data) == 11 and data[:3] == ["8", ctx.release[0]["batch"], "a"] and
            re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", data[3]) and
            data[3] != old_id and descriptor["release"] == ctx.pin and
            data[4] == descriptor["rollback_kernel"] and
            data[5] == ctx.release[0]["slots"]["a"]["root_sha256"] and
            len(set(data[6:10])) == 1 and
            re.fullmatch(r"00414230ffffffff0f0[56]00000e000100[0-9a-f]{32}", data[6]) and
            data[10].isdecimal() and 0 < int(data[10]) <= elapsed <= 240,
            "unverified rollback trial")
    return data[3]


def _observe_trial(ctx, trial_boot):
    from . import abaccept
    deadline = trial_boot["started"] + 240
    while time.monotonic() < deadline:
        try:
            _, adb = abaccept._connect(ctx)
        except (OSError, RuntimeError, subprocess.SubprocessError):
            time.sleep(1)
            continue
        remaining = deadline - time.monotonic()
        require(remaining > 0, "trial connection too late")
        sample = abaccept._run([*adb, "shell", _TRIAL], timeout=min(20, remaining))
        elapsed = time.monotonic() - trial_boot["started"]
        require(abaccept._connect(ctx)[1] == adb and time.monotonic() <= deadline,
                "trial transport changed or observation too late")
        boot_id = _trial_evidence(ctx, sample, trial_boot["boot_id"], elapsed)
        ctx.event("trial-observed", boot_id=boot_id, sample=sample, elapsed=elapsed)
        return boot_id
    raise TimeoutError("no verified rollback trial")


def _settle_old_b(ctx):
    from . import abentry
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        try:
            read = abentry._reader(ctx)
            up = int(read("cut -d. -f1 /proc/uptime"))
            break
        except (ValueError, OSError, subprocess.SubprocessError):
            time.sleep(1)
    else:
        raise TimeoutError("no authorized B maintenance channel")
    require(up >= 0, "invalid old B uptime")
    if up <= 300:
        time.sleep(301 - up)


def _install(ctx, source, *, prepared=None, isolated_boot=None):
    from . import abentry
    require(source["active"] == "b", "missing verified B")
    if prepared is None:
        ctx.event("rollback-start", **source)
        _logs(ctx, source["boot_id"], legacy=True)
    else:
        require(source == prepared, "legacy B or inactive A changed before installation")
    trial_boot = abentry.stage_a(ctx, isolated_boot=isolated_boot)
    _dispatch(ctx, "rollback", source, trial_boot)
    ctx.event("rollback-dispatched", **trial_boot)
    trial_id = _observe_trial(ctx, trial_boot)
    _logs(ctx, trial_id)
    trial_boot = dict(trial_boot, trial_boot_id=trial_id)
    _wait(ctx, "2c7c:7003", trial_boot["started"] + 480 - time.monotonic())
    require(time.monotonic() - trial_boot["started"] >= 300, "premature return, timeout unproved")
    _settle_old_b(ctx)
    returned = abentry.inspect_b(ctx, returned=trial_boot)
    require(returned["active"] == "b" and returned["control"] == "0e0600000f010100" and
            len({returned["boot_id"], source["boot_id"], trial_id}) == 3, "no independent recovery boot")
    _logs(ctx, returned["boot_id"], legacy=True)
    ctx.event("rollback-verified", **returned)
    ctx.event("bootstrap-start", boot_id=returned["boot_id"])
    installed = abentry.stage_a(ctx, returned=trial_boot)
    _dispatch(ctx, "bootstrap", returned, installed)
    ctx.event("bootstrap-dispatched", **installed)
    if isolated_boot is not None:
        return _accept(ctx, returned, a_only=True)
    final = _accept(ctx, returned)
    _status(ctx, pending=final)
    ctx.event("accepted", **final)
    return final


def _replacement_origin(ctx, old, source):
    from . import abentry, install

    report = _status(old)
    records = _records(old)
    require(ctx.pin != old.pin and ctx.release[0]["batch"] != old.release[0]["batch"] and
            report["state"] == "incomplete-do-not-replay" and
            report.get("bootstrap", {}).get("state") == "dispatched-unverified" and
            not {"replacement", "a-confirmed", "a-reboot", "mirror-request", "accepted"} & records.keys(),
            "not a failed first A installation")
    dispatched = records["bootstrap-dispatched"]
    prior = records["rollback-verified"]
    require(dispatched["boot_sha256"] == install.padded_digest(old.release[1][0].boot, 32 << 20)
            and source["active"] == "b" and source["control"] == abentry.FAILED
            and source["misc_sha256"] == prior["misc_sha256"] and not source["writes"]
            and source["boot_id"] not in {row.get("boot_id") for row in records.values()},
            "wrong return from unconfirmed A")
    return dict(pin=old.pin, boot_id=source["boot_id"], misc_sha256=source["misc_sha256"])


def _replace_a(ctx, old_run, boot):
    from . import abentry, abservice, abtransport

    require(not os.path.lexists(ctx.journal) and re.fullmatch(abentry.ID, boot),
            "fresh run and returned B boot ID required")
    old = bind(old_run, records_only=True)
    trial.check_host()
    abtransport.verify_tools(ctx)
    recovery = abservice.inspect(ctx)
    require(recovery["boot_a_restore"] and not recovery["blocked"] and not recovery["service"]
            and _usb(ctx) == "2c7c:7003", "recovery or original B unavailable")
    source = abentry.inspect_b(ctx, isolated_boot=boot)
    origin = _replacement_origin(ctx, old, source)
    ctx.journal.mkdir(mode=0o700)
    ctx.event("replacement", **origin)
    return _install(ctx, source, isolated_boot=boot)


def _migrate(ctx):
    from . import abentry, abtransport

    require(not os.path.lexists(ctx.journal), "existing operation, use status only")
    initial = _preflight(ctx)
    ctx.journal.mkdir(mode=0o700)
    ctx.event("start", port=ctx.port)
    ctx.event("preflight", **initial)
    reboot = None
    if initial.get("active") == "a":
        def reboot():
            abentry.reboot_a(ctx, _iface(ctx), initial)
    control = abtransport.read_control(ctx, ctx.run / "independent", reboot=reboot)
    require(control["port"] == ctx.port and control["operation"] == "read-pmt-misc" and
            control["da_reboot_ack"] is True, "independent maintenance not proven")
    ctx.event("independent", **control)
    return _after_read(ctx)


def _after_read(ctx, boot_id=None):
    from . import abentry, abservice, abtransport

    records = _records(ctx)
    initial, control = records["preflight"], records["independent"]
    if initial.get("state") == "physical-entry-required":
        raise ValueError("separate same-unit DA read and boot_a restore authorization required")
    if boot_id is not None:
        read_stages = {"start", "preflight", "legacy-reboot", "independent"}
        require(initial["active"] == "a" and re.fullmatch(abentry.ID, boot_id)
                and boot_id != initial["boot_id"] and not any(os.path.lexists(ctx.run / name)
                    for name in ("entry-rollback", "entry-bootstrap", "download")),
                "not a pre-installation stop")
        trial.check_host()
        abtransport.verify_tools(ctx)
        if "exchange" in records:
            stages = read_stages | {"recovery", "exchange-start", "entry-exchange-complete", "exchange"}
            prepared = records.get("rollback-start")
            if prepared is not None:
                stages.update(("rollback-start", "logs-" + boot_id))
                baseline = records["logs-" + boot_id]["sample"]
                _check_logs(baseline, boot_id, baseline)
            require(set(records) == stages and _usb(ctx) == "2c7c:7003",
                    "not the first legacy B boot")
            _exchange_chain(ctx, records)
            source = abentry.inspect_b(ctx)
            exchange = records["exchange"]
            raw = upgrade.read(ctx.run / "entry-exchange/before", 1 << 20)
            require(boot_id == source["boot_id"] != exchange["boot_id"] and
                    source["misc_sha256"] == abentry.sha(abentry._changed(raw, source["control"])),
                    "legacy B does not match completed exchange")
            return _install(ctx, source, prepared=prepared)
        require(set(records) == read_stages and not os.path.lexists(ctx.run / "entry-exchange"),
                "not a completed read-only stop")
    observed = _entry_read(ctx, records)
    recovery = abservice.inspect(ctx, control, previous=initial["control"])
    ctx.event("recovery", **recovery)
    require(not recovery["blocked"] and not recovery["service"] and recovery["boot_a_restore"],
            "missing independent restore evidence or offline service required")
    if initial["active"] == "a":
        _wait(ctx, "1d6b:0104", 240)
        if boot_id is None:
            time.sleep(311)

        def exchange_ready(current, raw):
            _legacy_return(initial, observed, current, raw)
            require(boot_id is None or current["boot_id"] == boot_id, "different legacy boot")
            ctx.event("exchange-start", boot_id=current["boot_id"], control=current["control"])

        swapped = abentry.authorized_a(ctx, _iface(ctx), exchange=True, before_exchange=exchange_ready)
        ctx.event("exchange", **swapped)
    _wait(ctx, "2c7c:7003", 240)
    _settle_old_b(ctx)
    return _install(ctx, abentry.inspect_b(ctx))


def execute(action, run, *, after_read=None, previous_run=None, boot_id=None):
    require(after_read is None or action == "migrate", "only migrate can continue a DA read")
    require((previous_run is not None) == (boot_id is not None) == (action == "replace-a"),
            "replace-a requires --previous-run and --boot-id")
    if action in ("migrate", "replace-a"):
        from . import identity
        require("RG500L_TRIAL_SECRET" in os.environ, "private login required")
        secret = identity.trial_secret()
        require(not secret.startswith("{{") and secret != identity.DEFAULT_LOGIN,
                "invalid field login")
    else:
        os.environ.pop("RG500L_TRIAL_SECRET", None)
    if action == "status":
        return _status(bind(run, records_only=True))
    ctx = bind(run)
    with resident.exclusive():
        if action == "preflight":
            return _preflight(ctx)
        if action == "service-plan":
            return _plan(ctx)
        if action == "replace-a":
            return _replace_a(ctx, previous_run, boot_id)
        require(action == "migrate", "unknown field operation")
        return _migrate(ctx) if after_read is None else _after_read(ctx, after_read)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=("preflight", "service-plan", "migrate", "replace-a", "status"))
    parser.add_argument("--previous-run", type=Path, help="previous failed first A installation")
    parser.add_argument("--boot-id", help="current original B boot ID after failed first A")
    parser.add_argument("run", type=Path)
    parser.add_argument("--after-read", metavar="RETURNED_BOOT_ID",
                        help="continue from an observed legacy A or B boot before firmware installation")
    args = parser.parse_args()
    try:
        result = execute(args.action, args.run, after_read=args.after_read,
                         previous_run=args.previous_run, boot_id=args.boot_id)
    except (ValueError, RuntimeError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        # Subprocess and SSH errors can carry a full command or a private path.
        cause = str(error) if type(error) is ValueError else type(error).__name__
        raise SystemExit("STOP " + cause) from None
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
