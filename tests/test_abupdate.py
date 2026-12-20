"""AB256 lab envelope and fail-closed target selection. No real flash access."""
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, abupdate, mtdpolicy, upgrade
from firmware.sim.ab import PEBS, config


class ABLayout(unittest.TestCase):
    def test_geometry(self):
        parts = mtdpolicy.geometry()
        self.assertEqual(sum(PEBS), 4096)
        for sim, physical in [(3, 3), (5, 27), (6, 28), (7, 29),
                              (9, 40), (10, 41), (11, 42)]:
            self.assertEqual((sum(PEBS[:sim]) << 18, PEBS[sim] << 18), parts[physical][1:])

    def test_config(self):
        WORK.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            bundle = config(Path(name))
            self.assertEqual(set(bundle), {"etc/config/network", "etc/config/system"})

    def test_manifest(self):
        for slot, indices in (("a", [29, 28, 27]), ("b", [42, 41, 40])):
            bundle = abupdate.Bundle(slot, b"root", b"sig", b"boot")
            record = json.loads(bundle.manifest())
            self.assertEqual(record["slot"], slot)
            self.assertEqual([item["mtd"] for item in record["images"]], indices)
            with self.assertRaises(ValueError):
                bundle.validate()
        with self.assertRaises(ValueError):
            abupdate.Bundle("x", b"x", b"s", b"b").manifest()


@unittest.skipUnless(upgrade.USIGN.is_file(), "requires staged OpenWrt usign")
class OuterSignature(unittest.TestCase):
    def setUp(self):
        WORK.mkdir(exist_ok=True, parents=True)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.key = self.tmp / "lab.key"
        self.pub = self.tmp / "lab.pub"
        self.other = self.tmp / "other.pub"
        for key, pub in ((self.key, self.pub), (self.tmp / "other.key", self.other)):
            subprocess.run([upgrade.USIGN, "-G", "-s", key, "-p", pub], check=True)
        self.candidate = abupdate.Bundle("a", b"root", b"r" * 3680, b"boot")

    def test_signature_does_not_replace_internal_checks(self):
        with patch.object(abupdate.Bundle, "validate"):
            packet = self.candidate.sign(self.key)
        with self.assertRaisesRegex(ValueError, "invalid UBI length"):
            abupdate.verify(packet, self.pub, "b")

    def test_active_wrong_key_payload_and_trailer(self):
        with patch.object(abupdate.Bundle, "validate") as validate:
            packet = self.candidate.sign(self.key)
            self.assertEqual(abupdate.verify(packet, self.pub, "b"), self.candidate)
            validate.reset_mock()
            dirty = bytearray(packet)
            dirty[-1536] ^= 1
            for raw, pub, active in [(packet, self.pub, "a"), (packet, self.other, "b"),
                                     (packet, self.pub, ""), (bytes(dirty), self.pub, "b"),
                                     (packet[:-1], self.pub, "b"), (packet+b"x", self.pub, "b")]:
                with self.assertRaises(ValueError):
                    abupdate.verify(raw, pub, active)
            validate.assert_not_called()

    def test_resigned_slot_relabel_rejected(self):
        message = self.candidate.manifest().replace(b'"slot":"a"', b'"slot":"b"')
        stream = io.BytesIO()
        upgrade.write_member(stream, "manifest.json", message)
        upgrade.write_member(stream, "manifest.sig", upgrade.sign(message, self.key))
        for name, data in zip(abupdate.NAMES, self.candidate.parts()):
            upgrade.write_member(stream, name, data)
        with self.assertRaisesRegex(ValueError, "wrong inactive slot"):
            abupdate.verify(stream.getvalue()+bytes(1024), self.pub, "a")
