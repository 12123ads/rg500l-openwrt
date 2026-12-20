import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import fullimage
from firmware.full import qualification as q


class Qualification(unittest.TestCase):
    def test_factory_rejects_mixed_images_and_replaced_list(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            pmt = base / "pmt"
            pmt.write_bytes(bytes(2 * q.ubi.PEB))
            names = ("lk-verified.img", "boot-verified.img", "root_ro.sig",
                     "root.squashfs", "modem-verified.img", "dsp-verified.bin")
            for name in names:
                (base / name).write_bytes(name.encode())
            sums = base / "SHA256SUMS"

            def manifest():
                return "".join(f"{fullimage.sha((base / n).read_bytes())}  {n}\n" for n in names)

            sums.write_text(manifest())
            argv = ["factory", "--factory", folder, "--pmt", str(pmt)]
            with patch.object(q.spflash, "verify_factory"), \
                    patch.object(q.trial, "PMT", fullimage.sha(pmt.read_bytes())), \
                    patch.object(q, "AB256_SUMS", fullimage.sha(sums.read_bytes())):
                self.assertEqual(q.main(argv), 0)
                pmt.write_bytes(b"short")
                self.assertEqual(q.main(argv), 1)
                pmt.write_bytes(bytes(2 * q.ubi.PEB))
                with patch.object(q, "BACKUP_280_PMT", q.trial.PMT):
                    self.assertEqual(q.main(argv), 1)
                for name in names:
                    with self.subTest(name=name):
                        (base / name).write_bytes(b"other")
                        self.assertEqual(q.main(argv), 1)
                        (base / name).write_bytes(name.encode())
                (base / "root_ro.sig").write_bytes(b"other")
                sums.write_text(manifest())
                self.assertEqual(q.main(argv), 1)

    @unittest.skipUnless(os.environ.get("FACTORY") and os.environ.get("PMT"),
                         "set FACTORY and PMT to the matching AB256 inputs")
    def test_ab256_inputs(self):
        factory = Path(os.environ["FACTORY"]).absolute()
        pmt = Path(os.environ["PMT"]).absolute()
        self.assertEqual(q.main(["factory", "--factory", str(factory), "--pmt", str(pmt)]), 0)
