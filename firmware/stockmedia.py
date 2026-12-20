"""Offline AB256 media for the complete 500L 6.18.55 root.

The fixed OTA supplies one signed SquashFS payload whose logical volume is 432
LEBs.  This module derives the real root size from that payload (not from the
old 24-32 LEB recovery geometry), selects the largest configuration volume
that fits both the 6.18.55 ``CONFIG_MTD_UBI_BEB_LIMIT=2`` kernel and the
project's historic BEB=20 kernel without borrowing their bad-block reserve,
and builds a complete 256 MiB slot image.

The image contains two identical atomic layout copies and a canonical empty
UBIFS bound to the same slot and signed root.  Verification is strictly
offline: it checks the on-flash UBI headers, volume table, LEB mappings and
UBIFS superblock.  It cannot prove the capacity reported by a real UBI attach
or an actual UBIFS mount; that remains a device check.
"""
from dataclasses import dataclass
import functools
import hashlib
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import zlib

from kernel import mtk
from kernel.mtk import require
from . import TOP, WORK, mtdpolicy, ubi, upgrade
from . import squash as squashfs

TABLE_RECORDS = 128
RECORD = 172
TABLE_USED = TABLE_RECORDS * RECORD
TABLE_IO = (TABLE_USED + ubi.PAGE - 1) // ubi.PAGE * ubi.PAGE
ERASED_PEB = b"\xff" * ubi.PEB
ERASED_BODY = b"\xff" * ubi.LEB

# The AB256 flash is a 1 GiB NAND; UBI computes get_bad_peb_limit() from the
# whole device, even when a slot is only 256 MiB.
MASTER_PEBS = (1 << 30) // ubi.PEB
BEB_LIMITS = (2, 20)
LAYOUT_PEBS = 2
WL_PEBS = 1
EBA_PEBS = 1
INTERNAL_PEBS = LAYOUT_PEBS + WL_PEBS + EBA_PEBS
MIN_DATA_LEBS = squashfs.MIN_DATA_PEBS
ROOT_MTD = {"a": 29, "b": 42}
SIG_MTD = {"a": 28, "b": 41}
BOOT_MTD = {"a": 27, "b": 40}
UBIFS_EPOCH = "1600000000"


@dataclass(frozen=True)
class Root:
    """A signed SquashFS payload for one AB256 slot.

    ``squash`` is the exact signed payload, as returned by
    ``stock618.Release.squash`` / ``ubi.payload(volume)``.  It is not a
    padded logical UBI volume.

    ``slot`` selects the AB256 partition triplet and the canonical empty
    UBIFS identity.  It is only a construction label: it does not prove that
    the root or signature belongs to that slot.  The parent's signed boot DTB
    or release manifest must bind them.
    """
    slot: str
    squash: bytes
    signature: bytes

    def __post_init__(self):
        require(type(self.slot) is str and self.slot in ROOT_MTD, "invalid root slot")
        require(isinstance(self.squash, (bytes, bytearray, memoryview)),
                "expected a SquashFS payload")
        require(isinstance(self.signature, (bytes, bytearray, memoryview))
                and len(self.signature) == 3680, "invalid detached root signature")


@dataclass(frozen=True)
class Plan:
    """Capacity inputs.

    ``payload_bytes`` is the signed ``ubi.payload(volume)`` length.
    ``root_bytes`` is that length padded to a 4 KiB page, which is the logical
    root length used for LEB counting and capacity.
    """
    slot: str
    slot_mtd: int
    slot_offset: int
    slot_size: int
    pebs: int
    master_pebs: int
    payload_bytes: int
    root_bytes: int
    root_lebs: int
    data_lebs: int
    capacity_lebs: int
    legacy_data_lebs: int
    bad_blocks: int
    beb_limits: tuple[int, int]
    bad_limit_lebs: tuple[int, int]
    reserve_lebs: int


