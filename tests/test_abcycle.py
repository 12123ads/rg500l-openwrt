"""Offline host checks for the persistent AB256 lab."""
import os
from pathlib import Path
import struct
import tempfile
import unittest

from firmware import WORK, check, mtdpolicy, ubi
from firmware.sim import abpreloader, abcycle as lab


class CycleHost(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_loader(self):
        program = Path(os.environ.get("RG_PRELOADER", WORK / "log/ab-plan-k6z2Vks8/gfh"))
        if not program.is_file():
            self.skipTest("authenticated preloader unavailable")
        records = abpreloader.preloader(self.folder, program)
        for slot, (_, pending, attempt, rollback, confirmed) in zip("ab", records, strict=True):
            peer = "b" if slot == "a" else "a"
            self.assertEqual(lab.decide(self.folder, pending), (slot, attempt))
            self.assertEqual(lab.decide(self.folder, attempt), (peer, rollback))
            selected, value = lab.decide(self.folder, confirmed)
            self.assertEqual(selected, slot)
            self.assertEqual(value[4*"ab".index(slot)+1], 1)

    def test_invalid_control(self):
        for raw in ("0f0701000e000100", "0f0001000f000100", "0f0001000e000101",
                    "0f0001000e000200", "0f000100"):
            with self.assertRaises(ValueError):
                lab.decide(self.folder, bytes.fromhex(raw))

    def test_control_interruption(self):
        path = self.folder / "flash"
        start = mtdpolicy.geometry()[3][1] // lab.PAGE
        pending = bytes.fromhex("0f0300000e000100")
        token = "ab-offline"
        stride = 4352
        bitmap = bytearray(lab.PAGES // 8)
        with path.open("xb") as f:
            f.truncate(lab.SIZE)
            for i in range(4):
                page = start + i*64
                bitmap[page//8] |= 1 << (page % 8)
                f.seek(page*stride + 2048)
                f.write(b"\0AB0" + b"\xff"*4 + (pending if i < 2 else pending[::-1])
                        + b"\xff"*16)
            f.seek(lab.META)
            f.write(token.encode() + b"\0")
            f.seek(lab.META+64)
            f.write(struct.pack("<4I", lab.PAGE, 64, lab.PAGES, stride))
            f.seek(lab.META+4096)
            f.write(bitmap)
        medium = lab.Medium(path, token)
        self.assertEqual(lab.records(medium), [pending]*2 + [pending[::-1]]*2)
        with self.assertRaises(ValueError):
            medium.control()
        part = lab.Partition(medium, "b")
        self.assertEqual(part.read(ubi.PEB), b"\xff"*ubi.PEB)
        with self.assertRaises(ValueError):
            part.read(ubi.ROOT_LIMIT)

    def test_qemu_lan_subnet(self):
        cmd, _, ssh, https = check.qemu_command(Path("Image"), lan_ip="192.168.78.1")
        netdev = cmd[cmd.index("-netdev") + 1]
        self.assertIn("net=192.168.78.0/24", netdev)
        self.assertIn("host=192.168.78.2", netdev)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{ssh}-192.168.78.1:22", netdev)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{https}-192.168.78.1:443", netdev)
