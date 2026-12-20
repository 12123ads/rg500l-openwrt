"""Offline boundary tests for the initialized UBI snapshot reader."""
import contextlib
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from firmware import persistcheck, root, ubi

PEB, PAGE = ubi.PEB, ubi.PAGE
LEB = ubi.LEB
LAYOUT = ubi.LAYOUT
SEQ = 0x2000
TABLE_RECORDS = persistcheck.TABLE_RECORDS
RECORD = persistcheck.RECORD
TABLE_USED = persistcheck.TABLE_USED
TABLE_IO = persistcheck.TABLE_IO
TOTAL = persistcheck.TOTAL_PEBS
ROOT_COUNT = 4
ROOT_DATA = tuple(bytes([index + 1]) * LEB for index in range(ROOT_COUNT))
DATA_A = b"A" * LEB
DATA_B = b"B" * LEB
EXPECTED_DATA = root.check_space(ROOT_COUNT * LEB)


def crc(data):
    return zlib.crc32(data) ^ 0xFFFFFFFF


def ec_header(*, value=0, sequence=SEQ, vid_offset=PAGE, data_offset=2 * PAGE):
    header = bytearray(64)
    struct.pack_into(">IB3xQIII32xI", header, 0, 0x55424923, 1, value,
                     vid_offset, data_offset, sequence, 0)
    struct.pack_into(">I", header, 60, crc(header[:60]))
    return bytes(header)


def vid_header(vol, lnum, *, copy=0, compat=0, body=b"", data_size=None,
               data_crc=None, sqnum=0):
    if data_size is None:
        data_size = len(body) if copy else 0
    if data_crc is None:
        data_crc = crc(body[:data_size]) if copy else 0
    header = bytearray(64)
    struct.pack_into(">IBBBBII4xIIII4xQ12xI", header, 0, 0x55424921, 1, 1,
                     copy, compat, vol, lnum, data_size, 0, 0, data_crc,
                     sqnum, 0)
    struct.pack_into(">I", header, 60, crc(header[:60]))
    return bytes(header)


def peb(ec, vid, body):
    assert len(ec) == 64 and len(vid) == 64 and len(body) == LEB
    return ec + b"\xff" * (PAGE - 64) + vid + b"\xff" * (PAGE - 64) + body


FREE_PEB = peb(ec_header(), b"\xff" * 64, b"\xff" * LEB)
ERASED_PEB = b"\xff" * PEB


def record(index, size, name, *, flags=0, updating=0):
    data = bytearray(RECORD)
    struct.pack_into(">IIIBBH", data, 0, size, 1, 0, 1, updating, len(name))
    data[16:16 + len(name)] = name
    data[144] = flags
    struct.pack_into(">I", data, 168, crc(data[:168]))
    return bytes(data)


EMPTY = bytes(168) + struct.pack(">I", crc(bytes(168)))


def volume_table(root_size, data_size, *, flags=0, updating=0, extra=None):
    data = bytearray()
    data += record(0, root_size, b"rootfs")
    data += record(1, data_size, b"rootfs_data", flags=flags, updating=updating)
    for index in range(2, TABLE_RECORDS):
        data += (extra or {}).get(index, EMPTY)
    assert len(data) == TABLE_USED
    return bytes(data) + b"\xff" * (LEB - TABLE_USED)


def layout_peb(table, index, sequence):
    return peb(ec_header(), vid_header(LAYOUT, index, copy=1, compat=5, body=table,
                                       data_size=TABLE_IO, sqnum=sequence), table)


def candidate_raw(data=ROOT_DATA, *, data_size=5, flags=1):
    table = volume_table(len(data), data_size, flags=flags)
    blocks = [peb(ec_header(), vid_header(0, index, body=body), body)
              for index, body in enumerate(data)]
    return b"".join(blocks + [layout_peb(table, i, 0) for i in (0, 1)])


