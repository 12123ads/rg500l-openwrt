"""Safety and acceptance checks for the simulated upgrade, without a real MTD."""
from dataclasses import replace
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, ubi, upgrade
from firmware.full import build
from firmware.sim import full


class Simulation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_guard(self):
        for profile, reason in (("aonly", "isolated"), ("other", "invalid"),
                                ("sim", "isolated")):
            with self.subTest(profile=profile), patch.dict(os.environ, RG_FULL_PROFILE=profile):
                with self.assertRaisesRegex(ValueError, reason):
                    build.guard()

    def test_virtual_boot(self):
        public, secret = self.folder / "public", self.folder / "secret"
        full.fullimage.run("usign", "-G", "-p", public, "-s", secret)
        ref = b"root".ljust(ubi.LEB, b"\xff")
        image = full.Release(b"old-kernel", b"", ref, upgrade.sign(ref, secret))
        state = self.folder / "flash"
        sentinel = b"guard".ljust(ubi.PEB, b"\xff")
        with state.open("wb") as stream:
            stream.seek(ubi.ROOT_LIMIT)
            stream.write(image.signature)
            stream.seek(full.LAYOUT.parts[2][1])
            stream.write(image.boot)
            stream.seek(full.REF - ubi.PEB)
            stream.write(sentinel + ref)

        def select(expected):
            return full.select_kernel(state, expected, ref, sentinel, public, fresh=True)

        self.assertEqual(select(image).read_bytes(), image.boot)
        for candidate in (replace(image, boot=b"new-kernel"), replace(image, signature=b"bad"),
                          replace(image, volume=b"mismatch")):
            with self.assertRaises(ValueError):
                select(candidate)
        with state.open("r+b") as stream:
            stream.seek(full.REF - 1)
            stream.write(b"!")
        with self.assertRaisesRegex(ValueError, "sentinel"):
            select(image)

    def test_reboot_evidence(self):
        log = self.folder / "console"
        start = b"RG-FULL verified logical root\nmount_root: switching to ubifs overlay\n"
        log.write_bytes(start + b"\n".join(full.STAGES))
        full.verify_log(log, True)
        for invalid in (full.STAGES[:-1], full.STAGES[::-1], full.STAGES + full.STAGES,
                        full.STAGES + (b"RG-FULL STOP boot",)):
            log.write_bytes(start + b"\n".join(invalid))
            with self.assertRaises(ValueError):
                full.verify_log(log, True)

    def test_loopback_only(self):
        command, _, ssh, https = full.guest_command(self.folder / "Image", self.folder / "flash",
                                                   self.folder / "initrd", "192.168.78.9")
        net = command[command.index("-netdev") + 1]
        self.assertIn(",restrict=on,", net)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{ssh}-192.168.78.9:22", net)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{https}-192.168.78.9:443", net)
        args = command[command.index("-append") + 1].split()
        self.assertEqual([s for s in args if s.startswith("rgtest=")], ["rgtest=full"])
        self.assertIn("nandsim.parts=1024,4,128", args)
        self.assertIn("-no-reboot", command)
        self.assertNotIn("-virtfs", command)
