"""Model cache boundaries and admission checks with private disposable workspaces."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import TOP, WORK
from firmware.full import cache, model


class Build(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))

    def test_only_board_and_package_inputs_invalidate_base(self):
        names = ["firmware/webui/src/App.vue", "firmware/files/etc/init.d/rg-usb",
                 "firmware/full/verify.c", "firmware/packages/rg500l-modem/Makefile",
                 "kernel/src/driver.c", "firmware/target/config-6.18", "firmware/config"]
        before = dict.fromkeys(names, "old")
        for index, name in enumerate(names):
            after = dict(before, **{name: "new"})
            self.assertEqual(cache.base_inputs(before) == cache.base_inputs(after), index < 3, name)

    def test_changed_or_deleted_source_and_private_boundary(self):
        with patch.object(cache.sourcekit, "manifest", return_value={
                "firmware/config": cache.sourcekit.digest(TOP / "firmware/config")}):
            cache.sync_sources(self.tmp)
            src = self.tmp / "src"
            config = src / "firmware/config"
            self.assertEqual(config.read_bytes(), (TOP / "firmware/config").read_bytes())
            stamp = src / "work/marker"
            stamp.touch()
            old = src / "firmware/deleted"
            old.touch()
            config.write_text("stale")
            cache.sync_sources(self.tmp)
            self.assertFalse(old.exists())
            self.assertTrue(stamp.exists())
            self.assertEqual(config.read_bytes(), (TOP / "firmware/config").read_bytes())
            with self.assertRaises(ValueError):
                old.symlink_to(stamp)
                cache.sync_sources(self.tmp)

    def test_stale_or_injected_root_never_reused(self):
        tree = self.tmp / "src/work/firmware/openwrt"
        root = tree / "build_dir" / cache.install.TARGET / "root-mediatek"
        root.mkdir(parents=True)
        (tree / ".config").write_text("config")
        stamp = self.tmp / "base.json"
        import json
        stamp.write_text(json.dumps(dict(inputs={}, root=cache.snapshot(root),
                                        config=cache.sourcekit.digest(tree / ".config"))))
        cache.compile_base(self.tmp, {}, 1)
        extra = root / "authorized_keys"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "changed outside"):
            cache.compile_base(self.tmp, {}, 1)
        extra.unlink()
        (tree / ".config").write_text("modified")
        with self.assertRaisesRegex(ValueError, "changed outside"):
            cache.compile_base(self.tmp, {}, 1)

    def test_migration_and_production_require_explicit_input(self):
        flags = ["--hash-file", "hash", "--public", "pub", "--output", "out"]
        for target, params in (
                ("release", ["--previous", "old"]),
                ("migrate", ["--version", "1", "--profile", "cellular", "--runtime", "modem"]),
                ("migrate", ["--previous", "old", "--profile", "cellular", "--runtime", "modem"]),
                ("qemu", ["--profile", "cellular", "--runtime", "modem"]),
                ("qemu", ["--version", "1"]),
                ("release", ["--profile", "cellular"]),
                ("release", ["--runtime", "modem"])):
            with patch("sys.argv", ["model", "firmware-model-" + target, *flags, *params]):
                with self.assertRaises(ValueError):
                    model.arguments()
