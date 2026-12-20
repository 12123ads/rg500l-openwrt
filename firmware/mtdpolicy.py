"""Offline validation and compiler inputs for the resident AB256 MTD policy."""
import hashlib
import json
import os
import re
import stat
import struct
import tempfile

from kernel import trial
from kernel.mtk import require
from . import TOP, backup, ubi, upgrade

AB256_SHA256 = "ae906066bc0a30388f5c4af065c2485829647cb7643a0f29053ce5e949253711"


def geometry():
    """Only the pinned source table supplies addresses to the compiler."""
    source = upgrade.read(TOP / "kernel/ab256.dtsi", 8192)
    require(hashlib.sha256(source).hexdigest() == AB256_SHA256, "unexpected AB256 table")
    rows = re.findall(r'partition@([0-9a-f]+) { label = "([a-z0-9_]+)"; '
                      r'reg = <(0x[0-9a-f]+) (0x[0-9a-f]+)>; read-only; };', source.decode("ascii"))
    parts = []
    end = 0
    for i, (node, name, address, length) in enumerate(rows):
        offset, size = int(address, 16), int(length, 16)
        require(int(node, 16) == offset == end and size and size % ubi.PEB == 0,
                f"invalid AB256 boundary at mtd{i}")
        parts.append((name, offset, size))
        end += size
    require(len(parts) == len({p[0] for p in parts}) == 50 and end == (1 << 30) - 4 * ubi.PEB,
            "unexpected AB256 partition count or reserved tail")
    return parts


def check_factory():
    """Cross-check both copies of the same PMT that trial.guard pins on B."""
    parts = geometry()
    # Preserve the original order and duplicate keys instead of loading a dict.
    vendor = json.loads(upgrade.read(TOP / "private/vendor/partitions.json", 8192),
                        object_pairs_hook=list)
    require(type(vendor) is list and len(vendor) == len(parts), "wrong vendor partition count")
    for i, (name, offset, size) in enumerate(parts):
        require(vendor[i] == (name, [offset, size]) and all(type(n) is int for n in vendor[i][1]),
                f"vendor map differs at mtd{i}")
    pmt = upgrade.read(backup.ORIGINAL / "mtd49", 2 * ubi.PEB)
    require(hashlib.sha256(pmt).hexdigest() == trial.PMT, "unexpected original PMT")
    # The pinned 5.15.150 pmt_parse reads name/size/offset at 0/64/80 and
    # clears mask_flags. All boundaries above are erase aligned, so there is
    # no factory override to add. Keep every read-only bit observed on B.
    entry = struct.Struct("<64sQ8xQ8x")
    for base in (0, ubi.PEB):
        for i, (name, offset, size) in enumerate(parts):
            record = entry.unpack_from(pmt, base + 8 + i * entry.size)
            require(record == (name.encode().ljust(64, b"\0"), size, offset),
                    f"factory PMT differs at mtd{i}")


def release_policy(slot, *, serial=8):
    require(type(slot) is str and slot in ("a", "b"), "invalid release slot")
    require(type(serial) is int and serial >= 8, "invalid release serial")
    parts = geometry()
    peer = "_b" if slot == "a" else "_a"
    writable = {"misc", "rootfs_" + slot}
    if serial >= 10:
        writable.update(name for name, _, _ in parts if name.endswith(peer))
    else:
        writable.update(name + peer for name in ("boot", "rootfs_sig", "rootfs"))
    return [[*p, p[0] in writable] for p in parts]


def release_action(slot, rollback):
    require(type(rollback) is bool and type(slot) is str and slot in ("a", "b")
            and (not rollback or slot == "a"), "invalid release boot mode")
    return "ab-rollback" if rollback else "ab-" + slot


def boot_policy(action, *, serial=8):
    if action in ("ab-a", "ab-b"):
        return release_policy(action[-1], serial=serial)
    require(action in ("ab-rollback", "ab-bridge"), "invalid maintenance mode")
    writable = (3, 29) if action == "ab-rollback" else (3,)
    return [[*p, i in writable] for i, p in enumerate(geometry())]


def peer_policy():
    """Only the offline, non-confirmable B trial. Both misc and A stay read-only."""
    return [[*p, i == 42] for i, p in enumerate(geometry())]


def build_policy(policy, *, peer=False):
    if not peer:
        return validate(policy)
    fixed = peer_policy()
    require(type(policy) is list and len(policy) == len(fixed)
            and all(type(row) is list and len(row) == 4 and type(row[0]) is str
                    and type(row[1]) is int and type(row[2]) is int and type(row[3]) is bool
                    for row in policy) and policy == fixed, "invalid offline B trial permissions")
    return fixed


def validate(policy):
    """Reconstruct a checked table, taking only the permission bits from JSON."""
    parts = geometry()
    require(type(policy) is list and len(policy) == len(parts), "expected 50 MTD permissions")
    checked = []
    for i, (row, part) in enumerate(zip(policy, parts)):
        require(type(row) is list and len(row) == 4 and type(row[0]) is str
                and type(row[1]) is int and type(row[2]) is int and type(row[3]) is bool
                and tuple(row[:3]) == part, f"invalid resident policy at mtd{i}")
        require(i not in (3, 29) or row[3], f"{part[0]} must be writable")
        checked.append([*part, row[3]])
    return checked


def compare(expected, actual):
    for i, (left, right) in enumerate(zip(validate(expected), validate(actual))):
        require(left == right, f"resident policy changed at mtd{i}")


def mask(policy):
    """Return the unsigned 64-bit C literal for the initramfs compiler."""
    bits = sum(1 << i for i, row in enumerate(validate(policy)) if row[3])
    return f"0x{bits:016x}ULL"


def header(policy, *, peer=False):
    return _rows(build_policy(policy, peer=peer))


def boot_header(action, *, serial=8):
    parts = boot_policy(action, serial=serial)
    slot = "b" if action == "ab-b" else "a"
    root = 42 if slot == "b" else 29
    return (f'#define RG_ACTION "{action}"\n#define RG_SLOT "{slot}"\n'
            f'#define RG_ACTIVE_ROOT {root}\n' + _rows(parts))


def _rows(parts):
    return "".join(f'{{ "{name}", 0x{start:08x}ULL, 0x{start+size:08x}ULL, {str(writable).lower()} }},\n'
                   for name, start, size, writable in parts)


def private_dir(directory):
    info = upgrade.directory(directory).stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "expected a private resident directory (0700)")
    return directory


def load(directory):
    require(directory.is_dir(), "missing resident directory; run capture-policy first")
    path = private_dir(directory) / "policy.json"
    try:
        with upgrade.regular(path, 8192) as stream:
            info = os.fstat(stream.fileno())
            require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600,
                    "expected private policy.json (0600)")
            data = stream.read(info.st_size + 1)
            require(len(data) == info.st_size, "policy.json size changed")
            return validate(json.loads(data))
    except FileNotFoundError:
        raise ValueError("missing policy.json; run capture-policy first") from None


def save(directory, policy):
    """Publish only complete files, never replace a previous capture or package."""
    checked = validate(policy)
    path = private_dir(directory) / "policy.json"
    with tempfile.NamedTemporaryFile(dir=directory) as tmp:
        tmp.write(json.dumps(checked).encode() + b"\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            compare(load(directory), checked)
