"""Offline checks for the single-slot release format."""
from dataclasses import replace
from copy import copy
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from firmware import fullimage as full, ubi, upgrade


class Layout(unittest.TestCase):
    def test_baseline(self):
        layout = full.load_layout()
        self.assertEqual([row[0] for row in layout.parts if row[3]],
                         ["boot_a", "rootfs_sig_a", "rootfs_a"])
        for idx, name in ((layout.boot_index, "boot_a"), (layout.sig_index, "rootfs_sig_a"),
                          (layout.ubi_index, "rootfs_a")):
            self.assertEqual(layout.parts[idx][0], name)
        self.assertNotEqual(layout.digest, full.simulation_layout().digest)
        self.assertEqual(layout.capacity(812 * ubi.LEB), (812, 128))

    def test_table(self):
        layout = full.simulation_layout()
        self.assertIn(layout.digest, layout.header())
        self.assertNotEqual(layout.digest, replace(layout, sig_index=2, boot_index=1).digest)
        self.assertEqual(layout.capacity(812 * ubi.LEB), (812, 128))
        with self.assertRaises(ValueError):
            layout.capacity(812 * ubi.LEB + 1)
        first, *rest = layout.parts
        for row in (first[:3] + (False,), (rest[0][0], *first[1:]),
                    (first[0], 1, *first[2:]), (*first[:2], 123, True),
                    (*first[:2], 2 << 30, True)):
            with self.assertRaises(ValueError):
                replace(layout, parts=(row, *rest))
        for index in (-1, 0, 1, 4, True):
            with self.assertRaises(ValueError):
                replace(layout, boot_index=index)


class Bundle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_fullinputs import make_root
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.tmp = Path(scratch.name)
        cls.secret = cls.tmp / "secret"
        cls.public = cls.tmp / "public"
        cls.wrong = cls.tmp / "wrong"
        for priv, pub in ((cls.secret, cls.public), (cls.tmp / "other", cls.wrong)):
            full.run("usign", "-G", "-s", priv, "-p", pub)
        cls.layout = full.simulation_layout()
        cls.boot = (full.WORK / "sim/linux/arch/arm64/boot/Image").read_bytes()
        with full.workspace(cls.public, cls.tmp) as (folder, pub):
            cls.squash = make_root(folder, pub)
        cls.sig = upgrade.sign(cls.squash.ljust(cls.layout.capacity(len(cls.squash))[0] *
                                                ubi.LEB, b"\xff"), cls.secret)
        cls.out = cls.tmp / "sysupgrade.bin"
        cls.digest = full.publish(cls.out, cls.secret, cls.public, cls.layout,
                                  cls.boot, cls.sig, cls.squash)
        cls.raw = cls.out.read_bytes()
        cls.signed, _ = full.split(cls.raw, 0)
        cls.tar, cls.info = full.split(cls.signed, 1)

    def check(self, raw, key=None):
        with full.workspace(key or self.public, self.tmp) as (folder, pub):
            path = folder / "candidate"
            path.write_bytes(raw)
            return full.verify_file(path, pub, self.layout)

    def resign(self, tar, info):
        with full.workspace(self.public, self.tmp) as (folder, pub):
            path = folder / "candidate"
            path.write_bytes(tar)
            full.seal(folder, path, info, self.secret, pub)
            return path.read_bytes()

    def test_success(self):
        self.assertEqual(self.check(self.raw), self.digest)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)
        self.assertEqual(full.run("fwtool", "-i", "-", self.out), self.info)
        self.assertEqual(full.members(self.tar, self.layout), (self.boot, self.sig, self.squash))
        with self.assertRaises(ValueError):
            full.publish(self.out, self.secret, self.public, self.layout, self.boot, self.sig, self.squash)

    def test_signature(self):
        with self.assertRaises(subprocess.CalledProcessError):
            self.check(self.raw, self.wrong)
        for data in (self.signed, self.raw[:-1], self.raw + b"\0", self.boot,
                     b"rg500l-upgrade-v1", self.raw[:700] + b"x" + self.raw[701:]):
            with self.assertRaises(ValueError):
                self.check(data)

    def test_signed_mismatch(self):
        for path in ("supported_devices", "version.revision", "rg500l.layout_sha256",
                     "rg500l.unit_sha256", "rg500l.kernel_sha256", "rg500l.root_lebs"):
            obj = json.loads(self.info)
            parent, _, key = path.rpartition(".")
            (obj[parent] if parent else obj)[key] = "invalid"
            info = (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()
            with self.assertRaises(ValueError):
                self.check(self.resign(self.tar, info))
        wrong = upgrade.sign(b"other", self.secret)
        with self.assertRaises(ValueError):
            self.check(self.resign(self.tar.replace(self.sig, wrong), self.info))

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
                self.check(self.resign(changed, self.info))
        for bad in (self.tar + bytes(10240), self.tar[:-1] + b"x",
                    self.tar[:1200] + b"x" + self.tar[1201:]):
            with self.assertRaises(ValueError):
                self.check(self.resign(bad, self.info))
