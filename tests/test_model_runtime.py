import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import stage
from firmware.full import runtime


class Runtime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.source = self.base / "input"
        self.root = self.source / "vendor"
        self.dest = self.base / "overlay/vendor"
        for name in runtime.MOUNTS | {"usr/lib", "etc"}:
            (self.root / name).mkdir(parents=True, exist_ok=True)
        for name, target in runtime.ALIASES.items():
            (self.root / name).symlink_to(target)
        self.data = self.root / "etc/default_apn.json"
        self.data.write_bytes(b"{}")
        self.data.chmod(0o644)
        self.meta = self.source / "vendor.json"
        entries = {"etc/default_apn.json": dict(role="runtime", needed=[], bytes=2,
                                                sha256=hashlib.sha256(b"{}").hexdigest())}
        self.meta.write_text(json.dumps(entries))
        canonical = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
        self.enterContext(patch.object(runtime, "MANIFEST_SHA256", hashlib.sha256(canonical).hexdigest()))

    def test_import_and_install(self):
        bundle = self.base / "bundle"
        runtime.import_runtime(self.source, bundle)
        runtime.install(bundle, self.dest)
        self.assertEqual((self.dest / "etc/default_apn.json").read_bytes(), b"{}")
        self.assertEqual(os.readlink(self.dest / "usr/lib64"), "lib")
        self.assertTrue((self.dest / "mnt/vendor").is_dir())
        with self.assertRaises(ValueError):
            runtime.import_runtime(self.source, bundle)

    def test_replacement_rejected(self):
        runtime.install(self.source, self.dest)
        self.data.write_bytes(b"[]")
        with self.assertRaises(ValueError):
            runtime.install(self.source, self.dest)
        self.assertEqual((self.dest / "etc/default_apn.json").read_bytes(), b"{}")
        self.meta.write_text(self.meta.read_text().replace(hashlib.sha256(b"{}").hexdigest(),
                                                          hashlib.sha256(b"[]").hexdigest()))
        with self.assertRaises(ValueError):
            runtime.verify(self.source)

    def test_paths(self):
        extra = self.root / "extra"
        extra.mkdir()
        with self.assertRaises(ValueError):
            runtime.verify(self.source)
        extra.rmdir()
        (self.root / "var").unlink()
        (self.root / "var").symlink_to("../outside")
        with self.assertRaises(ValueError):
            runtime.verify(self.source)
        (self.root / "var").unlink()
        (self.root / "var").symlink_to("tmp")
        self.data.rename(self.base / "outside")
        self.data.symlink_to(self.base / "outside")
        with self.assertRaises(ValueError):
            runtime.verify(self.source)

    def test_stage_model(self):
        system = self.base / "system"
        with patch.object(stage.vendor, "build", side_effect=AssertionError):
            stage.install_model("management", None, system)
            with self.assertRaises(ValueError):
                stage.install_model("cellular", None, system)
            stage.install_model("cellular", self.source, system)
            self.assertTrue((system / "opt/rg500l/vendor/etc/default_apn.json").is_file())
            with self.assertRaises(ValueError):
                stage.install_model("management", None, system)
