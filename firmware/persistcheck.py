"""Check an initialized, expanded two-volume UBI snapshot without writing.

The snapshot is a 256 MiB MTD29 image without OOB bytes.  The candidate
directory must already have passed install.candidate(), so its root volume is
signed and bound to the boot image.  This reader accepts the layout Linux UBI
creates on the device (1024 PEBs, 80 PEBs reserved for bad-block handling plus
the two internal and two layout PEBs); a nandsim snapshot with a different
reserve is not a device snapshot.

Only the read-only rootfs logical volume is compared byte for byte.  The
rootfs_data volume is checked for UBI structure, not for UBIFS health.  Any
unknown or conflicting state is rejected; nothing is repaired.
"""
import argparse
import hashlib
from pathlib import Path
import struct
import sys
from zlib import crc32

from kernel.mtk import align, require
from . import install, root, ubi

SIZE = ubi.ROOT_LIMIT
TOTAL_PEBS = SIZE // ubi.PEB
LAYOUT = ubi.LAYOUT
DYNAMIC = 1
LAYOUT_COMPAT = 5
TABLE_RECORDS = 128
RECORD = 172
TABLE_USED = TABLE_RECORDS * RECORD
TABLE_IO = align(TABLE_USED, ubi.PAGE)
EC_MAX = 0x7FFFFFFF
RECORD_NAMES = (b"rootfs", b"rootfs_data")
ERASED_PEB = b"\xff" * ubi.PEB
ERASED_VID = b"\xff" * 64
ERASED_BODY = b"\xff" * ubi.LEB
TABLE_TAIL = b"\xff" * (ubi.LEB - TABLE_IO)
TABLE_ZERO_PAD = bytes(TABLE_IO - TABLE_USED)
TABLE_FF_PAD = b"\xff" * (TABLE_IO - TABLE_USED)


def _read_exact(stream, length):
    data = stream.read(length)
    require(data is not None and len(data) == length, "short MTD29 snapshot")
    return data


def _ec_header(peb, pnum):
    ec = peb[:64]
    require(ec[:5] == b"UBI#\x01", f"bad EC header at PEB {pnum}")
    require(ubi.check_crc(ec), f"bad EC CRC at PEB {pnum}")
    require(struct.unpack_from(">II", ec, 16) == (ubi.PAGE, 2 * ubi.PAGE),
            f"bad EC offsets at PEB {pnum}")
    require(struct.unpack_from(">Q", ec, 8)[0] <= EC_MAX,
            f"bad erase counter at PEB {pnum}")
    return struct.unpack_from(">I", ec, 24)[0]


def _vid_header(vid, data, pnum, *, installed):
    require(vid[:6] == b"UBI!\x01\x01", f"bad VID header at PEB {pnum}")
    require(ubi.check_crc(vid), f"bad VID CRC at PEB {pnum}")
    copy, compat = vid[6], vid[7]
    require(copy in (0, 1), f"bad copy flag at PEB {pnum}")
    vol, lnum = struct.unpack_from(">II", vid, 8)
    data_size, used_ebs, data_pad, data_crc = struct.unpack_from(">IIII", vid, 20)
    require(vol in (0, 1, LAYOUT), f"unexpected volume {vol} at PEB {pnum}")
    require(data_pad == 0 and used_ebs == 0, f"bad dynamic VID fields at PEB {pnum}")
    if vol == LAYOUT:
        require(lnum in (0, 1), f"extra layout LEB at PEB {pnum}")
        require(compat == LAYOUT_COMPAT, f"bad layout compat at PEB {pnum}")
    else:
        require(compat == 0, f"bad volume compat at PEB {pnum}")
    sqnum = struct.unpack_from(">Q", vid, 40)[0]
    if copy:
        require(0 < data_size <= ubi.LEB, f"bad copied data size at PEB {pnum}")
        require((crc32(data[:data_size]) ^ 0xFFFFFFFF) & 0xFFFFFFFF == data_crc,
                f"bad copied data CRC at PEB {pnum}")
        if installed and vol == 0:
            require(sqnum and data_size % ubi.PAGE == 0,
                    f"bad copied root sequence or length at PEB {pnum}")
            require(data[data_size:] == memoryview(ERASED_BODY)[data_size:],
                    f"copied root tail is not erased at PEB {pnum}")
    else:
        require(data_size == 0 and data_crc == 0, f"bad empty VID data at PEB {pnum}")
    return vol, lnum, sqnum


