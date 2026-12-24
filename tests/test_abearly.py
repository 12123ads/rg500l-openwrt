"""Offline, synthetic release roots. Never access a physical MTD."""
import gzip
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abbuild, abrelease, image, root, ubi


class Early(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()

    def squash(self, slot, serial=12):
        stage = self.tmp / slot
        target = next((image.TREE / "build_dir").glob("target-aarch64*/root-mediatek"))
        for name in ("lib/libc.so", "lib/libgcc_s.so.1", "bin/busybox"):
            (stage / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(target / name, stage / name)
        (stage / "lib/upgrade").mkdir()
        shutil.copy(HERE / "files/lib/upgrade/platform.sh", stage / "lib/upgrade")
        (stage / abbuild.HOOK).parent.mkdir()
        (stage / abbuild.HOOK).write_bytes(b"true\n")
        (stage / "etc/rg500l/model").parent.mkdir(parents=True)
        (stage / "etc/rg500l/model").write_bytes(abrelease.MODEL)
        (stage / "etc/rg500l/release").write_bytes(abrelease.marker(serial, "a" * 32, slot))
        out = stage.with_suffix(".sqfs")
        subprocess.run([root._tool("mksquashfs4"), stage, out, "-comp", "xz", "-processors",
                        "1", "-all-root", "-noappend"], stdout=subprocess.DEVNULL, check=True)
        return root.aligned_squash(out.read_bytes())

    def test_release(self):
        for slot, count in (("a", 24), ("b", 32)):
            squash = self.squash(slot)
            volume = squash.ljust(count * ubi.LEB, b"\xff")
            folder = self.tmp / str(count)
            folder.mkdir()
            archive = gzip.decompress(abbuild.release_initramfs(folder, squash, volume, slot, serial=12))
            self.assertIn((folder / "preinit").read_bytes(), archive)
            self.assertIn((folder / "init").read_bytes(), archive)
            self.assertEqual((folder / "init").read_bytes()[18:20], b"\xb7\0")
            other = folder / "repeat"
            other.mkdir()
            self.assertEqual(archive, gzip.decompress(abbuild.release_initramfs(
                other, squash, volume, slot, serial=12)))
            for bad_slot, bad_serial in ((slot, 13), ("b" if slot == "a" else "a", 12)):
                with self.assertRaises(ValueError):
                    abbuild.release_initramfs(other, squash, volume, bad_slot, serial=bad_serial)
