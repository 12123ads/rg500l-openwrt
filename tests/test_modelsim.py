import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware.sim import model


class ModelSim(unittest.TestCase):
    def test_entry_rejects_other_profiles(self):
        for key, value in (("RG_MODEL_VERSION", "1"), ("RG_FULL_PROFILE", "aonly"),
                           ("RG_MODEL_MODE", "migrate"), ("RG_MODEL_PROFILE", "cellular")):
            env = dict(model.MODEL, RG_FULL_PROFILE="sim")
            env[key] = value
            with patch.dict(os.environ, env, clear=True), self.assertRaisesRegex(ValueError, "simulation"):
                model.main([])

    def test_legacy_environment_restored_on_failure(self):
        env = dict(model.MODEL, RG_MODEL_ROOT="/assembled", RG_FULL_PROFILE="sim")
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError), model._profile(None):
                self.assertEqual(dict(os.environ), {"RG_FULL_PROFILE": "sim"})
                raise RuntimeError
            self.assertEqual(dict(os.environ), env)
            with model._profile("migrate"):
                self.assertEqual(os.environ["RG_MODEL_MODE"], "migrate")
                self.assertEqual(os.environ["RG_MODEL_VERSION"], "1")
            self.assertEqual(dict(os.environ), env)

    def test_loopback_pin_survives_port_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            login = model.Login(folder, folder / "admin.pass")
            self.assertIn("StrictHostKeyChecking=accept-new", login.options())
            login.hosts.write_bytes(b"guest")
            with patch.object(model.subprocess, "run") as run:
                for port in (2022, 3022):
                    login.execute(port, "true")
                    args, = run.call_args.args
                    self.assertIn("StrictHostKeyChecking=yes", args)
                    self.assertIn("HostKeyAlias=rg-simulator", args)
                    self.assertIn("PubkeyAuthentication=no", args)
                    self.assertEqual(args[-3:], [str(port), "root@127.0.0.1", "true"])
                with self.assertRaises(ValueError):
                    login.execute(0, "true")
                self.assertEqual(run.call_count, 2)
            login.generation += 1
            self.assertIn("StrictHostKeyChecking=accept-new", login.options())

    def test_keep_and_reset(self):
        before = model.Identity(("A",), b"key", "custom", "1")
        kept = model.Identity(("A",), b"key", "custom", "2")
        reset = model.Identity(("B",), b"new", "default", "2")
        model._compare(before, kept)
        model._compare(before, reset, True)
        for after, clear in ((before, False), (kept, True), (reset, False),
                             (model.Identity(("A",), b"new", "default", "2"), True),
                             (model.Identity(("B",), b"key", "custom", "2"), False),
                             (model.Identity(("A",), b"new", "custom", "2"), False)):
            with self.assertRaises(ValueError):
                model._compare(before, after, clear)