def snapshot_parts(data=ROOT_DATA, *, data_size=None, flags=0, updating=0,
                   root_size=None, table0=None, table1=None, extra=None,
                   data_lnums=None):
    root_size = len(data) if root_size is None else root_size
    data_size = EXPECTED_DATA if data_size is None else data_size
    table0 = (volume_table(root_size, data_size, flags=flags, updating=updating,
                           extra=extra) if table0 is None else table0)
    table1 = table0 if table1 is None else table1
    blocks = {}
    for index, body in enumerate(data):
        blocks[index] = peb(ec_header(), vid_header(0, index, body=body), body)
    blocks[len(data)] = layout_peb(table0, 0, 1)
    blocks[len(data) + 1] = layout_peb(table1, 1, 2)
    position = len(data) + 2
    if data_lnums is None:
        data_lnums = ((0, DATA_A), (7, DATA_B))
    for lnum, body in data_lnums:
        blocks[position] = peb(ec_header(), vid_header(
            1, lnum, copy=1, body=body), body)
        position += 1
    return blocks, position


def valid_snapshot():
    blocks, end = snapshot_parts()
    return blocks, end + 16


class SnapshotStream:
    """A 256 MiB chunked stream without materializing the whole snapshot."""

    def __init__(self, blocks, ec_free_end, *, prefix=b"", trailing=b""):
        self.blocks = blocks
        self.ec_free_end = ec_free_end
        self.prefix = memoryview(prefix)
        self.trailing = memoryview(trailing)
        self.prefix_pos = 0
        self.position = 0
        self.offset = 0
        self.trailing_pos = 0

    def _peb(self, pnum):
        if pnum in self.blocks:
            return self.blocks[pnum]
        return FREE_PEB if pnum < self.ec_free_end else ERASED_PEB

    def read(self, size):
        chunks = []
        while size:
            if self.prefix_pos < len(self.prefix):
                take = min(size, len(self.prefix) - self.prefix_pos)
                chunks.append(bytes(self.prefix[self.prefix_pos:
                                                self.prefix_pos + take]))
                self.prefix_pos += take
                size -= take
                continue
            if self.position < TOTAL:
                data = self._peb(self.position)
                take = min(size, PEB - self.offset)
                chunks.append(data[self.offset:self.offset + take])
                self.offset += take
                size -= take
                if self.offset == PEB:
                    self.position += 1
                    self.offset = 0
                continue
            if self.trailing_pos < len(self.trailing):
                take = min(size, len(self.trailing) - self.trailing_pos)
                chunks.append(bytes(self.trailing[self.trailing_pos:
                                                   self.trailing_pos + take]))
                self.trailing_pos += take
                size -= take
                continue
            break
        return b"".join(chunks)


def write_snapshot(path, blocks, ec_free_end):
    with path.open("wb") as stream:
        for pnum in range(TOTAL):
            stream.write(blocks.get(
                pnum, FREE_PEB if pnum < ec_free_end else ERASED_PEB))


