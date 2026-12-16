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
            "firmware/COMPARISON.md", "firmware/panel.py", "tests/test_panel.py",
            "firmware/webui/index.html", "firmware/webui/panel.ut", "firmware/webui/LICENSE",
            "firmware/webui/package-lock.json", "firmware/webui/src/main.ts",
            "firmware/webui/tests/overview.test.mjs",
            "firmware/packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/link.js",
            "firmware/MODEL.md", "firmware/model.pub", "firmware/full/assemble.py",
            "firmware/full/cache.py", "firmware/full/model.py", "firmware/full/modelbase.py",
            "firmware/full/runtime.py", "firmware/sim/model.py",
            "tests/test_model_build.py", "tests/test_model_runtime.py", "tests/test_modelsim.py",
            "firmware/full/build.py",
            "firmware/full/config.sh",
            "firmware/full/early.py",
            "firmware/full/inputs.py",
            "firmware/full/install.py",
            "firmware/full/lkverify.h",
            "firmware/full/luci.patch",
            "firmware/full/platform.sh",
            "firmware/full/preinit.patch",
            "firmware/full/procd-failure.patch",
            "firmware/full/production.py",
            "firmware/full/rg-full-restore",
            "firmware/full/rgfull.c",
            "firmware/full/rgfull.h",
            "firmware/full/spflash.py",
            "firmware/full/stage2.patch",
            "firmware/full/sysupgrade.patch",
            "firmware/full/verify.c",
            "firmware/full/write.c",
            "firmware/fullimage.py",
            "firmware/nand/aonlyboot.h",
            "firmware/nand/mt6880-aonly.patch",
            "firmware/nand/persistboot-aonly.patch",
            "firmware/sim/full.py",
            "firmware/sim/fullguest.py",
            "firmware/sim/fullinit.c",
            "firmware/sim/fullweb.py",
            "firmware/target/procd-download.patch",
            "tests/fullguard.c",
            "tests/fullprocd.c",
            "tests/fullverify.c",
            "tests/fullwrite.c",
            "tests/test_download.py",
            "tests/preloader.S", "tests/test_preloader.py",
            "tests/test_fullcli.py",
            "tests/test_fullearly.py",
            "tests/test_fullguard.py",
            "tests/test_fullguest.py",
            "tests/test_fullimage.py",
            "tests/test_fullinit.py",
            "tests/test_fullinputs.py",
            "tests/test_fullinstall.py",
            "tests/test_fullluci.py",
            "tests/test_fullprocd.py",
            "tests/test_fullsim.py",
            "tests/test_fullspflash.py",
            "tests/test_fullupgrade.py",
            "tests/test_fullverify.py",
            "tests/test_fullwrite.py",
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
            if name.startswith("firmware/webui/"):
                self.assertNotIn(b"/orca/workspaces/", (sourcekit.ROOT / name).read_bytes(), name)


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
