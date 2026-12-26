"""Verify an existing signed OTA without its old build tree or compiler recipe."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, abbuild, abrelease, disk, image


@unittest.skipUnless(all(os.getenv(key) for key in
    ("RG_VERIFY_OTA", "RG_VERIFY_PUBLIC", "RG_VERIFY_PIN", "RG_AB_BACKUP")),
    "requires an existing signed OTA and same-unit backup")
class HistoricalRelease(unittest.TestCase):
    def test_verify_after_replacing_current_build_tree(self):
        previous = None
        if os.getenv("RG_VERIFY_PREVIOUS"):
            previous = (os.environ["RG_VERIFY_PREVIOUS"], os.environ["RG_VERIFY_PREVIOUS_PIN"])
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            replacement = Path(name)
            # Reproduce a different branch's installed identity script.
            identity = replacement / "root/etc/init.d/rg-identity"
            identity.parent.mkdir(parents=True)
            identity.write_text("new branch identity script\n")
            with patch.object(disk, "TARGET_ROOT", replacement / "root"), \
                 patch.object(image, "BOARD", replacement / "missing-board.dts"), \
                 patch.object(abbuild, "release_initramfs",
                              side_effect=AssertionError("historical PID1 must not be rebuilt")):
                data, candidates = abrelease.verify(
                    Path(os.environ["RG_VERIFY_OTA"]), Path(os.environ["RG_VERIFY_PUBLIC"]),
                    os.environ["RG_VERIFY_PIN"], Path(os.environ["RG_AB_BACKUP"]), previous=previous)
            self.assertEqual([c.bundle.slot for c in candidates], ["a", "b"])
            self.assertEqual([c.kernel for c in candidates],
                             [data["slots"][slot]["kernel"] for slot in "ab"])
