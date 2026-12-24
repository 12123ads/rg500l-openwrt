"""Offline checks of the single kernel build, its board and its signing envelope."""
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidSignature

from firmware import image
from kernel import fetch, mtk, pack


class Inputs(unittest.TestCase):
    def test_locked_inputs(self):
        pins = fetch.entries()
        self.assertIn("linux-6.18.67.tar.xz", pins)
        for name in pins:
            self.assertTrue(fetch.url(name).startswith("https://"))

    def test_no_overwrite_on_cache_mismatch(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(fetch, "WORK", Path(folder)):
            path = fetch.WORK / next(iter(fetch.entries()))
            path.write_bytes(b"unexpected")
            with patch.object(fetch.subprocess, "run") as curl, self.assertRaises(ValueError):
                fetch.prepare()
            curl.assert_not_called()
            self.assertEqual(path.read_bytes(), b"unexpected")


class Board(unittest.TestCase):
    def test_ab256(self):
        with tempfile.TemporaryDirectory() as folder:
            dtb = Path(folder) / "board.dtb"
            dtb.write_bytes(pack.device_tree())

            def get(*args):
                return subprocess.check_output(["fdtget", *args], text=True).split()

            parts = "/nfi@11005000/nand@0/partitions"
            nodes = [parts + "/" + n for n in get("-l", dtb, parts)]
            self.assertEqual(len(nodes), 50)
            # One fdtget invocation per property, in MTD order.
            def values(prop):
                return get(dtb, *(arg for node in nodes for arg in (node, prop)))
            labels = values("label")
            reg = list(map(int, values("reg")))
            self.assertEqual(len(set(labels)), 50)
            self.assertEqual(len(reg), 100)
            self.assertEqual(values("read-only"), [])
            # Canonical AB256 map including the reserved tail beyond user_data.
            layout = {name: reg[2*i:2*i+2] for i, name in enumerate(labels)}
            digest = hashlib.sha256(json.dumps(layout, indent=2).encode()).hexdigest()
            self.assertEqual(digest, "f6f2344b64485795eb303a0dea469686edcdff4aed5e61ae100434918601cf7f")
            from firmware import mtdpolicy
            for index, expected in enumerate(mtdpolicy.geometry()):
                self.assertEqual((labels[index], *reg[2*index:2*index+2]), expected)
            self.assertEqual(get("-l", dtb, "/ethernet@15100000/mdio-bus"),
                             ["eth-phy@1", "eth-phy@3"])

    def test_android_boot_v2(self):
        kernel = b"K" * 2049
        dtb = pack.device_tree()
        header, payload = pack.unsigned(kernel, dtb)
        self.assertEqual(len(header), 2048)
        self.assertEqual(header[:8], b"ANDROID!")
        self.assertEqual(struct.unpack_from("<II", header, 8), (2049, 0x40080000))
        self.assertEqual(struct.unpack_from("<III", header, 32), (0x42f00000, 2048, 2))
        self.assertEqual(struct.unpack_from("<IIQ", header, 1644), (1660, len(dtb) + 64, 0x41f00000))
        self.assertEqual(payload[:4096], kernel.ljust(4096, b"\0"))
        self.assertEqual(mtk.boot_tree(header + payload), dtb)
        table = payload[4096:4096 + len(dtb) + 64]
        sections = kernel + struct.pack("<4I", len(kernel), 0, 0, 0) + table + struct.pack("<I", len(table))
        self.assertEqual(hashlib.sha1(sections, usedforsecurity=False).digest(), header[576:596])

    def test_android_boot_v2_kernel_addr(self):
        kernel = b"K" * 2049
        dtb = pack.device_tree()
        default, default_payload = pack.unsigned(kernel, dtb)
        header, payload = pack.unsigned(kernel, dtb, kernel_addr=0x40200000)
        self.assertEqual(struct.unpack_from("<I", default, 12), (0x40080000,))
        self.assertEqual(struct.unpack_from("<I", header, 12), (0x40200000,))
        self.assertEqual(header[:12], default[:12])
        self.assertEqual(header[16:], default[16:])
        self.assertEqual(payload, default_payload)
        with self.assertRaises(ValueError):
            pack.unsigned(kernel, dtb, kernel_addr=1 << 32)

    def test_reject_bad_headers(self):
        for raw in (b"", bytes(4096), bytes(pack.BOOT_SIZE)):
            with self.assertRaises(ValueError):
                image.validated(raw, pack.device_tree())

    def test_local_image_and_tampering(self):
        kernel = (image.kernel_dir() / "Image").read_bytes()
        tree = image.device_tree()
        boot = image.sign(kernel, tree)
        self.assertEqual(image.validated(boot, tree), kernel)
        for offset in (12, 3072, len(boot)-20):
            damaged = bytearray(boot)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises((ValueError, InvalidSignature)):
                image.validated(bytes(damaged), tree)
