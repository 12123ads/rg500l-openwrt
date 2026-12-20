"""Offline validation of the fixed AB256 partition table and private inputs."""
import hashlib
import json
import os
import re
import stat
import struct

from kernel.mtk import require
from . import PRIVATE, TOP, ubi, upgrade

AB256_SHA256 = "ae906066bc0a30388f5c4af065c2485829647cb7643a0f29053ce5e949253711"
ORIGINAL_PMT = "e12b4466cb8024855b4f4f9ae922cc60af1230ebc9371839dc827f1cb08970d5"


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
    """Cross-check both copies of the same PMT that the B guard pins."""
    parts = geometry()
    # Preserve the original order and duplicate keys instead of loading a dict.
    vendor = json.loads(upgrade.read(TOP / "private/vendor/partitions.json", 8192),
                        object_pairs_hook=list)
    require(type(vendor) is list and len(vendor) == len(parts), "wrong vendor partition count")
    for i, (name, offset, size) in enumerate(parts):
        require(vendor[i] == (name, [offset, size]) and all(type(n) is int for n in vendor[i][1]),
                f"vendor map differs at mtd{i}")
    pmt = upgrade.read(PRIVATE / "original/mtd49", 2 * ubi.PEB)
    require(hashlib.sha256(pmt).hexdigest() == ORIGINAL_PMT, "unexpected original PMT")
    # The pinned 5.15.150 pmt_parse reads name/size/offset at 0/64/80 and
    # clears mask_flags. All boundaries above are erase aligned, so there is
    # no factory override to add. Keep every read-only bit observed on B.
    entry = struct.Struct("<64sQ8xQ8x")
    for base in (0, ubi.PEB):
        for i, (name, offset, size) in enumerate(parts):
            record = entry.unpack_from(pmt, base + 8 + i * entry.size)
            require(record == (name.encode().ljust(64, b"\0"), size, offset),
                    f"factory PMT differs at mtd{i}")


def private_dir(directory):
    info = upgrade.directory(directory).stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "expected a private resident directory (0700)")
    return directory
