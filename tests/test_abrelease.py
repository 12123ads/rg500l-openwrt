import gzip
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, abrelease as ar, abmedia, fullimage, mtdpolicy, ubi, upgrade


class Release(unittest.TestCase):
    vendor = b"PLATFORM=mt6890\r\nQL_ENDC=ENDC_211028\r\n"
    @classmethod
    def setUpClass(cls):
        cls.pins = {name: fullimage.sha(name.encode()) for name in ar.ORDER if name not in ar.SYSTEM}
        cls.candidates = tuple(ar.Candidate(abmedia.Bundle(s, s.encode(), s.encode()*3680,
                              b"boot-"+s.encode()), "a"*64, "b"*64, s.encode()*(24*ubi.LEB))
                               for s in "ab")

    def test_release_root_login(self):
        fixed = "password"
        custom = "explicit-release-test-login"
        self.addCleanup(ar.identity.trial_secret.cache_clear)
        with patch.dict(os.environ):
            os.environ.pop("RG500L_TRIAL_SECRET", None)
            # Build again in the same process after consuming an explicit override.
            for name, override, expected in (("override", custom, custom),
                                             ("default", None, fixed),
                                             ("explicit default", fixed, fixed)):
                with self.subTest(policy=name):
                    if override is not None:
                        os.environ["RG500L_TRIAL_SECRET"] = override
                    ar.release_password()
                    self.assertNotIn("RG500L_TRIAL_SECRET", os.environ)
                    record = ar.identity.root_shadow(b"root:!:0:0:99999:7:::\n")
                    encoded = record.split(b":")[1]
                    salt = encoded.split(b"$")[2]
                    match = subprocess.check_output(["openssl", "passwd", "-6", "-salt", salt, "-stdin"],
                                                    input=expected.encode() + b"\n").strip()
                    self.assertTrue(encoded == match, "generated root account rejects the expected login")

    def test_cli_fails_closed(self):
        import sys
        cmd = [sys.executable, "-B", "-m", "firmware.abrelease"]
        env = {k: v for k, v in os.environ.items()
               if k not in ("FW_PROFILE", "RG500L_TRIAL_SECRET") and not k.startswith("RG_TRIAL_")}
        for value in ("", "{{unresolved}}", "$$SEC1$$", "x\n", "a"*257):
            with self.subTest(size=len(value)):
                options = dict(env, RG500L_TRIAL_SECRET=value)
                run = subprocess.run([*cmd, "build", *(["unused"]*4), "--serial", "10"], capture_output=True, env=options)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn(b"login", run.stderr)
                self.assertNotIn(b"Traceback", run.stderr)
        for extra in (["verify", ".", ".", "bad", "--backup", "."], ["build", *(["unused"]*4), "--serial", "7"]):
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
        raw = ar.record(10, "3"*32, self.candidates, self.pins, vendor_info=self.vendor)
        slots = json.loads(raw)["slots"]
        for slot, nums in zip("ab", ((10, 11, *range(17, 30), 43), (12, 13, *range(30, 43), 44))):
            rows = slots[slot]["regions"]
            self.assertEqual([row["mtd"] for row in rows], list(nums))
            self.assertEqual([row["name"] for row in rows if row["kind"] == "system"],
                             ["boot-verified.img", "root_ro.sig", "rootfs.ubi"])
            self.assertEqual(rows[0]["sha256"], self.pins["mcf1"])
        with self.assertRaises(ValueError):
            ar.record(10, "3"*32, self.candidates[::-1], self.pins, vendor_info=self.vendor)
        with self.assertRaises(ValueError):
            ar.record(10, "3"*32, self.candidates, {}, vendor_info=self.vendor)
        with self.assertRaises(ValueError):
            json.loads('{"a":1,"a":2}', object_pairs_hook=ar._unique)

    def test_v2_named_partition_scope(self):
        names = ("MCF_OTA_1.img", "MCF_OTA_2.img", "modem-verified.img", "dsp.bin",
                 "spmfw-x.img", "pi_img-verified.img", "dpm.img", "medmcu-new.img", "sspm.img",
                 "mcupm.img", "lk-verified.img", "tee.img", "loader_ext-dram.img")
        files = {name: name.encode() for name in names}
        data = json.loads(ar.record(10, "a"*32, self.candidates, self.pins, files, vendor_info=self.vendor))
        for slot in "ab":
            rows = data["slots"][slot]["regions"]
            self.assertEqual([row["name"] for row in rows if row["kind"] == "payload"], list(names))
            for row in rows:
                if row["kind"] == "payload":
                    self.assertEqual(row["sha256"], fullimage.sha(files[row["name"]]))
                    self.assertEqual(row["length"], len(files[row["name"]]))
        for bad in ("preloader_x.bin", "preloader_backup", "misc", "nvram", "root.squashfs",
                    "boot-verified.img", "root_ro.sig", "MCF_OTA_3.img", "modem/a.img", "md1img.img",
                    'modem"bad.img', "dsp.img", "modem" + "q"*84 + ".img"):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                ar.record(10, "a"*32, self.candidates, self.pins, {bad: b"x"}, vendor_info=self.vendor)
        for bad in ({"modem.img": b"x", "modem-verified.img": b"x"}, {"dsp.bin": b""},
                    {"spmfw.img": bytes((1 << 20) + 1)}):
            with self.assertRaises(ValueError):
                ar.record(10, "a"*32, self.candidates, self.pins, bad, vendor_info=self.vendor)
        with self.assertRaises(ValueError):
            ar.record(9, "a"*32, self.candidates, self.pins, files)

    @unittest.skipUnless(upgrade.USIGN.exists(), "requires host usign")
    def test_single_file_ota(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            d = Path(tmp)
            pub, key, tree, ota = d/"key.pub", d/"key.sec", d/"tree", d/"upgrade.bin"
            subprocess.run([upgrade.USIGN, "-G", "-p", pub, "-s", key], check=True)
            files = {"tee-new.img": b"verified tee input", "MCF_OTA_1.img": b"new mcf1"}
            pin = ar.publish(tree, pub, key, 10, "a"*32, self.candidates, self.pins, files,
                             vendor_info=self.vendor)
            ar.pack(tree, pub, pin, ota)
            raw, data, received = ar.authenticate(ota, pub, pin)
            self.assertEqual(received, [c.bundle for c in self.candidates])
            self.assertEqual(raw, (tree / "manifest.json").read_bytes())
            self.assertEqual(data["format"], ar.FORMAT_V2)
            self.assertEqual(data["vendor_info"], {"ENDC": "ENDC_211028", "length": len(self.vendor),
                                                    "sha256": fullimage.sha(self.vendor)})
            for slot in "ab":
                rows = data["slots"][slot]["regions"]
                self.assertEqual([r["kind"] for r in rows].count("clone"), 11)
                for base, row in zip(ar.ORDER, rows, strict=True):
                    if row["kind"] == "clone":
                        self.assertEqual((row["name"], row["length"], row["sha256"]),
                                         (base, row["capacity"], self.pins[base]))
            inspect = lambda bundle, public, marker: (self.candidates[bundle.slot == "b"], b"same")
            ar.checked_pair(ota, pub, pin, self.pins, inspect)
            with self.assertRaises(ValueError):
                ar.checked_pair(ota, pub, pin, dict(self.pins, mcf2="0"*64), inspect)
            previous = ar._clone_pins(self.pins, pub, 11, (ota, pin))
            row = data["slots"]["a"]["regions"][11]
            self.assertEqual(previous["tee"], fullimage.sha(files["tee-new.img"].ljust(row["capacity"], b"\xff")))
            self.assertEqual(previous["mcf2"], self.pins["mcf2"])
            following = d/"next"
            next_pin = ar.publish(following, pub, key, 11, "b"*32, self.candidates, previous,
                                  vendor_info=self.vendor)
            self.assertFalse((following / "payload").exists())
            ar.pack(following, pub, next_pin, d/"next.ota", compressed=False)
            _, cloned, _ = ar.authenticate(d/"next.ota", pub, next_pin)
            self.assertEqual(cloned["slots"]["b"]["regions"][11]["sha256"], previous["tee"])
            self.assertEqual(cloned["slots"]["b"]["regions"][11]["kind"], "clone")
            with self.assertRaises(ValueError):
                ar._clone_pins(self.pins, pub, 10, (ota, pin))
            boot = tree / "a" / upgrade.BOOT
            original = boot.read_bytes()
            boot.write_bytes(bytes(len(original)))
            with self.assertRaises(ValueError):
                ar._clone_pins(self.pins, pub, 11, (tree, pin))
            boot.write_bytes(original)

            with tarfile.open(ota, "r:gz") as tar:
                members = tar.getmembers()
                self.assertEqual([m.name for m in members],
                                 ["manifest.json", "manifest.sig", "vendor_info",
                                  *(f"{s}/{n}" for s in "ab" for n in abmedia.NAMES),
                                  "payload/MCF_OTA_1.img", "payload/tee-new.img"])
                self.assertTrue(all(m.isreg() for m in members))
                self.assertEqual(tar.extractfile("vendor_info").read(), self.vendor)
            compressed = ota.read_bytes()
            with (patch("firmware.abwire.OTA_LIMIT", len(compressed) + 1),
                  self.assertRaisesRegex(ValueError, "expanded OTA archive too large")):
                ar.authenticate(ota, pub, pin)
            good = gzip.decompress(compressed)
            extra = members[-1]
            def corrupt(pos):
                return good[:pos] + bytes([good[pos] ^ 1]) + good[pos+1:]
            for bad in (compressed[:-1], compressed + b"\0", compressed + gzip.compress(b""),
                        compressed[:-8] + bytes(8), gzip.compress(good + b"x"),
                        good[:-1], good+b"\0", corrupt(extra.offset_data), corrupt(members[2].offset_data),
                        corrupt(extra.offset_data + extra.size), corrupt(extra.offset + 156),
                        good[:extra.offset] + good[members[-2].offset:extra.offset] + bytes(1024)):
                ota.write_bytes(bad)
                with self.assertRaises(ValueError):
                    ar.authenticate(ota, pub, pin)
            (tree / "payload" / "tee-new.img").write_bytes(b"incorrect firmware")
            with self.assertRaises(ValueError):
                ar.pack(tree, pub, pin, d/"invalid.bin")
            self.assertFalse((d/"invalid.bin").exists())

    def test_vendor_metadata(self):
        for raw, mode in [(self.vendor, "ENDC_211028"), (b"ENDC=ENDC_0", "ENDC_0"),
                          (b"QL_ENDC=A-2.3\n", "A-2.3")]:
            self.assertEqual(ar.vendor_metadata(raw),
                             {"ENDC": mode, "length": len(raw), "sha256": fullimage.sha(raw)})
        for bad in (b"", b"X=ENDC_211028", b"QL_ENDC=A\nENDC=A\n", b"QL_ENDC=a b",
                    b"QL_ENDC=ok\rX=1", b"QL_ENDC=\x00", b"QL_ENDC=" + b"X"*64,
                    b"QL_ENDC=ok\nX=" + b"a"*4096):
            with self.subTest(bad=bad[:32]), self.assertRaises(ValueError):
                ar.vendor_metadata(bad)
        with self.assertRaises(ValueError):
            ar.record(10, "a"*32, self.candidates, self.pins)
        with self.assertRaises(ValueError):
            ar.record(9, "a"*32, self.candidates, self.pins, vendor_info=self.vendor)

    def test_approved_payload_input(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            path = Path(tmp) / "modem.img"
            blob = b"modem"
            path.write_bytes(blob)
            pin = fullimage.sha(blob)
            self.assertEqual(ar._read_payloads(10, [(path, pin)]), {path.name: blob})
            for bad in ([(path, "0"*64)], [(path, pin), (path, pin)]):
                with self.assertRaises(ValueError):
                    ar._read_payloads(10, bad)
            vendor = path.with_name("vendor_info")
            vendor.write_bytes(self.vendor)
            self.assertEqual(ar._vendor_input(None, (vendor, fullimage.sha(self.vendor))), self.vendor)
            with self.assertRaisesRegex(ValueError, "vendor_info pin"):
                ar._vendor_input(None, (vendor, "0"*64))
            alias = path.with_name("modem-alt.img")
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                ar._read_payloads(10, [(alias, pin)])

    @unittest.skipUnless(os.getenv("RG_AB_BACKUP"), "private hardware inputs")
    def test_pinned_components(self):
        backup = Path(os.environ["RG_AB_BACKUP"])
        pins = ar.pins_from_backup(backup)
        meta = ar.vendor_metadata(ar._vendor_input(backup, None))
        self.assertEqual((meta["ENDC"], meta["length"], meta["sha256"]),
                         ("ENDC_211028", 275, "553b93ecbf83be5bd7d8199c487f607e8205f78785aff2b3340fcf5fc8201377"))
        self.assertEqual(pins.keys(), set(ar.ORDER)-ar.SYSTEM.keys())
        self.assertIn(pins["medmcu"].encode(), ar.header(pins))

    @unittest.skipUnless(upgrade.USIGN.exists(), "requires host usign")
    def test_publish(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            base = Path(tmp)
            pub, key, dest = base/"pub", base/"key", base/"out"
            subprocess.run([upgrade.USIGN, "-G", "-p", pub, "-s", key], check=True)
            pin = ar.publish(dest, pub, key, 10, "3"*32, self.candidates, self.pins, vendor_info=self.vendor)
            raw, data, bundles = ar.authenticate(dest, pub, pin)
            self.assertEqual(raw, ar.record(10, "3"*32, self.candidates, self.pins, vendor_info=self.vendor))
            self.assertEqual(data["serial"], 10)
            self.assertEqual(bundles, [c.bundle for c in self.candidates])
            def inspect(bundle, public, expected):
                self.assertEqual(expected, ar.marker(10, "3"*32, bundle.slot))
                original = self.candidates[bundle.slot == "b"]
                return original, b"account"

            ar.checked_pair(dest, pub, pin, self.pins, inspect)
            data["slots"]["b"]["regions"][0]["mtd"] = 10
            invalid = (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()
            for payload in (invalid, raw.replace(b'"layout":', b'"junk":0,"layout":'),
                            raw.replace(b'"serial":10', b'"serial":10,"serial":10'),
                            raw.replace(ar.FORMAT_V2.encode(), b"rg500l-offline-pair-v1")):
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
                ar.publish(dest, pub, key, 10, "3"*32, self.candidates, self.pins, vendor_info=self.vendor)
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