def _table_record(index, record):
    require(ubi.check_crc(record), f"bad volume table CRC at record {index}")
    size, alignment, data_pad, kind, updating, name_len = struct.unpack_from(
        ">IIIBBH", record)
    if index > 1:
        require(record[:-4] == bytes(RECORD - 4), f"extra volume table record {index}")
        return
    name = RECORD_NAMES[index]
    require(size > 0 and alignment == 1 and data_pad == 0 and kind == DYNAMIC,
            f"bad volume layout for {name.decode()}")
    require(updating == 0, f"volume update marker set for {name.decode()}")
    require(name_len == len(name) and record[16:16 + name_len] == name
            and record[16 + name_len:144] == bytes(128 - name_len),
            f"bad volume name for {name.decode()}")
    require(record[144] == 0, f"volume not initialized: {name.decode()}")
    require(record[145:168] == bytes(23), f"bad volume flags for {name.decode()}")


def verify_stream(stream, volume, *, initial=None, resident=False, expanded=False, interrupted=False):
    """Read the snapshot at the stream position, returning only UBI structure.

    The stream is advanced by exactly SIZE bytes, so a caller may keep a
    reference root or other trailer after it.  ``volume`` is the already
    verified ``ubi.root_volume(raw, fresh=True)`` of the signed candidate.
    With the matching initial UBI image, an exact original layout PEB may
    survive until asynchronous erasure after the first atomic resize.
    Installed roots may contain several generations of a root LEB. The
    legacy resident layout is fixed. Expanded media uses the signed volume size
    and cannot claim the first-boot autoresize exception.
    """
    require(not expanded or (not resident and initial is None), "incompatible Expanded media snapshot mode")
    installed = resident or expanded
    require(isinstance(volume, (bytes, bytearray)) and volume
            and len(volume) % ubi.LEB == 0 and len(volume) <= ubi.ROOT_LIMIT,
            "invalid candidate root volume")
    expected_data = root.check_space(len(volume))
    expected_root = len(volume) // ubi.LEB
    wanted = memoryview(volume)

    roots = {}
    layout = {}
    original_tables = set()
    replacements = {}
    data_generations = {}
    sequences = set()
    retired_data = 0
    image_seq = None
    erased_pebs = empty_pebs = 0

    for pnum in range(TOTAL_PEBS):
        peb = _read_exact(stream, ubi.PEB)
        if peb == ERASED_PEB:
            erased_pebs += 1
            continue
        # A power cut can leave a free PEB between erase and its next EC
        # header. Compact images still require one contiguous erased tail.
        require(not erased_pebs or (expanded and interrupted),
                f"non-erased PEB {pnum} after erased tail")
        seq = _ec_header(peb, pnum)
        if image_seq is None:
            image_seq = seq
        else:
            require(seq == image_seq, f"image sequence changed at PEB {pnum}")
        vid = peb[ubi.PAGE:ubi.PAGE + 64]
        data = memoryview(peb)[2 * ubi.PAGE:]
        if vid == ERASED_VID:
            require(data == ERASED_BODY, f"unallocated PEB {pnum} is not erased")
            empty_pebs += 1
            continue
        vol, lnum, sqnum = _vid_header(vid, data, pnum, installed=installed)
        # Linux ubi_compare_lebs selects the higher VID sequence. A copied
        # PEB has already passed its data CRC in _vid_header. Never recover
        # a damaged copy silently or infer freshness from physical order.
        if sqnum:
            require(sqnum not in sequences, "duplicate UBI sequence number")
            sequences.add(sqnum)
        if vol == LAYOUT:
            start = pnum * ubi.PEB
            if (initial is not None and pnum == lnum and sqnum == 0 and not vid[6]
                    and data[RECORD + 144] == 1
                    and peb == memoryview(initial)[start:start + ubi.PEB]):
                original_tables.add(lnum)
                continue
            if vid[6] and sqnum and struct.unpack_from(">I", vid, 20)[0] == TABLE_IO:
                replacements[lnum] = sqnum
        if vol == 0:
            require(lnum < expected_root, "rootfs LEB outside candidate volume")
            # Sequence zero is shared by initial PEBs, but never twice for
            # one LEB. Retain only match results, not the snapshot payload.
            versions = roots.setdefault(lnum, {})
            require(not versions or (installed and sqnum not in versions),
                    f"duplicate root LEB {lnum}")
            start = lnum * ubi.LEB
            versions[sqnum] = data == wanted[start:start + ubi.LEB]
        elif vol == 1:
            # UBIFS can unmap and reuse a LEB before the old PEB is erased.
            # On this board the factory data volume has no initial mappings.
            previous = data_generations.get(lnum)
            if previous is not None:
                require(previous and sqnum, f"ambiguous duplicate data LEB {lnum}")
                retired_data += 1
                sqnum = max(previous, sqnum)
            data_generations[lnum] = sqnum
        else:
            require(lnum not in layout, f"duplicate layout LEB {lnum}")
            layout[lnum] = bytes(data)
    require(image_seq is not None, "no UBI headers")
    require(set(layout) == {0, 1}, "missing layout volume copy")
    if expanded:
        require(set(replacements) == {0, 1}, "Expanded media requires two atomic layout copies")
    if original_tables:
        require(set(replacements) == {0, 1} and replacements[0] < replacements[1],
                "unproven atomic layout replacement")
    require(layout[0][:TABLE_IO] == layout[1][:TABLE_IO],
            "volume table copies disagree")
    table = layout[0]
    require(layout[0][TABLE_IO:] == TABLE_TAIL
            and layout[1][TABLE_IO:] == TABLE_TAIL,
            "volume table tail is not erased")
    padding = table[TABLE_USED:TABLE_IO]
    require(padding == TABLE_ZERO_PAD or padding == TABLE_FF_PAD,
            "volume table padding is invalid")
    for index in range(TABLE_RECORDS):
        _table_record(index, table[index * RECORD:(index + 1) * RECORD])
    rootfs_size = struct.unpack_from(">I", table, 0)[0]
    data_size = struct.unpack_from(">I", table, RECORD)[0]
    require(rootfs_size == expected_root, "rootfs volume size changed")
    require(data_size == expected_data, "rootfs_data is not expanded for this device")
    require(len(roots) == rootfs_size, "incomplete rootfs volume")
    require(all(versions[max(versions)] for versions in roots.values()),
            "read-only root volume does not match signed candidate")
    if resident:
        require((rootfs_size, data_size) == (24, 916), "wrong resident volume sizes")
    if installed:
        require(data_generations, "no mapped configuration blocks")
    require(all(lnum < data_size for lnum in data_generations),
            "rootfs_data LEB outside the volume")
    return {
        "rootfs_leb": rootfs_size,
        "rootfs_data_leb": data_size,
        "layout_copies": len(layout),
        "retired_tables": len(original_tables),
        "mapped_data_leb": len(data_generations),
        "retired_data_peb": retired_data,
        "free_peb": empty_pebs,
        "erased_peb": erased_pebs,
        "image_seq": image_seq,
        "root_sha256": hashlib.sha256(volume).hexdigest(),
    }


def verify_snapshot(path, candidate):
    """Verify an exact 256 MiB MTD29 file against a signed candidate directory."""
    path = Path(path)
    require(path.is_file() and not path.is_symlink(), "expected a regular snapshot file")
    require(path.stat().st_size == SIZE, "snapshot is not exactly 256 MiB")
    parts = install.candidate(Path(candidate))
    volume = ubi.root_volume(parts[29], fresh=True)
    with path.open("rb") as stream:
        report = verify_stream(stream, volume, initial=parts[29])
        require(stream.tell() == SIZE, "snapshot read did not stop at 256 MiB")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    opts = parser.parse_args(argv)
    try:
        report = verify_snapshot(opts.snapshot, opts.candidate)
    except (ValueError, OSError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1
    print("PASS: initialized two-volume UBI snapshot")
    for key in ("rootfs_leb", "rootfs_data_leb", "layout_copies", "retired_tables", "mapped_data_leb",
                "retired_data_peb", "free_peb", "erased_peb", "image_seq", "root_sha256"):
        print(f"{key}: {report[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
