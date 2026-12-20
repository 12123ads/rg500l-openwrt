"""Read-only checks of the authenticated input to the AB256 resident builder."""
from copy import copy
from dataclasses import replace
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from firmware import HERE, PRIVATE, WORK, dual, fullimage as full, ubi, upgrade

PACKAGE = WORK / "rg500l-cellular-v6/sysupgrade.bin"


class Layout(unittest.TestCase):
    def test_baseline(self):
        layout = full.load_layout()
        self.assertEqual(layout.digest, "2c19fa3e7c00637f273ce84390eda7c947656fdc236eed432264c6f01a929461")
        self.assertEqual([layout.parts[i][0] for i in (layout.boot_index, layout.sig_index,
                                                      layout.ubi_index)],
                         ["boot_a", "rootfs_sig_a", "rootfs_a"])
        self.assertEqual(layout.capacity(24 * ubi.LEB), (24, 916))
        self.assertEqual(layout.capacity(812 * ubi.LEB), (812, 128))
        with self.assertRaises(ValueError):
            layout.capacity(812 * ubi.LEB + 1)

    def test_geometry(self):
        layout = full.load_layout()
        first, *rest = layout.parts
        for row in ((rest[0][0], *first[1:]), (first[0], 1, *first[2:]),
                    (*first[:2], 123, True), (*first[:2], 2 << 30, True)):
            with self.assertRaises(ValueError):
                replace(layout, parts=(row, *rest))
        for index in (-1, 0, layout.sig_index, layout.ubi_index, len(layout.parts), True):
            with self.assertRaises(ValueError):
                replace(layout, boot_index=index)

    def test_wrong_input_rejected_before_build(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sysupgrade.bin"
            for data in (b"rg500l-upgrade-v1", b"ANDROID!", b"FWx0" + bytes(12)):
                path.write_bytes(data)
                with self.assertRaisesRegex(ValueError, "wrong model package"):
                    dual.components(path)
            alias = Path(folder) / "link"
            alias.symlink_to(path)
            with self.assertRaisesRegex(ValueError, "unsafe file"):
                dual.components(alias)


@unittest.skipUnless(PACKAGE.is_file() and upgrade.USIGN.is_file() and
                     (PRIVATE / "vendor.json").is_file(),
                     "requires the authenticated cellular 6 input and local verification tools")
class Bundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = PACKAGE.read_bytes()
        cls.signed, _ = full.split(cls.raw, 0)
        cls.tar, cls.info = full.split(cls.signed, 1)
        cls.layout = full.load_layout()

    def test_resident_input(self):
        kernel, squash, volume = dual.components(PACKAGE)
        self.assertEqual(full.sha(kernel), "6be66de47210c5898f78469e5136dbe56870fa2f3e962fbf629b62a5abc265c8")
        self.assertEqual(full.sha(volume), "3aa5e85575e4393aa1de0d1b2a6fca5788c37f7d4c2901d4b8955d696015b79c")
        self.assertEqual(squash.ljust(24 * ubi.LEB, b"\xff"), volume)

    def test_authentication(self):
        with full.workspace(HERE / "model.pub", WORK) as (folder, pub):
            for bad in (self.signed, self.raw[:-1], self.raw + b"\0",
                        self.raw[:700] + bytes([self.raw[700] ^ 1]) + self.raw[701:]):
                with self.assertRaises(ValueError):
                    full._authenticated(bad, pub)
            full.run("usign", "-G", "-s", folder / "sk", "-p", folder / "other")
            with full.workspace(folder / "other", folder) as (_, wrong):
                with self.assertRaises(subprocess.CalledProcessError):
                    full._authenticated(self.raw, wrong)

    def test_members(self):
        start = 1536
        item = tarfile.TarInfo.frombuf(self.tar[start:start + 512], "ascii", "strict")
        for field, value in (("name", full.PREFIX + "CONTROL"), ("name", full.PREFIX + "./kernel"),
                             ("type", tarfile.LNKTYPE), ("type", tarfile.SYMTYPE),
                             ("size", 1 << 30)):
            header = copy(item)
            setattr(header, field, value)
            changed = self.tar[:start] + header.tobuf(tarfile.GNU_FORMAT) + self.tar[start + 512:]
            with self.assertRaises(ValueError):
                full.members(changed, self.layout)
        for bad in (self.tar + bytes(10240), self.tar[:-1] + b"x",
                    self.tar[:1200] + b"x" + self.tar[1201:]):
            with self.assertRaises(ValueError):
                full.members(bad, self.layout)