class PersistentCheck(unittest.TestCase):
    def setUp(self):
        self.blocks, self.end = valid_snapshot()
        self.volume = b"".join(ROOT_DATA)

    def stream(self, blocks=None, end=None, **kwargs):
        return SnapshotStream(blocks if blocks is not None else self.blocks,
                              self.end if end is None else end, **kwargs)

    def assert_rejected(self, blocks=None, end=None, text=None):
        with self.assertRaisesRegex(ValueError, text or ""):
            persistcheck.verify_stream(self.stream(blocks, end), self.volume)

    def test_valid_snapshot(self):
        stream = self.stream()
        report = persistcheck.verify_stream(stream, self.volume)
        self.assertEqual(report["rootfs_leb"], ROOT_COUNT)
        self.assertEqual(report["rootfs_data_leb"], EXPECTED_DATA)
        self.assertEqual(report["layout_copies"], 2)
        self.assertEqual(report["mapped_data_leb"], 2)
        self.assertEqual(report["free_peb"], 16)
        self.assertEqual(report["erased_peb"], TOTAL - self.end)
        self.assertEqual(report["image_seq"], SEQ)
        self.assertEqual(report["root_sha256"],
                         hashlib.sha256(self.volume).hexdigest())
        self.assertEqual(len(stream.read(1)), 0)

    def test_stream_position_and_trailer_are_preserved(self):
        stream = self.stream(prefix=b"HEAD", trailing=b"ROOT")
        self.assertEqual(stream.read(4), b"HEAD")
        persistcheck.verify_stream(stream, self.volume)
        self.assertEqual(stream.read(4), b"ROOT")
        self.assertEqual(stream.read(1), b"")

    def test_short_stream(self):
        with self.assertRaisesRegex(ValueError, "short MTD29 snapshot"):
            persistcheck.verify_stream(io.BytesIO(b"short"), self.volume)

    def test_blank_package_is_not_initialized(self):
        for flags in (0, 1):
            with self.subTest(flags=flags):
                self.assert_rejected(*snapshot_parts(data_size=5, flags=flags),
                                     text="not expanded|not initialized")

    def test_wrong_expanded_size(self):
        self.assert_rejected(*snapshot_parts(data_size=EXPECTED_DATA - 1),
                             text="not expanded")

    def test_volume_update_marker(self):
        self.assert_rejected(*snapshot_parts(updating=1),
                             text="update marker")

    def test_autoresize_flag_must_be_cleared(self):
        self.assert_rejected(*snapshot_parts(flags=1),
                             text="not initialized")

    def test_extra_volume_record(self):
        extra = {2: record(2, 1, b"hidden")}
        self.assert_rejected(*snapshot_parts(extra=extra), text="extra volume")

    def test_table_copies_disagree(self):
        table0 = volume_table(ROOT_COUNT, EXPECTED_DATA)
        table1 = volume_table(ROOT_COUNT, EXPECTED_DATA - 1)
        self.assert_rejected(*snapshot_parts(table0=table0, table1=table1),
                             text="copies disagree")

    def test_table_padding_conflict(self):
        table0 = volume_table(ROOT_COUNT, EXPECTED_DATA)
        table1 = bytearray(table0)
        table1[TABLE_USED:TABLE_IO] = bytes(TABLE_IO - TABLE_USED)
        self.assert_rejected(*snapshot_parts(table0=table0, table1=bytes(table1)),
                             text="copies disagree")

    def test_table_padding(self):
        table = bytearray(volume_table(ROOT_COUNT, EXPECTED_DATA))
        table[TABLE_USED] = 0
        self.assert_rejected(*snapshot_parts(table0=bytes(table), table1=bytes(table)),
                             text="padding")

    def test_zero_table_padding_is_accepted(self):
        table = bytearray(volume_table(ROOT_COUNT, EXPECTED_DATA))
        table[TABLE_USED:TABLE_IO] = bytes(TABLE_IO - TABLE_USED)
        blocks, end = snapshot_parts(table0=bytes(table), table1=bytes(table))
        report = persistcheck.verify_stream(self.stream(blocks, end), self.volume)
        self.assertEqual(report["rootfs_data_leb"], EXPECTED_DATA)

    def test_bad_table_crc(self):
        table = bytearray(volume_table(ROOT_COUNT, EXPECTED_DATA))
        table[168] ^= 1
        self.assert_rejected(*snapshot_parts(table0=bytes(table), table1=bytes(table)),
                             text="table CRC")

    def test_bad_ec_header(self):
        cases = [
            (ec_header(sequence=SEQ + 1), "image sequence"),
            (ec_header(vid_offset=PAGE + 16), "EC offsets"),
            (bytes([0]) + ec_header()[1:], "EC header"),
            (ec_header(value=0x80000000), "erase counter"),
        ]
        for header, text in cases:
            with self.subTest(text=text):
                blocks = dict(self.blocks)
                blocks[8] = peb(header, b"\xff" * 64, b"\xff" * LEB)
                self.assert_rejected(blocks, text=text)

    def test_bad_ec_crc(self):
        blocks = dict(self.blocks)
        header = bytearray(ec_header())
        header[60] ^= 1
        blocks[8] = peb(bytes(header), b"\xff" * 64, b"\xff" * LEB)
        self.assert_rejected(blocks, text="EC CRC")

    def test_bad_vid_crc(self):
        blocks = dict(self.blocks)
        block = bytearray(self.blocks[0])
        block[PAGE + 60] ^= 1
        blocks[0] = bytes(block)
        self.assert_rejected(blocks, text="VID CRC")

    def test_extra_vid_volume(self):
        blocks = dict(self.blocks)
        blocks[8] = peb(ec_header(), vid_header(2, 0, body=b"\xff" * LEB),
                        b"\xff" * LEB)
        self.assert_rejected(blocks, text="unexpected volume")

    def test_layout_compat(self):
        table = volume_table(ROOT_COUNT, EXPECTED_DATA)
        blocks = dict(self.blocks)
        blocks[ROOT_COUNT] = peb(
            ec_header(), vid_header(LAYOUT, 0, copy=1, compat=1, body=table,
                                    data_size=TABLE_IO), table)
        self.assert_rejected(blocks, text="layout compat")

    def test_only_exact_retired_autoresize_tables_are_ignored(self):
        old = volume_table(ROOT_COUNT, 5, flags=1)
        new = volume_table(ROOT_COUNT, EXPECTED_DATA)
        originals = [peb(ec_header(), vid_header(LAYOUT, i, compat=5), old)
                     for i in (0, 1)]
        initial = b"".join(originals)
        blocks = {p + 2: block for p, block in self.blocks.items()}
        blocks.update(enumerate(originals))
        def replacement(i, seq, size=TABLE_IO, data=new):
            return peb(ec_header(), vid_header(LAYOUT, i, compat=5, copy=1,
                       body=data, data_size=size, sqnum=seq), data)
        pos = ROOT_COUNT + 2
        blocks[pos] = replacement(0, 1)
        blocks[pos + 1] = replacement(1, 2)
        def read(changes):
            return persistcheck.verify_stream(self.stream({**blocks, **changes}),
                                              self.volume, initial=initial)
        self.assertEqual(read({})["retired_tables"], 2)
        self.assertEqual(read({0: FREE_PEB})["retired_tables"], 1)
        self.assert_rejected(blocks, text="duplicate")
        corrupted = bytearray(blocks[pos])
        corrupted[2 * PAGE] ^= 1
        for changes in ({pos: FREE_PEB}, {0: originals[1]}, {pos: bytes(corrupted)},
                        {pos: replacement(0, 0)}, {pos: replacement(0, 2)},
                        {pos: replacement(0, 3)}, {pos: replacement(0, 1, PAGE)},
                        {pos: replacement(0, 1, data=old)},
                        {0: peb(ec_header(value=1), vid_header(LAYOUT, 0, compat=5), old)},
                        {10: replacement(0, 3)}, {10: blocks[8]}):
            with self.subTest(positions=list(changes)), self.assertRaises(ValueError):
                read(changes)

    def test_pending_erase_of_reused_data_leb(self):
        def generation(seq, body, *, copied=False, checksum=None, lnum=3):
            vid = vid_header(1, lnum, copy=int(copied), sqnum=seq, body=body,
                             data_crc=checksum)
            return peb(ec_header(), vid, body)

        first = generation(9, DATA_A)
        for latest in (generation(14, DATA_B), generation(14, DATA_B, copied=True)):
            for a, b in ((first, latest), (latest, first)):
                blocks = {**self.blocks, 8: a, 9: b}
                result = persistcheck.verify_stream(self.stream(blocks), self.volume)
                self.assertEqual(result["mapped_data_leb"], 3)
                self.assertEqual(result["retired_data_peb"], 1)

        for bad in (generation(9, DATA_B), generation(0, DATA_B),
                    generation(9, DATA_B, lnum=4),
                    generation(14, DATA_B, copied=True, checksum=0)):
            for a, b in ((first, bad), (bad, first)):
                self.assert_rejected({**self.blocks, 8: a, 9: b},
                                     text="duplicate|copied data CRC")

    def test_newer_sequence_cannot_replace_signed_root(self):
        blocks = dict(self.blocks)
        for pos, sequence in ((0, 9), (8, 14)):
            blocks[pos] = peb(ec_header(), vid_header(0, 0, sqnum=sequence), ROOT_DATA[0])
        self.assert_rejected(blocks, text="duplicate root")

    def test_expanded_layout_requires_atomic_copies(self):
        data = (ROOT_DATA[0],) * 24
        volume = b"".join(data)
        table = volume_table(24, 916)
        blocks, end = snapshot_parts(data, table0=table)

        def inspect(changes, *, expanded=True):
            return persistcheck.verify_stream(self.stream({**blocks, **changes}, end),
                                              volume, expanded=expanded)

        self.assertEqual(inspect({})["rootfs_data_leb"], 916)
        static = {24 + i: peb(ec_header(), vid_header(LAYOUT, i, compat=5), table)
                  for i in (0, 1)}
        self.assertEqual(inspect(static, expanded=False)["layout_copies"], 2)
        with self.assertRaisesRegex(ValueError, "atomic layout"):
            inspect(static)
        for i in (0, 1):
            with self.assertRaisesRegex(ValueError, "atomic layout"):
                inspect({24 + i: static[24 + i]})
            for change, error in ((dict(sqnum=0), "atomic layout"),
                                  (dict(data_size=TABLE_IO - PAGE), "atomic layout"),
                                  (dict(data_crc=crc(table[:TABLE_IO]) ^ 1), "copied data CRC")):
                fields = dict(sqnum=i + 1, data_size=TABLE_IO)
                fields.update(change)
                vid = vid_header(LAYOUT, i, compat=5, copy=1, body=table, **fields)
                with self.subTest(index=i, change=change), self.assertRaisesRegex(ValueError, error):
                    inspect({24 + i: peb(ec_header(), vid, table)})

    def test_expanded_uses_latest_complete_root(self):
        def generation(sequence, data, size=LEB):
            return peb(ec_header(), vid_header(0, 0, copy=1, sqnum=sequence,
                                               body=data, data_size=size), data)

        def inspect(first, second):
            return persistcheck.verify_stream(self.stream({**self.blocks, 0: first, 9: second}),
                                              self.volume, expanded=True)

        old = generation(3, DATA_A)
        current = generation(4, ROOT_DATA[0])
        for first, second in ((old, current), (current, old)):
            report = inspect(first, second)
            self.assertEqual(report["root_sha256"], hashlib.sha256(self.volume).hexdigest())
        for bad in (generation(5, DATA_B), generation(4, DATA_B),
                    generation(5, ROOT_DATA[0], LEB - PAGE),
                    generation(0, ROOT_DATA[0]), generation(5, ROOT_DATA[0], LEB - 1)):
            with self.assertRaises(ValueError):
                inspect(current, bad)
        with self.assertRaisesRegex(ValueError, "wrong resident volume sizes"):
            persistcheck.verify_stream(self.stream(), self.volume, resident=True)
        for opts in (dict(resident=True), dict(initial=b"any")):
            with self.assertRaisesRegex(ValueError, "incompatible"):
                persistcheck.verify_stream(self.stream(), self.volume, expanded=True, **opts)
        empty, end = snapshot_parts(data_lnums=())
        with self.assertRaisesRegex(ValueError, "no mapped configuration"):
            persistcheck.verify_stream(self.stream(empty, end), self.volume, expanded=True)

    def test_duplicate_leb(self):
        blocks = dict(self.blocks)
        blocks[8] = peb(ec_header(), vid_header(0, 0, body=ROOT_DATA[0]),
                        ROOT_DATA[0])
        self.assert_rejected(blocks, text="duplicate")

    def test_missing_rootfs_leb(self):
        blocks = dict(self.blocks)
        blocks[3] = FREE_PEB
        self.assert_rejected(blocks, text="incomplete rootfs")

    def test_root_volume_mismatch(self):
        blocks = dict(self.blocks)
        body = bytearray(ROOT_DATA[1])
        body[0] ^= 1
        blocks[1] = peb(ec_header(), vid_header(0, 1, body=bytes(body)), bytes(body))
        self.assert_rejected(blocks, text="does not match")

    def test_data_lnum_outside_volume(self):
        self.assert_rejected(*snapshot_parts(data_lnums=((EXPECTED_DATA, DATA_A),)),
                             text="outside the volume")

    def test_unallocated_peb_with_data(self):
        blocks = dict(self.blocks)
        blocks[8] = peb(ec_header(), b"\xff" * 64, b"\x00" * LEB)
        self.assert_rejected(blocks, text="not erased")

    def test_non_erased_after_erased_tail(self):
        blocks = dict(self.blocks)
        blocks[20] = FREE_PEB
        self.assert_rejected(blocks, end=10, text="after erased tail")
        def interrupted(parts):
            return persistcheck.verify_stream(self.stream(parts, 10), self.volume,
                                              expanded=True, interrupted=True)

        self.assertEqual(interrupted(blocks)["erased_peb"], TOTAL - 11)
        with self.assertRaisesRegex(ValueError, "incomplete rootfs"):
            interrupted({**blocks, 0: ERASED_PEB})

    def test_copied_data_crc(self):
        blocks = dict(self.blocks)
        blocks[6] = peb(ec_header(), vid_header(1, 0, copy=1, body=DATA_A,
                                                data_crc=0), DATA_A)
        self.assert_rejected(blocks, text="copied data CRC")

    def test_bad_volume_layout(self):
        self.assert_rejected(*snapshot_parts(root_size=ROOT_COUNT - 1),
                             text="rootfs volume size|incomplete")


class SnapshotFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.path = Path(cls.folder.name) / "mtd29"
        cls.candidate = candidate_raw()
        cls.volume = ubi.root_volume(cls.candidate, fresh=True)
        blocks, end = valid_snapshot()
        write_snapshot(cls.path, blocks, end)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_candidate_fixture_is_a_fresh_signed_shape(self):
        self.assertEqual(self.volume, b"".join(ROOT_DATA))
        self.assertEqual(self.path.stat().st_size, persistcheck.SIZE)

    def test_verify_snapshot(self):
        with patch.object(persistcheck.install, "candidate",
                          return_value={29: self.candidate}) as candidate:
            report = persistcheck.verify_snapshot(self.path, Path("package"))
        candidate.assert_called_once_with(Path("package"))
        self.assertEqual(report["rootfs_leb"], ROOT_COUNT)
        self.assertEqual(report["rootfs_data_leb"], EXPECTED_DATA)

    def test_detached_signature_and_root(self):
        from firmware.full import qualification
        from firmware.fullimage import load_layout

        layout = load_layout()
        path = self.path.with_name("mtd28")
        signature = b"s" * 3680
        padded = signature.ljust(layout.parts[layout.sig_index][2], b"\xff")

        def check(volume=self.volume, sig=path):
            qualification._snapshots((sig, self.path), layout, signature, volume)

        path.write_bytes(padded)
        before = self.path.stat().st_ctime_ns
        check()
        with self.assertRaisesRegex(ValueError, "does not match"):
            check(DATA_B + self.volume[LEB:])
        self.assertEqual(before, self.path.stat().st_ctime_ns)
        self.assertEqual(path.read_bytes(), padded)
        link = path.with_name("alias")
        link.symlink_to(path.name)
        with self.assertRaises(ValueError):
            check(sig=link)
        for bad in (signature, b"x" + padded[1:], padded[:-1] + b"x", padded + b"x"):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                check()

    def test_size_is_checked_before_candidate(self):
        short = Path(self.folder.name) / "short"
        short.write_bytes(b"\xff" * 1024)
        with patch.object(persistcheck.install, "candidate") as candidate:
            with self.assertRaisesRegex(ValueError, "256 MiB"):
                persistcheck.verify_snapshot(short, Path("package"))
        candidate.assert_not_called()

    def test_cli(self):
        out = io.StringIO()
        with patch.object(persistcheck.install, "candidate",
                          return_value={29: self.candidate}):
            with contextlib.redirect_stdout(out):
                status = persistcheck.main([str(self.path), "--candidate", "package"])
        self.assertEqual(status, 0)
        self.assertIn("PASS: initialized two-volume UBI snapshot", out.getvalue())
        self.assertIn("root_sha256:", out.getvalue())


if __name__ == "__main__":
    unittest.main()
