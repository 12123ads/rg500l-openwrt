"""Offline AB256 comparison. No device access or write operations.

The caller supplies a cross-rebuilt release and independently trusted audit key.
An audit signature attests the *prior* accepted state and recovery drill, never
a dump of the device under assessment. Root observations come from the verified
volume-table scanner as (logical root digest, configuration digest).
"""
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature

from kernel import trial
from kernel.mtk import require
from . import abbackup, abrelease, abupdate, install, mtdpolicy, upgrade

_LAST = ("tee", "loader_ext", "lk")
_SERVICE = tuple(name for name in abrelease.ORDER
                 if name not in abrelease.SYSTEM and name not in _LAST) + _LAST


@dataclass(frozen=True)
class Plan:
    writes: tuple = ()
    matched_pairs: int = 0
    blocked: tuple = ()
    service: tuple = ()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _digest(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value)


def _canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def snapshot(directory):
    """Return only pins authenticated by the original 21-partition capture."""
    abbackup.verify_backup(directory)
    raw = upgrade.read(directory / "SHA256SUMS", 2048)
    require(_sha(raw) == abbackup._MANIFEST, "backup manifest changed")
    return {int(name[3:]): digest for digest, name in
            (line.split() for line in raw.decode("ascii").splitlines())}


def _expected(manifest, folder, pins, config, pairs):
    require(manifest["format"] == abrelease.FORMAT and
            manifest["board"] == upgrade.BOARD and manifest["target"] == upgrade.TARGET and
            manifest["layout"] == mtdpolicy.AB256_SHA256 and
            type(manifest["serial"]) is int and 8 <= manifest["serial"] <= 2147483647 and
            re.fullmatch("[0-9a-f]{32}", manifest["batch"]) and
            set(manifest["slots"]) == {"a", "b"} and _digest(config), "invalid release")
    geo = mtdpolicy.geometry()
    expected = {}
    for slot in "ab":
        abrelease._members(folder / slot, abrelease.SYSTEM.values())
        entry = manifest["slots"][slot]
        root = entry["root_sha256"]
        require(_digest(root), "invalid logical root " + slot)
        for (name, pair), region in zip(pairs.items(), entry["regions"], strict=True):
            n, b = pair[slot == "b"], pair[1]
            label, offset, size = geo[n]
            length, digest = region["length"], region["sha256"]
            system = name in abrelease.SYSTEM
            require(label == name + "_" + slot and size == geo[b][2] and
                    type(length) is int and 0 < length <= size and _digest(digest) and
                    all(type(region[k]) is int for k in ("mtd", "offset", "capacity")) and
                    region == dict(name=abrelease.SYSTEM.get(name, name), label=label, offset=offset,
                                   capacity=size, length=length, mtd=n, sha256=digest,
                                   kind="system" if system else "pinned"), "wrong region " + label)
            if system:
                data = abrelease._read(folder / slot / abrelease.SYSTEM[name], length)
                require(len(data) == length and _sha(data) == digest, "changed source " + label)
                expected[n] = (root, config) if name == "rootfs" else install.padded_digest(data, size)
            else:
                require(length == size and digest == pins[b] and pins.get(n, digest) == digest,
                        "foreign snapshot " + label)
                expected[n] = digest
    for name in abrelease.SYSTEM:
        a, b = pairs[name]
        require(expected[a] != expected[b], "identical slot payloads")
        legacy = trial.B_VOLUME if name == "rootfs" else pins[b]
        for n in (a, b):
            value = expected[n][0] if name == "rootfs" else expected[n]
            require(value != legacy, f"legacy B payload mtd{n}")
    require(all(expected[n][0] != abupdate.A_VOLUME for n in pairs["rootfs"]),
            "legacy A logical root")
    return expected


def audit_message(manifest, active, previous, config, purpose, recovery):
    """Canonical input for an independent recovery auditor, not a signing API.

    previous maps MTD numbers to authenticated prior digests (root tuples as
    above). recovery maps each authorized target to a DA/restore receipt digest.
    mirror-b requires a completed first-A acceptance including download return.
    """
    return _canonical(dict(format="rg500l-ab256-diff-v1", snapshot=abbackup._MANIFEST,
                           release=_sha(_canonical(manifest)), active=active, previous=previous,
                           config=config, purpose=purpose, recovery=recovery))