@dataclass(frozen=True)
class Report:
    """Offline media facts; mount and slot provenance are not proven here."""
    slot: str
    slot_mtd: int
    payload_bytes: int
    root_bytes: int
    root_lebs: int
    data_lebs: int
    capacity_lebs: int
    legacy_data_lebs: int
    pebs: int
    bad_blocks: int
    beb_limits: tuple[int, int]
    bad_limit_lebs: tuple[int, int]
    reserve_lebs: int
    root_sha256: str
    signature_sha256: str
    table_sha256: str
    table_sequences: tuple[int, int]
    image_sequence: int
    ubifs_lebs: int
    ubifs_max_lebs: int
    ubifs_leb_size: int
    ubifs_min_io_size: int
    ubifs_sha256: str
    free_pebs: int
    mount_data_lebs: int
    mount_proven: bool = False
    mount_note: str = (
        "UBI attach and UBIFS mount capacity are not proven offline; "
        "confirm on the 6.18.55 AB256 kernel")
    slot_proven: bool = False
    binding_note: str = (
        "root/signature slot provenance is not proven here; the parent's "
        "signed boot DTB or release manifest must bind them")


def _crc(data):
    return (zlib.crc32(data) ^ 0xFFFFFFFF) & 0xFFFFFFFF


def _squash_payload(squash):
    """Validate the signed payload and return its signed and page-aligned lengths."""
    require(isinstance(squash, (bytes, bytearray, memoryview)),
            "expected a SquashFS payload")
    require(len(squash) >= 96 and squash[:4] == b"hsqs", "expected a SquashFS payload")
    used = struct.unpack_from("<Q", squash, 40)[0]
    payload_bytes = mtk.align(used)
    page_bytes = mtk.align(used, ubi.PAGE)
    require(96 <= used <= payload_bytes == len(squash),
            "signed payload is not ubi.payload(volume)")
    require(not any(squash[used:payload_bytes]),
            "SquashFS payload padding is not zero")
    require(page_bytes <= ubi.ROOT_LIMIT, "root payload exceeds the AB256 slot")
    return payload_bytes, page_bytes


