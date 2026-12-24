from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, abmedia, abrelease as ar, abseed, fullimage, upgrade


class Seed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.run_dir = base = Path(tmp.name)
        self.pub, self.key = base / "pub", base / "key"
        subprocess.run([upgrade.USIGN, "-G", "-p", self.pub, "-s", self.key], check=True)
        self.pins = {k: fullimage.sha(k.encode()) for k in ar.ORDER if k not in ar.SYSTEM}
        self.pair = []
        for slot in "ab":
            tree = base / slot
            upgrade.put(tree / "etc/rg500l/maintenance.pub", self.pub.read_bytes(), 0o444)
            upgrade.put(tree / "etc/rg500l/release", ar.marker(12, "4" * 32, slot))
            squash = base / (slot + ".sqfs")
            subprocess.run([upgrade.HOST / "mksquashfs4", tree, squash, "-noappend", "-comp", "xz",
                            "-processors", "1", "-all-root"], check=True, stdout=subprocess.DEVNULL)
            template, volume = abmedia.template(squash.read_bytes(), slot, 24)
            bundle = abmedia.Bundle(slot, template.media, template.signature, b"boot-" + slot.encode())
            self.pair.append(ar.Candidate(bundle, "a" * 64, "b" * 64, volume))
        self.out = base / "test.ubi"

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
        abseed._cache(archive, cache, raw, (data, self.pair))
        self.assertEqual((cache / "vendor_info").read_bytes(), vendor)
        self.assertEqual(ar.materialize((data, self.pair), "a", seed, self.out),
                         fullimage.sha(self.out.read_bytes()))
        for name, blob in files.items():
            self.assertEqual((cache / "payload" / name).read_bytes(), blob)
        (cache / "payload/modem-r12.img").write_bytes(b"damaged")
        with self.assertRaises(ValueError):
            ar.materialize((data, self.pair), "b", seed, self.run_dir / "bad.ubi")
