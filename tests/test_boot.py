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

from kernel import fetch, mtk, pack, sourcekit, trial


class Inputs(unittest.TestCase):
    def test_locked_inputs(self):
        pins = fetch.entries()
        self.assertIn("linux-6.18.67.tar.xz", pins)
        self.assertEqual(sum(name.endswith(".apk") for name in pins), 28)
        self.assertEqual(sum(name.endswith("packages.adb") for name in pins), 2)
        self.assertEqual(len(pins), 33)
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

    def test_sources(self):
        names = set(sourcekit.manifest())
        required = {
            "firmware/abrelease.py", "firmware/abdiff.py", "firmware/nand/abmanifest.c",
            "firmware/nand/abmanifest.h", "tests/test_abrelease.py", "tests/test_abdiff.py",
            "tests/test_abmanifest.py",
            "firmware/COMPARISON.md", "firmware/EL2_FAILURE.md",
            "tests/test_dpmaif_tx.py", "tests/test_dpmaif_queues.py",
            "firmware/luci_root.py", "tests/test_luci_root.py",
            "firmware/packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/link.js",
            "firmware/abbackup.py", "firmware/dual.py", "firmware/MODEL.md", "firmware/model.pub",
            "firmware/full/early.py", "firmware/full/inputs.py", "firmware/full/install.py",
            "firmware/full/qualification.py", "firmware/full/runtime.py", "firmware/full/spflash.py",
            "firmware/fullimage.py", "firmware/nand/persistboot-model.patch",
            "firmware/sim/expanded.py", "firmware/sim/fullinit.c", "firmware/persistcheck.py",
            "firmware/target/procd-download.patch",
            "tests/preloader.S", "tests/test_preloader.py", "tests/test_download.py",
            "tests/test_abbackup.py", "tests/test_qualification.py", "tests/test_persistcheck.py",
            "tests/test_fullearly.py", "tests/test_fullinit.py", "tests/test_fullimage.py",
            "tests/test_fullinputs.py", "tests/test_fullspflash.py", "tests/test_model_runtime.py",
            "Makefile", "README.md", "ROADMAP.md",
            "kernel/device", "kernel/inputs.sha256", "kernel/rg500l.dts",
            "kernel/ab256.dtsi", "kernel/mtk.py", "kernel/trial.py",
            "firmware/README.md", "firmware/prepare.py", "firmware/board.sh", "firmware/config",
            "firmware/resident.py", "firmware/nand/01_rg500l_resident",
            "firmware/residentupgrade.py", "tests/test_residentupgrade.py",
            "firmware/returnb.py", "firmware/nand/returnb.c",
            "tests/test_returnb.py", "tests/test_returnb_host.py",
            "firmware/packages/rg500l-modem/Makefile",
            "firmware/packages/luci-app-rg500l/Makefile",
            "firmware/packages/luci-app-rg500l/files/usr/share/luci/menu.d/luci-app-rg500l.json",
            "firmware/packages/luci-app-rg500l/files/usr/share/rpcd/acl.d/rg500l-upgrade.json",
            "firmware/packages/luci-app-rg500l/files/www/luci-static/resources/view/rg500l/upgrade.js",
        }
        self.assertFalse(required - names)
        local = ("private/", "work/", "dist/", ".tools/")
        self.assertFalse({name for name in names if name.startswith(local)})
        excluded = {".git", "node_modules", "htdocs", ".npm-fwa-temp", "admin.pass", "admin",
                    "private", ".npmrc", "39Wrt-SoftwarePackage", "workspaces"}
        for name in names:
            path = Path(name)
            self.assertFalse(path.is_absolute() or ".." in path.parts or excluded.intersection(path.parts), name)
            self.assertFalse(name.startswith("firmware/webui/"), name)
        self.assertTrue({"firmware/panel.py", "tests/test_panel.py"}.isdisjoint(names))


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
            for index, expected in trial.GEOMETRY.items():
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
                pack.verify(raw)

    @unittest.skipUnless(pack.BOOT.is_file(), "needs locally signed diagnostic boot")
    def test_local_image_and_tampering(self):
        boot = pack.BOOT.read_bytes()
        self.assertEqual(pack.verify(boot), (pack.OUT / "Image").read_bytes())
        for offset in (12, 3072, len(boot) - 20):
            damaged = bytearray(boot)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises((ValueError, InvalidSignature)):
                pack.verify(bytes(damaged))
