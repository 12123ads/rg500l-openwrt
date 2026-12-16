"""Offline checks. Hardware-specific tests use the original read-only capture."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from firmware import aonly
from kernel import mtk, sourcekit


class Guards(unittest.TestCase):
    def test_sources(self):
        self.assertTrue({"firmware/aonly.py", "tests/test_aonly.py"} <= set(sourcekit.TOP))

    def test_bad_ranges(self):
        data = b"abc"
        with self.assertRaises(ValueError):
            aonly.patch_payload("lk", data)
        for edits in (((0, b"x", b"y"),), ((-1, b"a", b"z"),),
                      ((3, b"c", b"z"),), ((0, b"a", b"yz"),),
                      ((1, b"bc", b"xy"), (2, b"c", b"z")),
                      ((0, b"a", b"a"),)):
            with self.subTest(edits=edits), patch.dict(aonly._PATCHES, {
                    mtk.sha(data).hex(): {"lk": edits}}), self.assertRaises(ValueError):
                aonly.patch_payload("lk", data)

    def test_detached_mirrors(self):
        source = bytearray(b"\xa5" * (1 << 20))
        offsets = [i * 262144 + 2048 for i in range(4)]
        health = dict(ecc_failures=0, corrected_bits=0, bad_blocks=0)
        for start in offsets:
            source[start:start + 16] = bytes.fromhex("00414230ffffffff0f0101000e000100")
        for attr in health:
            with self.assertRaises(ValueError):
                aonly.rehearse_counter(bytes(source), **dict(health, **{attr: 1}))
        for count in (1, 0, 5, 6):
            for start in offsets:
                source[start + 9] = count
            data = bytes(source)
            expected = tuple(i + 9 for i in offsets) if count == 1 else ()
            self.assertEqual(aonly.rehearse_counter(data, **health), (count, expected))
            self.assertEqual(source, data)
        for start in offsets:
            source[start + 9] = 1
        source[offsets[-1] + 31] ^= 1
        before = bytes(source)
        with self.assertRaisesRegex(ValueError, "mirror tails"):
            aonly.rehearse_counter(before, **health)
        self.assertEqual(source, before)
        source[offsets[-1] + 31] ^= 1
        for start in offsets:
            source[start + 9] = 7
        with self.assertRaises(ValueError):
            aonly.rehearse_counter(bytes(source), **health)
        source[offsets[-1] + 9] = 1
        with self.assertRaises(ValueError):
            aonly.rehearse_counter(bytes(source), **health)
        for start in offsets:
            source[start + 9:start + 11] = b"\x01\x00"
        with self.assertRaises(ValueError):
            aonly.rehearse_counter(bytes(source), **health)

    def test_short_and_unknown(self):
        for raw in (b"", mtk.MARK, bytes(512)):
            with self.assertRaises(ValueError):
                aonly.segments(raw, aonly._LK)
        with self.assertRaises(ValueError):
            aonly.segments(b"", ())

    def test_exclusive(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(aonly, "WORK", Path(tmp)):
            path = aonly._publish(b"abc", b"xyz")
            with self.assertRaises(ValueError):
                aonly._publish(b"abc", b"123")
            self.assertEqual(path.read_bytes(), b"xyz")
            path.unlink()
            path.symlink_to("missing")
            with self.assertRaises(ValueError):
                aonly._publish(b"abc", b"xyz")
            self.assertFalse(path.exists())
            for bad in (b"abc", b"ab", b"abcd"):
                with self.assertRaises(ValueError):
                    aonly._publish(b"abc", bad)


class VerifyBackup(unittest.TestCase):
    def test_incomplete_directory(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()) as error:
            with self.assertRaises(SystemExit) as result:
                aonly.main(["verify-backup", tmp])
            self.assertEqual(result.exception.code, 2)
            self.assertIn("unexpected backup set", error.getvalue())
            self.assertFalse(any(Path(tmp).iterdir()))

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP to the AB256 capture")
    def test_external_capture(self):
        with (patch.object(mtk, "TestSigner", side_effect=AssertionError("signing")),
              patch.object(aonly, "_publish", side_effect=AssertionError("publishing")),
              redirect_stdout(StringIO()) as output):
            aonly.main(["verify-backup", os.environ["RG_AB_BACKUP"]])
        self.assertIn("confirmed A", output.getvalue())

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP to the AB256 capture")
    def test_boot_b_damage(self):
        path = Path(os.environ["RG_AB_BACKUP"]) / "mtd40"
        raw = bytearray(aonly.upgrade.read(path, aonly.pack.BOOT_SIZE))
        raw[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "boot_b trailer"):
            aonly._verify_boot_b(raw)
        raw[-1] ^= 1
        raw[2048] ^= 1
        with self.assertRaisesRegex(ValueError, "unexpected boot_b"):
            aonly._verify_boot_b(raw)


@unittest.skipUnless(aonly._BEFORE.is_dir(), "needs the single RG500L capture")
class Capture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = aonly._capture()
        cls.records = aonly.segments(cls.raw, aonly._LK)
        cls.image = b"".join(b"".join(record) for record in cls.records)

    def test_order_truncation_and_tampering(self):
        header, data, pair = self.records[0]
        start = len(header) + len(data)
        second = start + 512 + mtk.align(mtk.u32(pair, 4))
        first_end = start + len(pair)
        last_pair = self.records[-1][2]
        last_flag = len(self.image)-len(last_pair)+512+mtk.align(mtk.u32(last_pair, 4))+64
        for offset in (8, 52, 512, second+64, first_end-16, last_flag):
            damaged = bytearray(self.image)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises((ValueError, InvalidSignature)):
                aonly.segments(bytes(damaged), aonly._LK)
        for raw in (self.image[:start-1], self.image[:second+511], self.image[:-1],
                    self.image + b"\0", self.image * 2,
                    self.image[first_end:] + self.image[:first_end]):
            with self.assertRaises(ValueError):
                aonly.segments(raw, aonly._LK)
        with self.assertRaisesRegex(ValueError, "segment ordering"):
            mtk.check_pair(pair, data, header)
        with self.assertRaisesRegex(ValueError, "segment ordering"):
            mtk.certificates(last_pair, last=False)

    def test_native_selector(self):
        data = self.records[0][1]
        with self.assertRaises(ValueError):
            aonly.patch_payload("aee_lk", data)
        patched = aonly.patch_payload("lk", data)
        self.assertEqual(patched, data[:0xc262] + b"\0" + data[0xc263:])
        # Thumb MOVS, two priority loads, ADD PC, CMP, IT LO, MOVLO, indexed LDR.
        self.assertEqual(patched[0xc256:0xc268],
                         bytes.fromhex("0023 217a 227b 7844 9142 38bf 0023 50f82300"))
        table = 0xc260 + mtk.u32(patched, 0xc410)
        for a, b in ((15, 14), (14, 15), (15, 0)):
            index = patched[0xc262 if a < b else 0xc256]
            ptr = mtk.u32(patched, table + 4*index) - 0x84000000
            self.assertEqual(patched[ptr:ptr+3], b"_a\0")

    def test_real_build(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(aonly, "WORK", Path(tmp)):
            image = aonly.build().read_bytes()
        records = aonly.segments(image, aonly._LK)
        self.assertEqual(records[1:], self.records[1:])
        self.assertEqual(records[0][0], self.records[0][0])
        self.assertNotEqual(records[0][1], self.records[0][1])
        for offset in (512, sum(map(len, records[0]))-16):
            damaged = bytearray(image)
            damaged[offset] ^= 1
            with self.assertRaises((ValueError, InvalidSignature)):
                aonly.segments(bytes(damaged), aonly._LK)
