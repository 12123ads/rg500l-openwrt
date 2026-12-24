"""Same-unit AB256 layout and image metadata."""
from dataclasses import asdict, dataclass
import hashlib
import json
import re
import struct
import zlib

from kernel.mtk import require
from . import mtdpolicy, root, ubi, upgrade

PMT = "e12b4466cb8024855b4f4f9ae922cc60af1230ebc9371839dc827f1cb08970d5"
B_BOOT = "a1d6cd417659284239729c603c97c6e3fcb6020eb61b9560d4df13eb11f8c35e"
B_SIGNATURE = "625f07d0b6870c4b070b6a5f72f91e6fdf5e113dee7b68f9aa821ade90ac8e8c"
B_VOLUME = "9a973756afab046c9951d7b8d3bd8a7f98bd57eeda0309cab64f640adb56a941"
EPOCH = 1797201928


@dataclass(frozen=True)
class Layout:
    board: str
    target: str
    parts: tuple[tuple[str, int, int, bool], ...]
    boot_index: int
    sig_index: int
    ubi_index: int
    page: int
    peb: int
    bad_reserve: int

    def __post_init__(self):
        require(re.fullmatch(r"[a-z0-9,_-]+", self.board) and self.target == "mediatek/mt6890"
                and type(self.parts) is tuple and 3 <= len(self.parts) <= 64, "invalid board")
        require(all(type(x) is int for x in (self.page, self.peb, self.bad_reserve))
                and (self.page, self.peb, self.bad_reserve) == (ubi.PAGE, ubi.PEB, root.BAD_PEBS),
                "invalid NAND geometry")
        names = set()
        end = 0
        for row in self.parts:
            require(type(row) is tuple and len(row) == 4, "invalid part")
            name, start, size, writable = row
            require(type(name) is str and re.fullmatch(r"[a-zA-Z0-9_ .-]{1,63}", name)
                    and name not in names and type(writable) is bool, "invalid partition name or flags")
            require(type(start) is type(size) is int and start == end and size > 0
                    and size % self.peb == 0 and start + size <= 1 << 30, "invalid boundary")
            end += size
            names.add(name)
        roles = self.boot_index, self.sig_index, self.ubi_index
        require(len(set(roles)) == 3 and all(type(i) is int and 0 <= i < len(self.parts)
                and self.parts[i][3] for i in roles), "invalid writable targets")
        self.capacity(1)

    def capacity(self, length):
        leb = self.peb - 2 * self.page
        blocks = (length + leb - 1) // leb
        data = self.parts[self.ubi_index][2] // self.peb - self.bad_reserve - 4 - blocks
        require(length > 0 and data >= root.MIN_DATA_PEBS, "insufficient UBI capacity")
        return blocks, data

    @property
    def digest(self):
        raw = json.dumps(asdict(self), sort_keys=True, separators=(",", ":")) + "\n"
        return hashlib.sha256(raw.encode("ascii")).hexdigest()


def load_layout():
    """Reproduce the signed input's AB256 layout digest from local geometry."""
    try:
        table = mtdpolicy.geometry()
        roles = ("boot_a", "rootfs_sig_a", "rootfs_a")
        names = [row[0] for row in table]
        indices = tuple(names.index(name) for name in roles)
        parts = tuple((*row, row[0] in roles) for row in table)
        require(tuple(table[i][2] for i in indices) == (32 << 20, 1 << 20, ubi.ROOT_LIMIT),
                "unexpected target sizes")
        return Layout(upgrade.BOARD, upgrade.TARGET, parts, *indices,
                      ubi.PAGE, ubi.PEB, root.BAD_PEBS)
    except (ValueError, OSError) as exc:
        raise ValueError("AB256 input layout unavailable") from exc


def sha(data):
    return hashlib.sha256(data).hexdigest()


def split(data, kind):
    require(len(data) >= 16, "truncated firmware")
    magic, crc, tag, length = struct.unpack_from(">4sIII", data, len(data) - 16)
    header = 8 * kind
    require(magic == b"FWx0" and tag == kind << 24 and
            16 + header < length <= min(len(data), 16 + header + (30720 if kind else 1024))
            and crc == zlib.crc32(memoryview(data)[:-16]) ^ 0xffffffff
            and not any(data[-length:-length + header]), "invalid trailer")
    return data[:-length], data[-length + header:-16]
