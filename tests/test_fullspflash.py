import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from firmware import mtdpolicy, root, ubi, upgrade
from firmware.full import spflash
from firmware.fullimage import Layout

FACTORY = os.environ.get("FACTORY")


class Package(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.out = self.base / "package"
        roles = ("boot_a", "rootfs_sig_a", "rootfs_a")
        parts = tuple((*p, p[0] in roles) for p in mtdpolicy.geometry())
        names = [p[0] for p in parts]
        self.layout = Layout("cyber,rg500l-eu-aa", "mediatek/mt6890", parts,
                             *map(names.index, roles), ubi.PAGE, ubi.PEB, root.BAD_PEBS)
        self.boot = b"offline payload"

    def test_reject_before_publish(self):
        for layout in (replace(self.layout, board="wrong"),
                       replace(self.layout, boot_index=self.layout.sig_index,
                               sig_index=self.layout.boot_index)):
            with self.assertRaises(ValueError):
                spflash.create(self.out, self.boot, self.base, layout)
        self.base.chmod(0o755)
        with self.assertRaises(ValueError):
            spflash.create(self.out, self.boot, self.base, self.layout)
        self.base.chmod(0o700)
        (self.base / spflash.SCATTER).write_bytes(b"<root/>")
        with self.assertRaises(ValueError):
            spflash.create(self.out, self.boot, self.base, self.layout)
        self.assertFalse(self.out.exists())

    @unittest.skipUnless(FACTORY, "set FACTORY to the pinned vendor scatter and DA directory")
    def test_only_boot(self):
        factory = Path(FACTORY)
        spflash.create(self.out, self.boot, factory, self.layout)
        with self.assertRaises(FileExistsError):
            spflash.create(self.out, b"other", factory, self.layout)
        commands = ET.parse(self.out / "write.xml").find("commands")
        self.assertEqual([c.tag for c in commands], ["WRITE-PARTITIONS"])
        self.assertEqual([(p.get("name"), p.text) for p in commands.iter("pt")],
                         [("boot_a", "/package/boot-verified.img")])
        rows = ET.parse(self.out / spflash.SCATTER).findall("storage_type/partition_index")
        self.assertEqual([r.findtext("partition_name") for r in rows
                          if r.findtext("file_name") != "NONE" or r.findtext("is_download") != "false"],
                         ["boot_a"])
        self.assertEqual(rows[self.layout.boot_index].findtext("is_download"), "true")
        for item in [*self.out.glob("*"), *(self.out / "download_agent").glob("*")]:
            if item.is_file():
                original = item.read_bytes()
                item.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
                with self.assertRaises(ValueError):
                    spflash.verify(self.out, self.boot, self.layout)
                item.write_bytes(original)
        extra = self.out / "misc"
        extra.write_bytes(b"extra")
        with self.assertRaises(ValueError):
            spflash.verify(self.out, self.boot, self.layout)
        extra.unlink()
        boot = self.out / upgrade.BOOT
        copy = self.base / "copy"
        os.link(boot, copy)
        with self.assertRaises(ValueError):
            spflash.verify(self.out, self.boot, self.layout)
        boot.unlink()
        boot.symlink_to(copy)
        with self.assertRaises(ValueError):
            spflash.verify(self.out, self.boot, self.layout)
