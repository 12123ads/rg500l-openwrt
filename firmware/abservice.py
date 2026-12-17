"""Offline AB256 recovery evidence. Never issue DA commands or consume old XML.

The fixed December sessions prove only the ordered combinations below. A
confirmed serial-6 boot was restored as part of a combination. Neither that
nor older aonly single-image writes qualify a new bridge image.

Optional RUN/evidence is for offline differences only. field.json (canonical
abdiff encoding) and field.sig attest release, snapshot, run, active, sample
(the six read_control fields), previous, actual, config and recovery. Tables
use decimal MTD keys, root values [verified logical SHA, configuration SHA].
The independent auditor must verify same-unit identity, both volume tables,
fallback health and offline target before signing. audit.sig covers the
abdiff.audit_message for service-plan. The trusted audit.pub is provisioned
outside RUN beside the release public key. Each changed pinned item needs a
separate successful single-target N.host and N.console transcript. The signed
recovery digest binds both raw logs, original snapshot and specific payload
via _receipt. No service file can grant bridge or misc access.
"""
import json
from pathlib import Path
import re
import subprocess

from kernel import trial
from kernel.mtk import require
from . import (abbackup, abdiff, abhealth, abrelease, abupdate, downloadtrace,
               install, mtdpolicy, ubi, upgrade)

_FAILURE = (ValueError, OSError, subprocess.SubprocessError, TypeError, KeyError,
            IndexError, RuntimeError)
# Package manifest, DA transcript inventory, post-boot evidence, handshake,
# ordered targets. A group receipt is never split into individual grants.
_GROUPS = {
    "ab-a-repair": (
        "ab-a-repair-kernel",
        "c432f1e9cecbd64e2c83a5d9d639ac273bfba7374e1103d19e27c2f81eb481cf",
        "36e252aa05799665d7ff8e5425cb5e9d106cf672c8fa020c36d9871f45ca3096",
        "verified-boot.json",
        "8f7ceaa1eceee52a866d39a7c608dcc265b9ac6c61042b6a99c53fc612abb7bf",
        "preloader-v3", (29, 27, 25)),
    "original-b-ab256": (
        "original-b-ab256-usb",
        "52a9e822ffbce8a908b9321223c81b5a49ab74629cb813c4b20e202e0ed8e479",
        "ce53d91d974482a47e98581cf5ed091eb4ff4ecdd2080cd88b794dc037bbb1db",
        "boot-baseline",
        "da504e44ce14f9b9da171ca51ad5dc6094e241fa0449cfb5b93d4a820cd54d96",
        "brom", (30, 31, 32, 33, 34, 35, 36, 37, 12, 13, 39, 42, 41, 40, 38, 44)),
}


def _pinned(path, digest, limit=8192):
    data = upgrade.read(path, limit)
    require(abdiff._sha(data) == digest, "changed recovery evidence")
    return data


def _trace(console, host, targets):
    text = host.decode().replace("\r\n", "\n")
    trace = downloadtrace.parse(console.decode().replace("\r\n", "\n"), text)
    geo = mtdpolicy.geometry()
    labels = re.findall(r'<pt name="([^"]+)">/package/[^/<]+</pt>', text)
    require(trace["operation"] == "write-record" and trace["port"] == "1-1.4" and
            trace["da_reboot_ack"] is True and len(re.findall(r"<pt\b", text)) == len(targets)
            and labels == [geo[n][0] for n in targets], "wrong restoration scope")
    return trace["handshake"]


def _history(tables, group):
    session, manifest, inventory, marker, proof, handshake, targets = _GROUPS[group]
    folder = tables / session
    # Only parse paths after the complete inventory matches its fixed digest.
    raw = _pinned(folder / "da-result.sha256", inventory)
    records = {}
    for line in raw.decode().splitlines():
        digest, name = line.split("  ")
        records[Path(name).name] = _pinned(folder / name, digest, 8 << 20)
    require(len(list((folder / "logs").glob("*/*/host.log"))) == 1 and
            _trace(records["console.log"], records["host.log"], targets) == handshake and
            upgrade.read(folder / "write-success", 256) ==
            (abdiff._sha(records["console.log"]) + "  console.log\n").encode(),
            "invalid historical DA receipt")
    _pinned(folder / marker, proof, 1 << 20)
    package = tables / group
    sums = _pinned(package / "SHA256SUMS", manifest)
    for line in sums.decode().splitlines():
        digest, name = line.split("  ")
        if name == "active.xml":
            require(records["submitted"].split()[0].decode() == digest, "different task")
        else:
            _pinned(package / name, digest, 64 << 20)
    return dict(handshake=handshake, targets=list(targets))


