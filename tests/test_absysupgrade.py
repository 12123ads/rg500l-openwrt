"""Exercise the actual fwtool container round trip, not inner signature verification."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, absysupgrade as standard, upgrade


class Container(unittest.TestCase):
    def test_roundtrip_and_truncation(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            root = Path(name)
            inner = b'inner archive verified separately by the release verifier\n'
            source, output = root / 'release.ota', root / 'sysupgrade.bin'
            source.write_bytes(inner)
            standard.wrap(source, output)
            self.assertEqual(standard.verify(output), inner)
            with self.assertRaises(ValueError):
                standard.verify_container(output.read_bytes()[:-1])

    def test_device_metadata_without_revision_lock(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            root = Path(name)
            info, output = root / 'metadata', root / 'image'
            record = standard.metadata('future-revision')
            for supported, accepted in (([standard.DEVICE], True), (['another,board'], False)):
                record['supported_devices'] = supported
                output.write_bytes(standard.container(b'payload'))
                info.write_text(json.dumps(record))
                subprocess.run([upgrade.HOST / 'fwtool', '-I', info, output], check=True)
                if accepted:
                    self.assertEqual(standard.verify(output), b'payload')
                else:
                    with self.assertRaises(ValueError):
                        standard.verify(output)
