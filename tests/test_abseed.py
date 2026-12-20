import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import (WORK, abbuild, abmedia, abrelease as ar, abseed, abupdate,
                      dual, fullimage, image, ubi, ubiprobe, upgrade)
from firmware.full import early, inputs


class Bootstrap(unittest.TestCase):
    boot = "12345678-abcd-4000-8000-123456789abc"

    @classmethod
    def setUpClass(cls):
        cls.pins = {k: fullimage.sha(k.encode()) for k in ar.ORDER if k not in ar.SYSTEM}
        cls.pair = []
        for slot in "ab":
            tag = slot.encode()
            volume = (b"hsqs" + tag * 36 + (96).to_bytes(8, "little")).ljust(
                ubi.PAGE, b"\0").ljust(24 * ubi.LEB, b"\xff")
            bundle = abupdate.Bundle(slot, abmedia._format(volume), tag * 3680, b"boot-" + tag)
            cls.pair.append(ar.Candidate(bundle, "a"*64, "b"*64, volume))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.run_dir = base = Path(tmp.name)
        self.pub, self.key = base / "pub", base / "key"
        subprocess.run([upgrade.USIGN, "-G", "-p", self.pub, "-s", self.key], check=True)
        pair = self.pair
        self.pin = ar.publish(base / "release", self.pub, self.key, 8, "3"*32, pair, self.pins)
        _, data, _ = ar.authenticate(base / "release", self.pub, self.pin)
        self.release = data, pair
        self.out = base / "test.ubi"

    def make(self, purpose="rollback-test", slot="a", boot=None, output=None):
        return abseed.make(self.run_dir, self.release, slot, purpose, boot or self.boot,
                           output or self.out)

    def test_reset(self):
        (self.run_dir / "shadow").write_text("old")
        a = self.release[1][0]
        with patch.object(inputs, "_read", return_value=self.pub.read_bytes()), \
                patch.object(abmedia, "validate", return_value=a.volume), \
                patch.object(abmedia, "_verify", side_effect=lambda media, volume, sig:
                             abmedia.expanded._source(media, volume)):
            for purpose in ("bootstrap", "rollback-test"):
                output = self.run_dir / (purpose + ".ubi")
                digest = self.make(purpose, output=output)
                media = output.read_bytes()
                self.assertEqual(digest, fullimage.sha(media))
                self.assertEqual(media[:26*ubi.PEB], a.bundle.media[:26*ubi.PEB])
                self.assertNotEqual(media[26*ubi.PEB:], a.bundle.media[26*ubi.PEB:])
                seed = output.with_suffix(".ubi.seed")
                self.assertEqual({p.name for p in seed.iterdir()}, {"upper", "work", "rg-ab", ".fs_state"})
                self.assertEqual((seed / ".fs_state").readlink(), Path("2"))
                for name in ("upper", "work"):
                    self.assertFalse(list((seed / name).iterdir()))
                    self.assertEqual((seed / name).stat().st_mode & 0o777, 0o755)
                state = seed / "rg-ab"
                self.assertEqual({p.name for p in state.iterdir()}, {"current", "transaction.json"})
                for p in [seed, state, *state.rglob("*")]:
                    self.assertEqual(p.stat().st_mode & 0o777, 0o700 if p.is_dir() else 0o600)
                tx = dict(batch="3"*32, serial=8, source="b", target="a", purpose=purpose,
                          phase="pending", control="0f0500000e000100", boot_id=self.boot,
                          config_sha256=fullimage.sha(b"reset\n"), manifest_sha256=self.pin)
                self.assertEqual((state / "transaction.json").read_text(),
                                 json.dumps(tx, sort_keys=True, separators=(",", ":")) + "\n")
                with self.assertRaises(ValueError):
                    self.make(purpose, output=output)

    def test_reject_inputs(self):
        link = self.run_dir / "link"
        link.symlink_to(self.run_dir)
        for args in (dict(slot="b"), dict(purpose="mirror"), dict(boot=self.boot.upper()),
                     dict(output=link / "bad"), dict(output=self.run_dir / "release/../bad"),
                     dict(output=self.run_dir / "release/bad")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.make(**args)
        self.out.with_suffix(".ubi.seed").symlink_to(self.run_dir)
        with self.assertRaises(FileExistsError):
            self.make()
        part = self.run_dir / "release/b" / abupdate.NAMES[0]
        part.unlink()
        part.symlink_to(self.pub)
        with self.assertRaises(ValueError):
            self.make(output=self.run_dir / "other")
        self.assertFalse(self.out.exists())

    def test_factory_cache_materialization(self):
        package = self.run_dir / "new"
        files = {"modem-r12.img": b"radio" * 377, "tee-r12.img": b"trusted firmware"}
        vendor = b"QL_ENDC=ENDC_211028\n"
        pin = ar.publish(package, self.pub, self.key, 12, "4"*32, self.pair, self.pins, files,
                         vendor_info=vendor)
        raw, data, _ = ar.authenticate(package, self.pub, pin)
        archive = self.run_dir / "update.tar"
        ar.pack(package, self.pub, pin, archive)
        seed = self.run_dir / "factory-seed"
        state = seed / "rg-ab"
        seed.mkdir(0o700)
        state.mkdir(0o700)
        (seed / ".fs_state").symlink_to("2")
        cache = state / "current"
        (package / "payload/modem-r12.img").write_bytes(b"bad")
        with self.assertRaises(ValueError):
            abseed._cache(package, cache, raw, (data, self.pair))
        self.assertFalse(cache.exists())
        a = self.pair[0]
        with patch.object(inputs, "_read", return_value=self.pub.read_bytes()), \
                patch.object(abmedia, "validate", return_value=a.volume), \
                patch.object(abmedia, "_verify", side_effect=lambda media, volume, sig:
                             abmedia.expanded._source(media, volume)):
            abseed._cache(archive, cache, raw, (data, self.pair))
            self.assertEqual((cache / "vendor_info").read_bytes(), vendor)
            self.assertEqual(ar.materialize((data, self.pair), "a", seed, self.out),
                             fullimage.sha(self.out.read_bytes()))
            for name, blob in files.items():
                self.assertEqual((cache / "payload" / name).read_bytes(), blob)
            (cache / "payload/modem-r12.img").write_bytes(b"damaged")
            with self.assertRaises(ValueError):
                ar.materialize((data, self.pair), "b", seed, self.run_dir / "bad.ubi")

    def test_cache_signature(self):
        (self.run_dir / "release/manifest.sig").write_bytes(upgrade.sign(b"other", self.key))
        with patch.object(inputs, "_read", return_value=self.pub.read_bytes()), \
                self.assertRaises((ValueError, subprocess.CalledProcessError)):
            self.make()
        self.assertFalse(self.out.exists())

    def test_bootstrap(self):
        # Use the production packaging recipe with synthetic MTK images and target binaries.
        def program(folder, name, sources, **kwargs):
            return name.encode() + (folder / "abunit.h").read_bytes()

        def ramdisk(folder, squash, volume, slot, *, rollback):
            (folder / "preinit").write_bytes(b"test-preinit")
            return b"rollback-rd" if rollback else b"normal-rd"

        def kernel(folder, rd, old, *args, **kwargs):
            return b"RG-AB policy " + (b"ab-rollback" if args else b"ab-bridge") + b"\n" + rd

        for module, name, value in (
                (abbuild, "_unit", lambda backup: "1"*64),
                (ar, "pins_from_backup", lambda backup: self.pins),
                (abbuild.abhealth, "header", lambda *refs: "refs"),
                (abbuild, "program", program), (abbuild, "bridge_rd", lambda src, init: init),
                (dual, "release_initramfs", ramdisk),
                (ubiprobe, "link_bridge_kernel", kernel), (ubiprobe, "link_release_kernel", kernel),
                (ubiprobe, "_check_base", lambda blob: image.USB_FFS),
                (early, "bridge_tree", lambda key: key),
                (early, "release_tree", lambda key, *a, **kw: key),
                (image, "nand_tree", lambda tree: None), (image, "check_adb", lambda k, t: None),
                (image, "sign", lambda k, t: k), (image, "validated", lambda boot, tree: boot)):
            self.enterContext(patch.object(module, name, value))
        base = self.run_dir
        abbuild.bootstrap(base, None, self.release[1], (), self.pub, self.key, self.pin,
                          self.pins, base, self.release[0]["batch"])
        root = base / "bootstrap"

        def verify():
            return abseed.verify_bootstrap(base, self.release, self.pub, self.pin, base, ())

        with patch.object(ubiprobe, "link_bridge_kernel", side_effect=AssertionError), \
                patch.object(ubiprobe, "link_release_kernel", side_effect=AssertionError):
            verified = verify()
        manifest = root / "manifest.json"
        original = json.loads(manifest.read_bytes())
        manifest.write_bytes(manifest.read_bytes() + b" ")
        with self.assertRaises((ValueError, subprocess.CalledProcessError)):
            verify()
        for name, bad, field, reason in (
                ("rollback.img", b"RG-AB policy ab-a\nrollback-rd", "rollback_kernel", "policy"),
                ("rollback.img", b"RG-AB policy ab-rollback\nwrong", "rollback_kernel", "policy"),
                ("bridge.img", b"RG-AB policy ab-bridge\nwrong", "bridge_kernel", "policy"),
                ("abbridge", b"wrong", None, "helper")):
            with self.subTest(name=name, reason=reason):
                record = json.loads(json.dumps(original))
                (root / name).write_bytes(bad)
                record["files"][name] = fullimage.sha(bad)
                if field:
                    record[field] = fullimage.sha(bad)
                msg = abseed._json(record)
                manifest.write_bytes(msg)
                (root / "manifest.sig").write_bytes(upgrade.sign(msg, self.key))
                with self.assertRaisesRegex(ValueError, reason):
                    verify()
                (root / name).write_bytes(verified[name])