def geometry(squash, *, slot, bad_blocks=0):
    """Return the shared conservative rootfs_data capacity for one slot."""
    require(type(slot) is str and slot in ROOT_MTD, "invalid slot")
    require(type(bad_blocks) is int and 0 <= bad_blocks <= MASTER_PEBS,
            "invalid bad eraseblock count")
    payload_bytes, root_bytes = _squash_payload(squash)
    root_lebs = (root_bytes + ubi.LEB - 1) // ubi.LEB
    require(root_lebs > 0, "empty root payload")

    parts = mtdpolicy.geometry()
    boot = parts[BOOT_MTD[slot]]
    signature = parts[SIG_MTD[slot]]
    name, offset, size = parts[ROOT_MTD[slot]]
    require(boot[0] == "boot_" + slot and boot[2] == 32 << 20
            and boot[1] % ubi.PEB == 0,
            "unexpected AB256 boot partition")
    require(signature[0] == "rootfs_sig_" + slot and signature[2] == 1 << 20
            and signature[1] % ubi.PEB == 0,
            "unexpected AB256 root signature partition")
    require(name == "rootfs_" + slot and size == ubi.ROOT_LIMIT
            and offset % ubi.PEB == 0 and size % ubi.PEB == 0,
            "unexpected AB256 root partition")
    require(boot[1] + boot[2] == signature[1]
            and signature[1] + signature[2] == offset,
            "AB256 slot partitions are not contiguous")
    pebs = size // ubi.PEB
    require(pebs == ubi.ROOT_LIMIT // ubi.PEB, "unexpected AB256 slot size")

    # UBI reserves the layout volume plus one wear-levelling and one atomic
    # eraseblock.  It also reserves the BEB limit less the blocks already bad
    # on the device.  Requiring room for the full reserve at every BEB limit,
    # and for an actual bad-block count above that limit, gives a single
    # capacity both kernels can attach without consuming the reserve.
    bad_limit_lebs = tuple((MASTER_PEBS * limit + 1023) // 1024 for limit in BEB_LIMITS)
    reserve = INTERNAL_PEBS + max(bad_blocks, *bad_limit_lebs)
    capacity = pebs - reserve
    data_lebs = capacity - root_lebs
    try:
        legacy = squashfs.check_space(root_bytes)
    except ValueError as error:
        raise ValueError(f"insufficient AB256 capacity: {error}") from None
    require(data_lebs >= MIN_DATA_LEBS,
            "insufficient rootfs_data or bad-block reserve")
    require(data_lebs <= legacy, "capacity exceeds the conservative AB256 upper bound")
    return Plan(slot=slot, slot_mtd=ROOT_MTD[slot], slot_offset=offset, slot_size=size,
                pebs=pebs, master_pebs=MASTER_PEBS, payload_bytes=payload_bytes,
                root_bytes=root_bytes, root_lebs=root_lebs, data_lebs=data_lebs,
                capacity_lebs=root_lebs + data_lebs, legacy_data_lebs=legacy,
                bad_blocks=bad_blocks, beb_limits=BEB_LIMITS,
                bad_limit_lebs=bad_limit_lebs, reserve_lebs=reserve)


def _tool(name):
    local = upgrade.HOST / name
    if local.is_file():
        return str(local)
    found = shutil.which(name)
    if not found:
        fallback = TOP / ".tools" / "usr" / "bin" / name
        found = str(fallback) if fallback.is_file() else None
    require(found, f"{name} is required")
    return found


def ubifs_geometry(data):
    require(len(data) >= ubi.PAGE and len(data) % ubi.LEB == 0,
            "invalid UBIFS image length")
    magic, crc, _, length, node_type, group, _ = struct.unpack_from("<IIQIBBH", data, 0)
    require(magic == 0x06101831 and node_type == 6 and group == 0
            and 96 <= length <= len(data), "invalid UBIFS superblock")
    require(_crc(data[8:length]) == crc, "bad UBIFS superblock CRC")
    min_io, leb_size, leb_cnt, max_leb_cnt = struct.unpack_from("<IIII", data, 32)
    require(min_io == ubi.PAGE and leb_size == ubi.LEB,
            "unexpected UBIFS page or LEB geometry")
    require(0 < leb_cnt <= max_leb_cnt and len(data) == leb_cnt * ubi.LEB,
            "unexpected UBIFS LEB count")
    return dict(leb_cnt=leb_cnt, max_leb_cnt=max_leb_cnt, leb_size=leb_size,
                min_io_size=min_io)


@functools.lru_cache(maxsize=4)
def _empty_ubifs(data_lebs, slot, root_sha256):
    node = hashlib.sha256(b"rg500l-stockmedia\x00" + slot.encode("ascii") + b"\x00"
                          + root_sha256.encode("ascii")).hexdigest()[:12]
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockmedia-empty-") as name:
        tmp = Path(name)
        (tmp / "empty").mkdir(mode=0o700)
        env = dict(os.environ, TMPDIR=name, LC_ALL="C", SOURCE_DATE_EPOCH=UBIFS_EPOCH)
        command = [_tool("mkfs.ubifs"), "-U", "-m", str(ubi.PAGE), "-e", str(ubi.LEB),
                   "-c", str(data_lebs), "--uuid-node=" + node,
                   "-r", "empty", "-o", "data"]
        try:
            subprocess.run(command, cwd=tmp, env=env, check=True, timeout=120)
        except subprocess.CalledProcessError:
            raise ValueError("mkfs.ubifs rejected the configuration capacity") from None
        data = (tmp / "data").read_bytes()
    info = ubifs_geometry(data)
    require(info["max_leb_cnt"] == data_lebs, "mkfs.ubifs wrote the wrong maximum size")
    return data


def empty_ubifs(plan, root_sha256):
    """Build the canonical empty UBIFS bound to this slot and signed root."""
    require(isinstance(plan, Plan), "expected a media plan")
    require(type(root_sha256) is str and re.fullmatch("[0-9a-f]{64}", root_sha256),
            "invalid root digest")
    return _empty_ubifs(plan.data_lebs, plan.slot, root_sha256)


def _prepare(root_value, bad_blocks, verify):
    require(isinstance(root_value, Root), "expected a slot root")
    plan = geometry(root_value.squash, slot=root_value.slot, bad_blocks=bad_blocks)
    require(callable(verify), "expected a root signature verifier")
    payload = root_value.squash
    if isinstance(payload, bytearray):
        payload = memoryview(payload)
    signature = bytes(root_value.signature)
    verify(signature, payload, b"")
    return plan, payload, signature


def _sequence(root_sha256):
    value = int(root_sha256[:8], 16) % 0xFFFFFFFF
    return value or 1


def _atomic_tables(media, table, sequences):
    require(len(table) == TABLE_IO, "invalid volume table")
    require(type(sequences) is tuple and len(sequences) == 2
            and 0 < sequences[0] < sequences[1], "invalid layout sequence")
    require(media[:4] == b"UBI#", "unexpected UBI image")
    for lnum, sqnum in enumerate(sequences):
        base = lnum * ubi.PEB
        body = media[base + 2 * ubi.PAGE:base + ubi.PEB]
        require(body[:TABLE_IO] == table, "initial layout copy changed")
        require(body[TABLE_IO:] == ERASED_BODY[TABLE_IO:], "layout tail is not erased")
        vid = bytearray(64)
        vid[:4] = b"UBI!"
        vid[4] = 1  # VID version
        vid[5] = 1  # dynamic volume
        vid[6] = 1  # copied data: an atomic layout replacement
        vid[7] = 5  # layout volume compatibility
        struct.pack_into(">II", vid, 8, ubi.LAYOUT, lnum)
        struct.pack_into(">IIII", vid, 20, TABLE_IO, 0, 0, _crc(table))
        struct.pack_into(">Q", vid, 40, sqnum)
        struct.pack_into(">I", vid, 60, _crc(bytes(vid[:60])))
        media[base + ubi.PAGE:base + ubi.PAGE + 64] = vid


def build(root_value, *, bad_blocks=0, verify=mtk.check_pair):
    """Build the complete 256 MiB slot image for a signed root payload."""
    plan, payload, signature = _prepare(root_value, bad_blocks, verify)
    root_sha256 = hashlib.sha256(payload).hexdigest()
    empty = _empty_ubifs(plan.data_lebs, plan.slot, root_sha256)
    ubifs_geometry(empty)
    sequence = _sequence(root_sha256)
    with tempfile.TemporaryDirectory(dir=WORK, prefix="stockmedia-") as name:
        tmp = Path(name)
        with (tmp / "root").open("xb") as stream:
            stream.write(payload)
            zero = plan.root_bytes - len(payload)
            require(0 <= zero < ubi.PAGE, "root page padding overflow")
            stream.write(bytes(zero))
            tail = plan.root_lebs * ubi.LEB - plan.root_bytes
            require(0 <= tail < ubi.LEB, "root volume overflow")
            stream.write(ERASED_BODY[:tail])
        (tmp / "data").write_bytes(empty)
        (tmp / "volumes").write_text(
            "[rootfs]\nmode=ubi\nvol_id=0\nvol_type=dynamic\nvol_name=rootfs\n"
            f"image=root\nvol_size={plan.root_lebs * ubi.LEB}\n\n"
            "[rootfs_data]\nmode=ubi\nvol_id=1\nvol_type=dynamic\n"
            "vol_name=rootfs_data\n"
            f"image=data\nvol_size={plan.data_lebs * ubi.LEB}\n")
        command = [_tool("ubinize"), "-p", str(ubi.PEB), "-m", str(ubi.PAGE),
                   "-O", str(ubi.PAGE), "-Q", str(sequence), "-o", "media", "volumes"]
        try:
            subprocess.run(command, cwd=tmp, env=dict(os.environ, LC_ALL="C"),
                           check=True, timeout=120)
        except subprocess.CalledProcessError:
            raise ValueError("ubinize rejected the slot media") from None
        compact = (tmp / "media").read_bytes()

    expected = (LAYOUT_PEBS + plan.root_lebs + len(empty) // ubi.LEB) * ubi.PEB
    require(len(compact) == expected, "ubinize wrote an unexpected image")
    media = bytearray(b"\xff") * (plan.pebs * ubi.PEB)
    media[:len(compact)] = compact
    _atomic_tables(media, compact[2 * ubi.PAGE:2 * ubi.PAGE + TABLE_IO],
                  (sequence, sequence + 1))
    result = bytes(media)
    _inspect(result, plan, payload, signature)
    return result


def _check_root_leb(body, payload, plan, lnum):
    start = lnum * ubi.LEB
    signed = min(ubi.LEB, max(0, len(payload) - start))
    require(body[:signed] == payload[start:start + signed],
            f"rootfs LEB {lnum} signed bytes differ")
    zero_end = min(ubi.LEB, max(0, plan.root_bytes - start))
    if zero_end > signed:
        require(body[signed:zero_end] == bytes(zero_end - signed),
                f"rootfs LEB {lnum} page padding is not zero")
    require(body[max(signed, zero_end):]
            == ERASED_BODY[:ubi.LEB - max(signed, zero_end)],
            f"rootfs LEB {lnum} tail is not erased")


def _check_data_leb(body, empty, lnum):
    start = lnum * ubi.LEB
    require(start < len(empty), f"missing configuration LEB {lnum}")
    take = min(ubi.LEB, len(empty) - start)
    require(body[:take] == empty[start:start + take],
            f"configuration LEB {lnum} differs from the canonical empty UBIFS")
    require(body[take:] == ERASED_BODY[:ubi.LEB - take],
            f"configuration LEB {lnum} tail is not erased")


def _table(table, plan):
    require(len(table) == TABLE_IO, "invalid volume table length")
    padding = table[TABLE_USED:TABLE_IO]
    require(padding == bytes(TABLE_IO - TABLE_USED)
            or padding == ERASED_BODY[:TABLE_IO - TABLE_USED],
            "invalid volume table padding")
    expected = (plan.root_lebs, plan.data_lebs)
    for index in range(TABLE_RECORDS):
        record = table[index * RECORD:(index + 1) * RECORD]
        require(ubi.check_crc(record), f"bad volume table CRC at record {index}")
        if index > 1:
            require(not any(record[:-4]), f"extra volume table record {index}")
            continue
        size, alignment, data_pad, kind, updating, name_len = struct.unpack_from(
            ">IIIBBH", record)
        name = (b"rootfs", b"rootfs_data")[index]
        require(size == expected[index], f"wrong {name.decode()} volume size")
        require(alignment == 1 and data_pad == 0 and kind == 1 and updating == 0,
                f"invalid {name.decode()} volume layout")
        require(name_len == len(name) and record[16:16 + name_len] == name
                and not any(record[16 + name_len:144]),
                f"invalid {name.decode()} volume name")
        require(record[144] == 0 and not any(record[145:168]),
                f"invalid {name.decode()} volume flags or autoresize")


def _inspect(media, plan, payload, signature):
    require(isinstance(media, (bytes, bytearray, memoryview)), "expected slot media")
    view = memoryview(media)
    require(view.contiguous, "media buffer is not contiguous")
    require(len(view) == plan.pebs * ubi.PEB, "media is not one complete AB256 slot")
    require(len(payload) == plan.payload_bytes, "signed root length changed")
    require((plan.root_bytes + ubi.LEB - 1) // ubi.LEB == plan.root_lebs,
            "root page length changed")

    root_sha256 = hashlib.sha256(payload).hexdigest()
    signature_sha256 = hashlib.sha256(signature).hexdigest()
    empty = _empty_ubifs(plan.data_lebs, plan.slot, root_sha256)
    ubifs = ubifs_geometry(empty)
    require(ubifs["max_leb_cnt"] == plan.data_lebs, "UBIFS maximum size changed")
    empty_lebs = len(empty) // ubi.LEB

    layouts = {}
    roots = set()
    data = set()
    image_sequence = None
    empty_pebs = 0
    erased_tail = False

    for pnum in range(plan.pebs):
        start = pnum * ubi.PEB
        peb = view[start:start + ubi.PEB]
        if peb == ERASED_PEB:
            erased_tail = True
            empty_pebs += 1
            continue
        require(not erased_tail, f"non-erased PEB {pnum} after the erased tail")
        require(peb[:5] == b"UBI#\x01", f"bad EC header at PEB {pnum}")
        require(ubi.check_crc(peb[:64]), f"bad EC CRC at PEB {pnum}")
        require(struct.unpack_from(">II", peb, 16) == (ubi.PAGE, 2 * ubi.PAGE),
                f"bad EC offsets at PEB {pnum}")
        sequence = struct.unpack_from(">I", peb, 24)[0]
        require(sequence > 0, f"missing image sequence at PEB {pnum}")
        if image_sequence is None:
            image_sequence = sequence
        else:
            require(sequence == image_sequence, f"image sequence changed at PEB {pnum}")

        vid = peb[ubi.PAGE:ubi.PAGE + 64]
        body = peb[2 * ubi.PAGE:]
        if vid == b"\xff" * 64:
            require(body == ERASED_BODY, f"unallocated PEB {pnum} is not erased")
            empty_pebs += 1
            continue
        require(vid[:6] == b"UBI!\x01\x01", f"bad VID header at PEB {pnum}")
        require(ubi.check_crc(vid), f"bad VID CRC at PEB {pnum}")
        require(vid[4] == 1 and vid[5] == 1, f"bad VID version or volume type at PEB {pnum}")
        copy, compat = vid[6], vid[7]
        require(copy in (0, 1) and not any(vid[16:20])
                and not any(vid[36:40]) and not any(vid[48:60]),
                f"unexpected VID padding at PEB {pnum}")
        volume, lnum = struct.unpack_from(">II", vid, 8)
        data_size, used_ebs, data_pad, data_crc = struct.unpack_from(">IIII", vid, 20)
        require(used_ebs == 0 and data_pad == 0, f"unexpected dynamic VID at PEB {pnum}")
        sqnum = struct.unpack_from(">Q", vid, 40)[0]
        if volume == ubi.LAYOUT:
            require(lnum in (0, 1) and copy == 1 and compat == 5 and sqnum > 0,
                    f"layout copy is not atomic at PEB {pnum}")
            require(data_size == TABLE_IO and data_crc == _crc(body[:TABLE_IO]),
                    f"bad layout data at PEB {pnum}")
            require(body[TABLE_IO:] == ERASED_BODY[TABLE_IO:],
                    f"layout tail is not erased at PEB {pnum}")
            require(lnum not in layouts, "duplicate layout LEB")
            layouts[lnum] = (sqnum, bytes(body[:TABLE_IO]))
        elif volume == 0:
            require(copy == 0 and compat == 0 and sqnum == 0
                    and data_size == 0 and data_crc == 0,
                    f"unexpected rootfs mapping at PEB {pnum}")
            require(lnum < plan.root_lebs, f"rootfs LEB outside the volume at PEB {pnum}")
            require(lnum not in roots, "duplicate rootfs LEB")
            roots.add(lnum)
            _check_root_leb(body, payload, plan, lnum)
        elif volume == 1:
            require(copy == 0 and compat == 0 and sqnum == 0
                    and data_size == 0 and data_crc == 0,
                    f"unexpected rootfs_data mapping at PEB {pnum}")
            require(lnum < plan.data_lebs, f"rootfs_data LEB outside the volume at PEB {pnum}")
            require(lnum < empty_lebs, f"unexpected rootfs_data LEB {lnum}")
            require(lnum not in data, "duplicate rootfs_data LEB")
            data.add(lnum)
            _check_data_leb(body, empty, lnum)
        else:
            raise ValueError(f"unexpected UBI volume {volume} at PEB {pnum}")

    require(image_sequence is not None, "no UBI headers")
    require(set(layouts) == {0, 1}, "missing atomic layout copy")
    require(layouts[0][0] < layouts[1][0], "layout copies are out of order")
    require(layouts[0][1] == layouts[1][1], "volume table copies disagree")
    require(set(roots) == set(range(plan.root_lebs)), "incomplete rootfs volume")
    require(set(data) == set(range(empty_lebs)),
            "configuration volume is not the canonical empty UBIFS")
    free_pebs = plan.pebs - LAYOUT_PEBS - plan.root_lebs - empty_lebs
    require(empty_pebs == free_pebs, "unexpected number of free PEBs")
    _table(layouts[0][1], plan)

    return Report(
        slot=plan.slot, slot_mtd=plan.slot_mtd, payload_bytes=plan.payload_bytes,
        root_bytes=plan.root_bytes, root_lebs=plan.root_lebs, data_lebs=plan.data_lebs,
        capacity_lebs=plan.capacity_lebs, legacy_data_lebs=plan.legacy_data_lebs,
        pebs=plan.pebs, bad_blocks=plan.bad_blocks,
        beb_limits=plan.beb_limits, bad_limit_lebs=plan.bad_limit_lebs,
        reserve_lebs=plan.reserve_lebs, root_sha256=root_sha256,
        signature_sha256=signature_sha256,
        table_sha256=hashlib.sha256(layouts[0][1]).hexdigest(),
        table_sequences=(layouts[0][0], layouts[1][0]), image_sequence=image_sequence,
        ubifs_lebs=ubifs["leb_cnt"], ubifs_max_lebs=ubifs["max_leb_cnt"],
        ubifs_leb_size=ubifs["leb_size"], ubifs_min_io_size=ubifs["min_io_size"],
        ubifs_sha256=hashlib.sha256(empty).hexdigest(), free_pebs=free_pebs,
        mount_data_lebs=plan.data_lebs, mount_proven=False)


def check(media, root_value, *, bad_blocks=0, verify=mtk.check_pair):
    """Strictly verify a complete slot image against its signed root."""
    plan, payload, signature = _prepare(root_value, bad_blocks, verify)
    return _inspect(media, plan, payload, signature)
