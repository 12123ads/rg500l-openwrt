"""Offline resident A device tree checks. No device access."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, dual, ubi, ubiprobe
from firmware.full import early


class Early(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.volume = b"v" * (24 * ubi.LEB)
        self.policy = dual.policy()

    def test_resident_model_selector_and_write_boundary(self):
        dtb = self.tmp / "resident.dtb"
        dtb.write_bytes(early.resident_tree("b" * 64, self.volume, self.policy))

        def props(path):
            return subprocess.check_output(["fdtget", "-p", dtb, path], text=True).split()

        def get(path, key):
            return subprocess.check_output(["fdtget", "-t", "s", dtb, path, key], text=True).strip()

        self.assertEqual([p for p in props(ubiprobe.NAND) if p.startswith("rg500l,")],
                         ["rg500l,resident"])
        self.assertEqual(get("/", "compatible").split()[0], "cyber,rg500l-eu-aa")
        self.assertNotIn("ubi.", get("/chosen", "bootargs"))
        for prop, value in (("action", "resident"), ("kernel-sha256", "b" * 64),
                            ("root-sha256", hashlib.sha256(self.volume).hexdigest()),
                            ("root-lebs", "24"), ("data-lebs", "916")):
            self.assertEqual(get("/chosen", "rg500l," + prop), value)
        self.assertEqual([name for name, addr, _, _ in self.policy
                          if "read-only" not in props(f"{ubiprobe.PARTITIONS}/partition@{addr:x}")],
                         ["misc", "rootfs_a"])
        self.assertEqual(get("/usb@11201000", "maximum-speed"), "high-speed")
        self.assertEqual(get("/pcie@11280000", "status"), "disabled")
        self.assertEqual(subprocess.check_output(
            ["fdtget", "-t", "x", dtb, "/gpio-keys/button1", "linux,code"], text=True).strip(), "211")

    def test_wrong_policy_or_identity(self):
        for index in (3, 25, 27, 28, 29, 42):
            policy = dual.policy()
            policy[index][3] = not policy[index][3]
            with self.assertRaises(ValueError):
                early.resident_tree("b" * 64, self.volume, policy)
        for key, volume in (("A" * 64, self.volume), ("a" * 64, self.volume[:-1])):
            with self.assertRaises(ValueError):
                early.resident_tree(key, volume, self.policy)
