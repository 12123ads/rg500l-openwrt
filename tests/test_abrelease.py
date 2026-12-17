import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, abrelease as ar, abupdate, fullimage, mtdpolicy, ubi, upgrade


class Release(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = {name: fullimage.sha(name.encode()) for name in ar.ORDER if name not in ar.SYSTEM}
        cls.candidates = tuple(ar.Candidate(abupdate.Bundle(s, s.encode(), s.encode()*3680,
                              b"boot-"+s.encode()), "a"*64, "b"*64, s.encode()*(24*ubi.LEB))
                               for s in "ab")

    def test_cli_fails_closed(self):
        import sys
        cmd = [sys.executable, "-B", "-m", "firmware.abrelease"]
        env = {k: v for k, v in os.environ.items()
               if k not in ("FW_PROFILE", "RG500L_TRIAL_SECRET") and not k.startswith("RG_TRIAL_")}
        for value in (None, "", "{{unresolved}}", ar.identity.DEFAULT_LOGIN, "x\n", "a"*257):
            with self.subTest(value=value):
                options = dict(env)
                if value is not None:
                    options["RG500L_TRIAL_SECRET"] = value
                run = subprocess.run([*cmd, "build", *(["unused"]*6)], capture_output=True, env=options)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(b"login", run.stderr)
                self.assertNotIn(b"Traceback", run.stderr)
        for extra in (["verify", ".", ".", "bad"], ["build", *(["unused"]*6), "--serial", "7"]):
            run = subprocess.run([*cmd, *extra], capture_output=True, env=env)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn(b"STOP:", run.stderr)
    def test_approved_geometry(self):
        pairs = ar.slot_pairs()
        self.assertEqual(pairs["mcf1"], (10, 12))
        self.assertEqual(pairs["loader_ext"], (43, 44))
        self.assertEqual(pairs["rootfs"], (29, 42))
        for i, j in ((10, 11), (43, 44)):
            geo = mtdpolicy.geometry()
            geo[i], geo[j] = geo[j], geo[i]
            with patch.object(mtdpolicy, "geometry", return_value=geo), self.assertRaises(ValueError):
                ar.slot_pairs()
        for size in (24, 25, 32):
            self.assertEqual(ar.sizes(24*ubi.LEB, size*ubi.LEB), (size, 940-size))
        with self.assertRaises(ValueError):
            ar.sizes(32*ubi.LEB+1, 1)
        for serial in (True, 7, 8.0, 1 << 31):
            with self.assertRaises(ValueError):
                ar.marker(serial, "0"*32, "a")

    def test_rebuilt_policy(self):
        raw = ar.record(8, "3"*32, self.candidates, self.pins)
        slots = json.loads(raw)["slots"]
        for slot, nums in zip("ab", ((10, 11, *range(17, 30), 43), (12, 13, *range(30, 43), 44))):
            rows = slots[slot]["regions"]
            self.assertEqual([row["mtd"] for row in rows], list(nums))
            self.assertEqual([row["name"] for row in rows if row["kind"] == "system"],
                             ["boot-verified.img", "root_ro.sig", "rootfs.ubi"])
            self.assertEqual(rows[0]["sha256"], self.pins["mcf1"])
        with self.assertRaises(ValueError):
            ar.record(8, "3"*32, self.candidates[::-1], self.pins)
        with self.assertRaises(ValueError):
            ar.record(8, "3"*32, self.candidates, {})
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=ar._unique)

    @unittest.skipUnless(os.getenv("RG_AB_BACKUP"), "private hardware inputs")
    def test_pinned_components(self):
        pins = ar.pins_from_backup(Path(os.environ["RG_AB_BACKUP"]))
        self.assertEqual(pins.keys(), set(ar.ORDER)-ar.SYSTEM.keys())
        self.assertIn(pins["medmcu"].encode(), ar.header(pins))

    @unittest.skipUnless(upgrade.USIGN.exists(), "requires host usign")
    def test_publish(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            base = Path(tmp)
            pub, key, dest = base/"pub", base/"key", base/"out"
            subprocess.run([upgrade.USIGN, "-G", "-p", pub, "-s", key], check=True)
            pin = ar.publish(dest, pub, key, 8, "3"*32, self.candidates, self.pins)
            raw, data, bundles = ar.authenticate(dest, pub, pin)
            self.assertEqual(raw, ar.record(8, "3"*32, self.candidates, self.pins))
            self.assertEqual(data["serial"], 8)
            self.assertEqual(bundles, [c.bundle for c in self.candidates])
            def inspect(bundle, public, expected):
                self.assertEqual(expected, ar.marker(8, "3"*32, bundle.slot))
                original = self.candidates[bundle.slot == "b"]
                return original, b"account"

            ar.checked_pair(dest, pub, pin, self.pins, inspect)
            data["slots"]["b"]["regions"][0]["mtd"] = 10
            invalid = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
            for payload in (invalid, raw.replace(b'"layout":', b'"junk":0,"layout":'),
                            raw.replace(b'"serial":8', b'"serial":8,"serial":8'),
                            raw.replace(ar.FORMAT.encode(), b"rg500l-offline-pair-v1")):
                (dest/"manifest.json").write_bytes(payload)
                (dest/"manifest.sig").write_bytes(upgrade.sign(payload, key))
                with self.assertRaises(ValueError):
                    ar.checked_pair(dest, pub, fullimage.sha(payload), self.pins, inspect)
            (dest/"manifest.json").write_bytes(raw)
            (dest/"manifest.sig").write_bytes(upgrade.sign(raw, key))
            def mixed(bundle, public, expected):
                return self.candidates[bundle.slot == "b"], bundle.slot.encode()
            with self.assertRaisesRegex(ValueError, "accounts"):
                ar.checked_pair(dest, pub, pin, self.pins, mixed)
            target = dest/"a"/upgrade.BOOT
            target.write_bytes(b"replaced")
            with self.assertRaisesRegex(ValueError, "changed slot payload"):
                ar.checked_pair(dest, pub, pin, self.pins, inspect)
            target.write_bytes(self.candidates[0].bundle.boot)
            with self.assertRaises(ValueError):
                ar.publish(dest, pub, key, 8, "3"*32, self.candidates, self.pins)
            with self.assertRaises(ValueError):
                ar.authenticate(dest, pub, "f"*64)
            piece = dest/"a"/upgrade.BOOT
            piece.chmod(0o644)
            with self.assertRaises(ValueError):
                ar.authenticate(dest, pub, pin)
            piece.unlink()
            piece.symlink_to(dest/"b"/upgrade.BOOT)
            with self.assertRaises(ValueError):
                ar.authenticate(dest, pub, pin)
            piece.unlink()
            with self.assertRaises(ValueError):
                ar.authenticate(dest, pub, pin)