def _original(ctx):
    image = _pinned(ctx.accepted, abhealth.BOOT, 32 << 20)
    pins, root, kernel = ctx.refs
    require(kernel == abhealth.KERNEL and root == abupdate.A_VOLUME and
            install.padded_digest(image, 32 << 20) == pins[27], "wrong original A")


def _materials(ctx, tables):
    a = tables / "ab-a-repair"
    b = tables / "original-b-ab256"
    require(ctx.old_b == b, "wrong B recovery directory")
    signature = upgrade.read(tables / "a-cellular-6" / "root_ro.sig", 3680)
    require(install.padded_digest(signature, 1 << 20) == ctx.refs[0][28], "wrong A signature")
    root = ubi.root_volume(upgrade.read(a / "root.squashfs", 32 << 20))
    ubi.verify_original(root, signature, abupdate.A_VOLUME)
    boot = _pinned(a / upgrade.BOOT, abhealth.BOOT, 32 << 20)
    require(abhealth.verify_resident(boot, root) == abhealth.KERNEL, "wrong A kernel")
    abupdate.Bundle("b", upgrade.read(b / "root.squashfs", 32 << 20),
                    upgrade.read(b / "root_ro.sig", 3680),
                    upgrade.read(b / upgrade.BOOT, 32 << 20)).validate()
    pins = abdiff.snapshot(ctx.backup)
    for n, folder in ((25, a), (38, b)):
        size = mtdpolicy.geometry()[n][2]
        require(install.padded_digest(upgrade.read(folder / "lk-verified.img", size), size)
                == pins[n], "different LK")


def _sample(control, *, previous=None):
    require(type(control) is dict and control["port"] == "1-1.4" and
            control["operation"] == "read-pmt-misc" and control["da_reboot_ack"] is True and
            control["handshake"] in ("brom", "preloader-v3") and
            abdiff._digest(control["misc_sha256"]), "invalid independent read")
    # This is a read taken between two boots, never a live exchange grant.
    if (previous == "0f0201000e000100" and control["handshake"] == "preloader-v3"
            and control["control"] == "0f0301000e000100"):
        return "a"
    for active, pattern in (("a", "0f0[0-2]01000e000100"), ("b", "0e0001000f0[0-2]0100")):
        if re.fullmatch(pattern, control["control"]):
            return active
    raise ValueError("unconfirmed or inconsistent source")


def _receipt(directory, n, digest):
    require(type(n) is int and n in (25, 35, 38, 43, 44) and abdiff._digest(digest),
            "invalid service region")
    logs = {k: upgrade.read(directory / f"{n}.{k}", 8 << 20) for k in ("host", "console")}
    _trace(logs["console"], logs["host"], (n,))
    image = {25: "lk-verified.img", 35: "medmcu-verified.img", 38: "lk-verified.img",
             43: "loader_ext-verified.img", 44: "loader_ext-verified.img"}[n]
    require(f">/package/{image}</pt>".encode() in logs["host"], "wrong restoration image")
    return abdiff._sha(abdiff._canonical(dict(snapshot=abbackup._MANIFEST, mtd=n,
        sha256=digest, logs={k: abdiff._sha(v) for k, v in logs.items()})))


def _table(raw, indices):
    require(type(raw) is dict and set(raw) == {str(i) for i in indices}, "bad MTD set")
    table = {}
    for n in indices:
        value = raw[str(n)]
        if n in (29, 42):
            require(type(value) is list and len(value) == 2 and all(map(abdiff._digest, value)),
                    "invalid root observation")
            value = tuple(value)
        else:
            require(abdiff._digest(value), "invalid region measurement")
        table[n] = value
    return table


