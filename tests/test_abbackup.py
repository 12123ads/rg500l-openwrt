"""Offline checks. Hardware-specific tests use the original read-only capture."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from firmware import abbackup
from kernel import mtk


class Guards(unittest.TestCase):
    def test_detached_mirrors(self):
        source = bytearray(b"\xa5" * (1 << 20))
        offsets = [i * 262144 + 2048 for i in range(4)]
        for retry in range(7):
            control = f"0f{retry:02x}01000e000100"
            for start in offsets:
                source[start:start + 16] = bytes.fromhex("00414230ffffffff" + control)
            self.assertEqual(abbackup._control(source), control)
        source[offsets[-1] + 31] ^= 1
        before = bytes(source)
        with self.assertRaisesRegex(ValueError, "mirror tails"):
            abbackup._control(before)
        self.assertEqual(source, before)
        source[offsets[-1] + 31] ^= 1
        for start in offsets:
            source[start + 9] = 7
        with self.assertRaises(ValueError):
            abbackup._control(bytes(source))
        source[offsets[-1] + 9] = 1
        with self.assertRaises(ValueError):
            abbackup._control(bytes(source))
        for start in offsets:
            source[start + 9:start + 11] = b"\x01\x00"
        with self.assertRaises(ValueError):
            abbackup._control(bytes(source))
        for start in offsets:
            source[start + 8:start + 16] = bytes.fromhex("0e0001000f000100")
        with self.assertRaisesRegex(ValueError, "expected confirmed A"):
            abbackup._control(source)

    def test_short_and_unknown(self):
        for raw in (b"", mtk.MARK, bytes(512)):
            with self.assertRaises(ValueError):
                abbackup.segments(raw, abbackup._LK)
        with self.assertRaises(ValueError):
            abbackup.segments(b"", ())


class VerifyBackup(unittest.TestCase):
    def test_incomplete_directory(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()) as error:
            with self.assertRaises(SystemExit) as result:
                abbackup.main([tmp])
            self.assertEqual(result.exception.code, 2)
            self.assertIn("unexpected backup set", error.getvalue())
            self.assertFalse(any(Path(tmp).iterdir()))

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP to the AB256 capture")
    def test_external_capture(self):
        with (patch.object(mtk, "TestSigner", side_effect=AssertionError("signing")),
              redirect_stdout(StringIO()) as output):
            abbackup.main([os.environ["RG_AB_BACKUP"]])
        self.assertIn("confirmed A", output.getvalue())

    @unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP to the AB256 capture")
    def test_boot_b_damage(self):
        path = Path(os.environ["RG_AB_BACKUP"]) / "mtd40"
        raw = bytearray(abbackup.upgrade.read(path, abbackup.pack.BOOT_SIZE))
        raw[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "boot_b trailer"):
            abbackup._verify_boot_b(raw)
        raw[-1] ^= 1
        raw[2048] ^= 1
        with self.assertRaisesRegex(ValueError, "unexpected boot_b"):
            abbackup._verify_boot_b(raw)


@unittest.skipUnless(os.environ.get("RG_AB_BACKUP"), "set RG_AB_BACKUP to the AB256 capture")
class Capture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = Path(os.environ["RG_AB_BACKUP"]).absolute()
        cls.raw = abbackup.upgrade.read(directory / "mtd25", abbackup.mtdpolicy.geometry()[25][2])
        cls.records = abbackup.segments(cls.raw, abbackup._LK)
        cls.image = b"".join(b"".join(record) for record in cls.records)

    def test_signed_medmcu(self):
        root = Path(os.environ["RG_AB_BACKUP"]).absolute()
        raw = abbackup.upgrade.read(root / "mtd35", 1 << 20)
        sizes = (0x16010, 0x1878, 0x1000, 0x1294, 0x1000, 0xfa8, 0x1000)
        self.assertEqual(abbackup.verify_medmcu(raw[:0x23e60]), sizes)
        blocks = abbackup.segments(raw, abbackup._MED)
        # Corruption of each component and each cert pair, including
        # data padding, must fail before identity can be reported.
        pos = 0
        for header, payload, certs in blocks:
            pos += len(header)
            for off in (pos - 504, pos + len(payload) - 1, pos + len(payload) + 540):
                with self.subTest(offset=off), self.assertRaises((InvalidSignature, ValueError)):
                    abbackup.verify_medmcu(raw[:off] + bytes([raw[off] ^ 1]) + raw[off+1:])
            pos += len(payload) + len(certs)
        for wrong in (raw[:-1], raw[:-1] + b"\0", raw[:pos-16],
                      b"".join(b"".join(block) for block in reversed(blocks))):
            with self.assertRaises(ValueError):
                abbackup.verify_medmcu(wrong)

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
                abbackup.segments(bytes(damaged), abbackup._LK)
        for raw in (self.image[:start-1], self.image[:second+511], self.image[:-1],
                    self.image + b"\0", self.image * 2,
                    self.image[first_end:] + self.image[:first_end]):
            with self.assertRaises(ValueError):
                abbackup.segments(raw, abbackup._LK)
        with self.assertRaisesRegex(ValueError, "segment ordering"):
            mtk.check_pair(pair, data, header)
        with self.assertRaisesRegex(ValueError, "segment ordering"):
            mtk.certificates(last_pair, last=False)
