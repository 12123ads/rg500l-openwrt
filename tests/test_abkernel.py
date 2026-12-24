"""The signed slot DT binds the release root and the exact writable physical partitions."""
import hashlib
from pathlib import Path
from unittest.mock import patch
import subprocess
import tempfile
import unittest

from firmware import WORK, image, mtdpolicy, ubi


class BootProfiles(unittest.TestCase):
    def test_invalid(self):
        for slot in ("", "A", "ab-a", None, 1, "b\n"):
            with self.assertRaises(ValueError):
                mtdpolicy.release_policy(slot, serial=12)
        for length in (23 * ubi.LEB, 24 * ubi.LEB + 1, 33 * ubi.LEB):
            with self.assertRaises(ValueError):
                image.release_tree("a" * 64, bytes(length), "a", serial=12, batch="b" * 32, preinit="c" * 64)

    def test_trees(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            dt = Path(name) / "board.dtb"
            board = Path(name) / "extended.dts"
            board.write_text(f'/include/ "{image.BOARD}"\n'
                             '&{/ethernet@15100000} { test,native-port = "retained"; };\n')
            self.enterContext(patch.object(image, "BOARD", board))

            def prop(option, *args):
                return subprocess.check_output(["fdtget", option, dt, *args], text=True).splitlines()
            for slot, count, writable in (("a", 24, {3, 29, 12, 13, *range(30, 43), 44}),
                                          ("b", 32, {3, 42, 10, 11, *range(17, 30), 43})):
                volume = bytes(count * ubi.LEB)
                dt.write_bytes(image.release_tree("a" * 64, volume, slot, serial=12, batch="b" * 32,
                                                  preinit="c" * 64))
                self.assertEqual(prop("-ts", "/chosen", "rg500l,release"), ["12", "b" * 32, slot, ""])
                for key, value in (("kernel-sha256", "a" * 64), ("preinit-sha256", "c" * 64),
                                   ("root-sha256", hashlib.sha256(volume).hexdigest()),
                                   ("action", "ab-" + slot), ("root-lebs", str(count)),
                                   ("data-lebs", str(940 - count))):
                    self.assertEqual(prop("-ts", "/chosen", "rg500l," + key), [value])
                self.assertIn("rg500l,ppe-forward", prop("-p", "/ethernet@15100000"))
                self.assertEqual(prop("-ts", "/ethernet@15100000", "test,native-port"), ["retained"])
                expected = {mtdpolicy.geometry()[i][0] for i in writable}
                nodes = prop("-l", image.PARTITIONS_PATH)
                self.assertEqual(len(nodes), 50)
                actual = set()
                for child in nodes:
                    path = image.PARTITIONS_PATH + "/" + child
                    if "read-only" not in prop("-p", path):
                        actual.update(prop("-ts", path, "label"))
                self.assertEqual(actual, expected)