def _differences(ctx, control):
    directory = mtdpolicy.private_dir(ctx.run / "evidence")
    public = ctx.public.parent / "audit.pub"
    keys = [upgrade.decode(upgrade.read(p, 4096).splitlines()[1], "public")[10:]
            for p in (ctx.public, public)]
    require(keys[0] != keys[1] and not public.resolve().is_relative_to(ctx.run),
            "independent auditor required")
    raw = upgrade.read(directory / "field.json", 32768)
    upgrade.check_signature(raw, upgrade.read(directory / "field.sig", 4096), public)
    data = json.loads(raw)
    require(type(data) is dict and raw == abdiff._canonical(data) and
            set(data) == {"release", "snapshot", "run", "active", "sample", "actual",
                          "previous", "config", "recovery"} and
            data["release"] == ctx.pin and data["snapshot"] == abbackup._MANIFEST and
            data["run"] == ctx.run.name and _sample(data["sample"]) == data["active"] and
            set(data["sample"]) == {"port", "handshake", "operation", "da_reboot_ack",
                                    "control", "misc_sha256"},
            "unbound observation")
    if control is not None:
        require(all(control[k] == v for k, v in data["sample"].items()), "stale observation")
    pairs = abrelease.slot_pairs()
    indices = {n for pair in pairs.values() for n in pair}
    actual = _table(data["actual"], indices)
    previous = _table(data["previous"], indices)
    target = int(data["active"] == "a")
    allowed = {pair[target] for pair in pairs.values()}
    recovery = {n: data["recovery"][str(n)] for n in allowed if str(n) in data["recovery"]}
    require(type(data["recovery"]) is dict and len(recovery) == len(data["recovery"]),
            "invalid recovery targets")
    manifest = ctx.release[0]
    plan = abdiff.plan(manifest, data["active"], actual, folder=ctx.run / "release",
                       backup=ctx.backup, previous=previous, config=data["config"],
                       purpose="service-plan", recovery=recovery, public=public,
                       signature=upgrade.read(directory / "audit.sig", 4096))
    require(not plan.blocked and not plan.writes, "invalid difference evidence")
    regions = {r["mtd"]: r for r in manifest["slots"]["ab"[target]]["regions"]}
    tasks = []
    for n in plan.service:
        digest = regions[n]["sha256"]
        require(_receipt(directory, n, digest) == recovery[n], "wrong target recovery")
        tasks.append(dict(mtd=n, label=mtdpolicy.geometry()[n][0], sha256=digest,
                          recovery_sha256=recovery[n], operation="offline-single-region"))
    return tasks


def inspect(ctx, control=None, *, previous=None):
    """boot_a_restore means recovery within the pinned A group only.

    Authenticated SSH/old B still has to check actual slots before writing.
    A no-login bridge must separately require boot_a_single and prove identity.
    """
    blocked = []
    result = dict(blocked=blocked, qualified=[], service=[], tasks=[], combinations=[],
                  boot_a_restore=False, boot_a_single=False, independent_restore=False,
                  differences_verified=False,
                  bridge_blocked=["boot_a: single-region permission for this bridge and "
                                  "single-region restoration of serial 6 unverified"])
    try:
        _original(ctx)
    except _FAILURE:
        blocked.append("boot_a: accepted serial 6 signed restore image unverified")
    tables = ctx.old_b.parent
    for group in _GROUPS:
        try:
            result["combinations"].append(_history(tables, group))
        except _FAILURE:
            blocked.append(group + ": same-unit DA combination or boot evidence unverified")
    if not blocked:
        try:
            _materials(ctx, tables)
        except _FAILURE:
            blocked.append("signed A/B restoration payloads or original snapshot unverified")
    try:
        require(ctx.port == "1-1.4", "wrong physical port")
        if control is not None:
            _sample(control, previous=previous)
    except _FAILURE:
        blocked.append("independent PMT/misc receipt or confirmed control unverified")
    result["independent_restore"] = result["boot_a_restore"] = not blocked
    if blocked:
        return result
    try:
        (ctx.run / "evidence").lstat()
    except FileNotFoundError:
        return result
    except OSError:
        blocked.append("cannot inspect service evidence")
        return result
    try:
        tasks = _differences(ctx, control)
    except _FAILURE:
        blocked.append("signed prior state, difference or individual recovery unverified")
    else:
        result["differences_verified"] = True
        result["tasks"] = tasks
        result["qualified"] = [task["mtd"] for task in tasks]
        result["service"] = result["qualified"].copy()
    return result