def plan(manifest, active, actual, *, folder, backup, previous, config, purpose,
         recovery, signature, public):
    """Return MTD numbers in programming order. service is offline-only."""
    try:
        require(active in ("a", "b") and purpose in ("upgrade", "repair", "bootstrap",
                                                    "mirror-b", "service-plan"),
                "invalid active slot or purpose")
        target = "b" if active == "a" else "a"
        require(type(signature) is bytes and type(previous) is dict and type(recovery) is dict
                and type(actual) is dict, "missing signed evidence")
        pairs = abrelease.slot_pairs()
        indices = {n for pair in pairs.values() for n in pair}
        targets = {pair[target == "b"] for pair in pairs.values()}
        require(all(type(n) is int for table in (actual, previous, recovery) for n in table)
                and set(previous) == indices and set(actual) >= indices
                and set(recovery) <= targets and all(_digest(d) for d in recovery.values()),
                "missing or misplaced prior state/recovery evidence")
        upgrade.check_signature(audit_message(manifest, active, previous, config, purpose, recovery),
                                signature, public)
        pins = snapshot(backup)
        expected = _expected(manifest, folder, pins, config, pairs)
        for n, value in previous.items():
            if n in pairs["rootfs"]:
                require(type(value) is tuple and len(value) == 2 and all(map(_digest, value)),
                        f"bad root/config evidence mtd{n}")
            else:
                require(_digest(value), f"bad evidence mtd{n}")
        legacy_b = []
        for name in abrelease.SYSTEM:
            a, b = pairs[name]
            root = name == "rootfs"
            left, right = (previous[n][0] if root else previous[n] for n in (a, b))
            old = trial.B_VOLUME if root else pins[b]
            require(left != right and left != old and (not root or right != abupdate.A_VOLUME),
                    f"mixed prior slots for {name}")
            legacy_b.append(right == old)
            for n, prior, other in ((a, left, b), (b, right, a)):
                opposite = expected[other][0] if root else expected[other]
                require(prior != opposite, f"opposite slot payload mtd{n}")
        if previous[pairs["rootfs"][0]][0] == abupdate.A_VOLUME:
            require(active == "b" and all(legacy_b) and purpose in ("bootstrap", "service-plan"),
                    "legacy A requires first migration from original B")
        if purpose in ("bootstrap", "mirror-b"):
            require(active == ("b" if purpose == "bootstrap" else "a") and all(legacy_b),
                    "first migration requires original B and correct direction")
        elif any(legacy_b):
            require(active == "b" and all(legacy_b) and purpose == "service-plan",
                    "preserve original B until accepted A and download return")
        if purpose in ("repair", "mirror-b"):
            require(all(previous[n] == expected[n] for n in indices - targets),
                    "source does not match release and configuration")
        errors = []
        changes = {}
        matched = 0
        for name, (a, b) in pairs.items():
            matched += actual[a] == expected[a] and actual[b] == expected[b]
            for slot, n in (("a", a), ("b", b)):
                label = name + "_" + slot
                if slot == active:
                    if actual[n] != previous[n] or (name not in abrelease.SYSTEM and actual[n] != expected[n]):
                        errors.append(label + ": active source mismatch")
                elif actual[n] != expected[n]:
                    changes[name] = n
                    if actual[n] != previous[n]:
                        errors.append(label + ": unknown prior content")
                    if n not in recovery:
                        errors.append(label + ": missing independent recovery")
                    if name not in abrelease.SYSTEM:
                        if purpose != "service-plan":
                            errors.append(label + ": service-required")
                        if n not in pins or name not in ("lk", "loader_ext", "medmcu"):
                            errors.append(label + ": no signed slot-specific source")
        if errors:
            return Plan(matched_pairs=matched, blocked=tuple(errors))
        if purpose == "service-plan":
            return Plan(matched_pairs=matched, service=tuple(changes[k] for k in _SERVICE if k in changes))
        return Plan(tuple(changes[k] for k in abrelease.SYSTEM if k in changes),
                    matched)
    except (ValueError, OSError, InvalidSignature, subprocess.SubprocessError,
            KeyError, TypeError, AttributeError, IndexError) as exc:
        return Plan(blocked=(str(exc) or "invalid evidence",))
