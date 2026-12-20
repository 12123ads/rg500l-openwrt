"""Profile and archive boundaries without private builds."""
import gzip
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import patch

from firmware import adb, image, ramcheck


def file(name, content=b"", mode=stat.S_IFREG | 0o755, uid=0):
    name = name + b"\0"
    words = [1, mode, uid, 0, 1, 0, len(content), 0, 0, 0, 0, len(name), 0]
    header = b"070701" + b"".join(b"%08x" % word for word in words) + name
    return header + bytes(-len(header) % 4) + content + bytes(-len(content) % 4)


class TrialBoundary(unittest.TestCase):
    def test_archive(self):
        path = adb.PATHS[0]
        daemon = file(path.encode(), b"stub")
        end = file(b"TRAILER!!!")
        raw = daemon + end + bytes(40)
        self.assertEqual(adb.members(raw, adb.PATHS), {path: b"stub"})
        for bad in (raw[:-45], daemon + daemon + end, raw+b"new",
                    file(path.encode(), b"stub", uid=1)+end,
                    file(path.encode(), b"stub", stat.S_IFREG|0o777)+end,
                    file(path.encode(), b"stub", stat.S_IFLNK|0o755)+end):
            with self.assertRaises(ValueError):
                adb.members(bad, adb.PATHS)
        packed = gzip.compress(raw)
        self.assertEqual(ramcheck.archive(b"kernel"+gzip.compress(b"IKCFG")+packed+b"tail"), raw)
        for bad in (packed * 2, packed[:-5], gzip.compress(b"unrecognized")):
            with self.assertRaises(ValueError):
                ramcheck.archive(bad)

    def test_profile_trees(self):
        private = set()
        for name in ramcheck.PROFILES:
            tree = ramcheck.canonical_tree(name)
            self.assertNotIn(tree, private)
            private.add(tree)
            if name == "cellular":
                self.assertEqual(image.nand_tree(tree), tree)
            else:
                with self.assertRaises(ValueError):
                    image.nand_tree(tree)
        with self.assertRaises(ValueError):
            ramcheck.canonical_tree("../untrusted")

    def test_clear_debug(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(image, "TREE", Path(tmp)):
            files = Path(tmp) / "files"
            for name in (*adb.FACTORY, adb.GADGET, adb.USB, *adb.OBSOLETE):
                path = files / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"old")
            other = files / "usr/libexec/unrelated"
            other.write_text("not removed")
            adb.clear()
            self.assertEqual(other.read_text(), "not removed")
            self.assertFalse(any((files / name).exists() for name in (*adb.FACTORY, adb.GADGET, adb.USB, *adb.OBSOLETE)))
            (files / adb.PATHS[0]).symlink_to(other)
            with self.assertRaises(ValueError):
                adb.clear()

    def test_wrong_receipt_or_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "boot"
            path.write_bytes(b"untrusted")
            with self.assertRaisesRegex(ValueError, "trial receipt"):
                ramcheck.check(path, "bad", "ppe-probe")
            with self.assertRaisesRegex(ValueError, "unrecognized RAM profile"):
                ramcheck.canonical_tree("adb")
            with patch.object(image, "image_config", return_value=list(image.USB_FFS)):
                image.check_adb(b"kernel", b"ordinary-tree")
                with self.assertRaisesRegex(ValueError, "FunctionFS"):
                    image.check_adb(b"kernel", image.ADB_LAB)
            with patch.object(image, "image_config", return_value=[]):
                with self.assertRaisesRegex(ValueError, "FunctionFS"):
                    image.check_adb(b"kernel", b"ordinary-tree")
