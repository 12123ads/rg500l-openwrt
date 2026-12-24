"""Offline validation and compiler inputs for the resident AB256 MTD policy."""
import hashlib
import json
import os
import re
import stat
import struct

from kernel.mtk import require
from . import PRIVATE, TOP, ubi, upgrade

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
    """Cross-check both copies of this unit's original partition table."""
    from .fullimage import PMT

    parts = geometry()
    # Preserve the original order and duplicate keys instead of loading a dict.
    vendor = json.loads(upgrade.read(TOP / "private/vendor/partitions.json", 8192),
                        object_pairs_hook=list)
    require(type(vendor) is list and len(vendor) == len(parts), "wrong vendor partition count")
    for i, (name, offset, size) in enumerate(parts):
        require(vendor[i] == (name, [offset, size]) and all(type(n) is int for n in vendor[i][1]),
                f"vendor map differs at mtd{i}")
    pmt = upgrade.read(PRIVATE / "original/mtd49", 2 * ubi.PEB)
    require(hashlib.sha256(pmt).hexdigest() == PMT, "unexpected original PMT")
    # The pinned 5.15.150 pmt_parse reads name/size/offset at 0/64/80 and
    # clears mask_flags. All boundaries above are erase aligned, so there is
    # no factory override to add. Keep every read-only bit observed on B.
    entry = struct.Struct("<64sQ8xQ8x")
    for base in (0, ubi.PEB):
        for i, (name, offset, size) in enumerate(parts):
            record = entry.unpack_from(pmt, base + 8 + i * entry.size)
            require(record == (name.encode().ljust(64, b"\0"), size, offset),
                    f"factory PMT differs at mtd{i}")


def release_policy(slot, *, serial):
    require(type(slot) is str and slot in ("a", "b"), "invalid release slot")
    require(type(serial) is int and serial >= 10, "invalid release serial")
    parts = geometry()
    peer = "_b" if slot == "a" else "_a"
    writable = {"misc", "rootfs_" + slot}
    writable.update(name for name, _, _ in parts if name.endswith(peer))
    return [[*p, p[0] in writable] for p in parts]


def release_action(slot):
    require(slot in ("a", "b"), "invalid release boot mode")
    return "ab-" + slot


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


def _rows(parts):
    return "".join(f'{{ "{name}", 0x{start:08x}ULL, 0x{start+size:08x}ULL, {str(writable).lower()} }},\n'
                   for name, start, size, writable in parts)


def private_dir(directory):
    info = upgrade.directory(directory).stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "expected a private resident directory (0700)")
    return directory


def parts_header(slot, serial):
    """The compiled AB256 slot and write table for one release build.

    The NAND driver includes this header, so the slot, signed action and
    bitmap are fixed at build time; the AB manager still decides at run time
    which of the permitted writes may happen. Both the native firmware build
    and the release builder use this single generator.
    """
    require(type(serial) is int and serial >= 10, "the driver policy needs a v2 release")
    parts = release_policy(slot, serial=serial)
    root = 42 if slot == "b" else 29
    return (f'/* Generated by firmware.mtdpolicy for slot {slot}, serial {serial}. */\n'
            f'#define RG_ACTION "{release_action(slot)}"\n#define RG_SLOT "{slot}"\n'
            f'#define RG_ACTIVE_ROOT {root}\n' + _rows(parts))


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parts-header", action="store_true", required=True)
    parser.add_argument("--slot", choices=("a", "b"), required=True)
    parser.add_argument("--serial", type=int, required=True)
    args = parser.parse_args()
    print(parts_header(args.slot, args.serial), end="")
