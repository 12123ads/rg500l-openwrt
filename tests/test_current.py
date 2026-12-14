"""Offline source and profile checks."""
import json
import re
from pathlib import Path
import tempfile
import unittest

from rg500l import INPUTS, ROOT, board, firmware, layout, mtk
from rg500l.rootfs import PLATFORM


class Current(unittest.TestCase):
    def test_device_trees(self):
        with tempfile.TemporaryDirectory() as t:
            for profile,digest in [('current',board.OCPU_SHA),('backup',board.DT_SHA256)]:
                p=Path(t)/(profile+'.dtb')
                self.assertEqual(mtk.sha(board.compile_tree(profile,p)).hex(),digest)
                if profile=='backup':
                    board.validate_tree(p)

    def test_boot_sources(self):
        locked = json.loads((board.TARGET/'profiles/current.json').read_text())
        inputs = json.loads(INPUTS.read_text())
        self.assertEqual(set(locked),set(layout.IMAGES))
        self.assertEqual(firmware.OCPU_PARTS, {'boot','loader_ext','tee','lk'})
        for key in firmware.OCPU_PARTS:
            self.assertEqual(locked[key], inputs['RG500LEU_OCPU_/'+layout.IMAGES[key]])

    def test_platform(self):
        self.assertEqual(len([p for p in PLATFORM.rglob('*') if p.is_file()]),16)
        self.assertIn('eth0 eth1 rndis0',(PLATFORM/'etc/board.d/99-default_network').read_text())
        self.assertTrue((PLATFORM/'etc/restart_usb.sh').is_file())


class Editable(unittest.TestCase):
    def setUp(self):
        from rg500l import editable
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"root"
        self.edits = Path(tmp.name)/"edits"
        self.root.mkdir()
        for rel, data in [
            ("etc/banner", b"test"), ("etc/run", b"#!/bin/sh\n"),
            ("lib/opaque", b"\x00data"), ("sbin/init", b"\x7fELF"),
            ("usr/lib/opkg/status", b"Package: one"),
            ("etc/restart_usb.sh", b"#!/bin/sh\n"),
        ]:
            p = self.root/rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        (self.root/"etc/run").chmod(0o755)
        (self.root/"link").symlink_to("/etc/banner")
        self.assertEqual(editable.export_text(self.root, self.edits), 2)

    def test_local_only_roundtrip(self):
        from rg500l import editable
        self.assertEqual(editable.apply_text(self.root, self.edits), {})
        with self.assertRaises(ValueError):
            editable.export_text(self.root, self.edits)
        (self.edits/"etc/run").write_text("#!/bin/sh\necho new\n")
        self.assertEqual(set(editable.apply_text(self.root, self.edits)), {"etc/run"})
        self.assertEqual((self.root/"etc/run").stat().st_mode & 0o777, 0o755)
        self.assertEqual((self.root/"etc/run").read_text(), "#!/bin/sh\necho new\n")
        self.assertEqual((self.root/"etc/restart_usb.sh").read_text(), "#!/bin/sh\n")

    def test_local_invalid(self):
        from rg500l import editable
        f = self.edits/"etc/banner"
        f.write_bytes(b"not\x00text")
        with self.assertRaisesRegex(ValueError, "non-text"):
            editable.apply_text(self.root, self.edits)
        f.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            editable.apply_text(self.root, self.edits)
        f.symlink_to(self.root/"etc/banner")
        with self.assertRaisesRegex(ValueError, "symlink"):
            editable.apply_text(self.root, self.edits)


class Distribution(unittest.TestCase):
    def test_source_inventory(self):
        from rg500l import sourcekit
        selected = set(sourcekit.manifest())
        self.assertTrue({"scripts/host.sh", "scripts/compile.sh", "scripts/preflight.sh",
                         "scripts/smoke.sh", "config/inputs.json", "rg500l/__init__.py",
                         "rg500l/release.py", "rg500l/layout.py", "rg500l/phy13.py",
                         "tests/test_current.py", "tests/test_firmware.py",
                         "docs/FLASH.md", "docs/BUILD.md", "kernel/README.md", "docs/MAINLINE.md",
                         "Makefile", "openwrt/Makefile",
                         "openwrt/target/linux/gem6xxx/image/rg500l.mk",
                         "openwrt/package/rg500l/platform/Makefile",
                         "openwrt/sources/uci/cli.c"} <= selected)
        for n in selected:
            self.assertNotIn(Path(n).parts[0], ("work", "private", ".tools", "dist"))
            self.assertNotIn(Path(n).suffix, (".pem", ".ipk", ".ko", ".img"))
        self.assertNotIn('openwrt/.config', selected)
        self.assertFalse(any(path.startswith(("mainline/openwrt/", "openwrt/toolchain/")) for path in selected))
        self.assertIn("kernel/files/modem", selected)
        self.assertIn("kernel/check_5g.py", selected)

    def test_documentation_links_in_source_kit(self):
        from rg500l import sourcekit
        files = set(sourcekit.selected())
        directories = {str(p) for name in files for p in Path(name).parents}
        for name in ("README.md", "docs/BUILD.md", "kernel/README.md", "docs/MAINLINE.md",
                     "docs/FLASH.md", "recovery/README.md"):
            doc = ROOT / name
            for link in re.findall(r"\]\(([^)]+)\)", doc.read_text()):
                if link.startswith(("https://", "http://", "#")):
                    continue
                with self.subTest(document=name, link=link):
                    target = (doc.parent / link.split("#", 1)[0]).resolve()
                    rel = str(target.relative_to(ROOT))
                    self.assertTrue(rel in files or rel in directories, rel)

    def test_baseline_rejects_drift(self):
        import os
        from rg500l import current
        if not os.environ.get("RG_PACKAGE"):
            self.skipTest("requires candidate images")
        pkg = Path(os.environ["RG_PACKAGE"])
        baseline = json.loads((board.TARGET/"profiles/current.json").read_text())
        baseline["spmfw"] = ["0"*64]
        with self.assertRaisesRegex(ValueError, "baseline mismatch: spmfw"):
            current.compare_candidate(pkg, baseline)

    def test_upstream_catalog(self):
        import csv
        from scripts import upstream
        with upstream.CATALOG.open() as fp:
            entries = list(csv.DictReader(fp, delimiter="\t"))
        self.assertTrue({"procd","netifd","busybox"} <= {row["package"] for row in entries})
        for row in entries:
            with self.subTest(archive=row["archive"]):
                self.assertEqual(upstream.recipe_source(ROOT/row["recipe"], row["installed_version"]),
                                 (row["archive"], row["sha256"]))
