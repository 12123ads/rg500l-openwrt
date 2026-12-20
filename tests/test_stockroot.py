"""Focused checks for the offline stock 6.18.55 trial root assembly."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from firmware import WORK, stock618, stocktrial, stockroot

REAL_ROOT = WORK / "el2-fullruntime/.tmp-ota/root"
PREINIT_ASSET = stockroot._asset("preinit-mount-root").decode()
GUARD_SCRIPT = (PREINIT_ASSET[PREINIT_ASSET.index("stock_slot_log() {"):
                                PREINIT_ASSET.index("\ndo_mount_root() {")] +
                "\nstock_slot_guard\n")
PREINIT_BLOCK = b"""do_mount_root() {
\tmount_root start "$(compose_rootfs_mount_options)"
\tboot_run_hook preinit_mount_root
\t[ -f /sysupgrade.tgz -o -f /tmp/sysupgrade.tar ] && {
\t\techo "- config restore -"
\t\ttar xzf /sysupgrade.tgz
\t}
}
"""


class Fixture(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(dir=WORK)
        self.root = Path(self.folder.name) / "tree"
        for name in ("etc/rc.d", "etc/init.d", "lib/preinit", "sbin", "dev",
                     "usr/libexec"):
            (self.root / name).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.folder.cleanup()

    def write(self, name, data, mode=0o644):
        path = self.root / name
        path.write_bytes(data)
        path.chmod(mode)

    def links(self):
        (self.root / "etc/rc.d/S99zmtk_boot_done").symlink_to("../init.d/zmtk_boot_done")
        (self.root / "etc/rc.d/S001restore").symlink_to("../init.d/1restore")

    def test_retire_is_complete_and_idempotent(self):
        self.links()
        self.write("etc/init.d/zmtk_boot_done",
                   b"#!/bin/sh\nab_image_sync _b\ncheck_bootctrl\n", 0o755)
        self.write("etc/init.d/1restore",
                   b"#!/bin/sh\nCONFIG_FILE_TAR=/data/sysupgrade.tgz\ntar -xzf $CONFIG_FILE_TAR\n",
                   0o755)
        self.write("lib/preinit/80_mount_root", PREINIT_BLOCK)
        self.write("sbin/sysupgrade", b"#!/bin/sh\ninclude /lib/upgrade\nplatform_check_image\n",
                   0o755)
        self.write("sbin/upgraded", b"\x7fELF sysupgrade /lib/upgrade/stage2\n", 0o755)

        actions = stockroot.retire(self.root)
        self.assertEqual(actions, [
            "replace lib/preinit/80_mount_root without config restore",
            "replace sbin/sysupgrade with a fail-closed stub",
            "replace sbin/upgraded with a fail-closed stub",
            "remove etc/rc.d/S99zmtk_boot_done",
            "remove etc/rc.d/S001restore",
            "remove etc/init.d/zmtk_boot_done",
            "remove etc/init.d/1restore",
        ])
        for name in ("etc/rc.d/S99zmtk_boot_done", "etc/rc.d/S001restore",
                     "etc/init.d/zmtk_boot_done", "etc/init.d/1restore"):
            self.assertFalse(os.path.lexists(self.root / name), name)
        self.assertEqual((self.root / "lib/preinit/80_mount_root").read_bytes(),
                         stockroot._asset("preinit-mount-root"))
        self.assertEqual((self.root / "sbin/sysupgrade").read_bytes(),
                         stockroot._asset("sysupgrade"))
        self.assertEqual((self.root / "sbin/upgraded").read_bytes(),
                         stockroot._asset("upgraded"))
        self.assertEqual(stockroot.retire(self.root), [])

        (self.root / "lib/preinit/80_mount_root").write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            stockroot.retire(self.root)

    def test_manifest_tracks_metadata_and_content(self):
        self.write("etc/file", b"one", 0o640)
        (self.root / "etc/link").symlink_to("file")
        before = stockroot._manifest(self.root)
        (self.root / "etc/file").write_bytes(b"two")
        after = stockroot._manifest(self.root)
        with self.assertRaises(ValueError):
            stockroot._compare(before, after, set(), set())
        (self.root / "etc/file").chmod(0o600)
        after = stockroot._manifest(self.root)
        self.assertNotEqual(before["etc/file"], after["etc/file"])
        self.assertEqual(after["etc/link"][4], "file")

    def test_read_source_rejects_wrong_input(self):
        for data in (b"", b"hsqs" + b"\0" * 100):
            with self.assertRaises(ValueError):
                stockroot.read_source(data)

    def test_cli_build_uses_stocktrial_files_and_slot(self):
        files = {
            stocktrial.BINARY: (b"\x7fELF\x00trial", 0o755),
            stocktrial.INIT: (b"#!/bin/sh\nexit 0\n", 0o755),
        }
        with mock.patch.object(stocktrial, "files", return_value=files):
            extras = stockroot._stocktrial_extras()
        self.assertEqual([extra.path for extra in extras], list(stockroot.TRIAL_EXTRAS))
        self.assertEqual([extra.mode for extra in extras], [0o755, 0o755])
        result = subprocess.run(
            [sys.executable, "-B", "-m", "firmware.stockroot", "build", "--help"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        self.assertIn("--slot {a,b}", result.stdout)
        result = subprocess.run(
            [sys.executable, "-B", "-m", "firmware.stockroot", "check", "--help"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        self.assertIn("not a flashability claim", result.stdout)


    def test_extras_allowlist_and_install(self):
        allowed = stockroot.TRIAL_EXTRAS
        with self.assertRaises(ValueError):
            stockroot._normalize_extras(())
        before = stockroot._manifest(self.root)
        extras = [
            stockroot.Extra(allowed[0], b"\x7fELF\x00trial", 0o755),
            stockroot.Extra(allowed[1], b"#!/bin/sh\nexit 0\n", 0o755),
        ]
        with self.assertRaises(ValueError):
            stockroot._normalize_extras(extras[:1])
        with self.assertRaises(ValueError):
            stockroot._normalize_extras([extras[0],
                                         stockroot.Extra(Path("etc/other"),
                                                         b"#!x", 0o755)])
        with self.assertRaises(ValueError):
            stockroot._normalize_extras([extras[0],
                                         stockroot.Extra(allowed[1], b"", 0o755)])
        with self.assertRaises(ValueError):
            stockroot._normalize_extras([extras[0],
                                         stockroot.Extra(allowed[1], b"#!/bin/sh", 0o644)])
        with self.assertRaises(ValueError):
            stockroot._normalize_extras([extras[0],
                                         stockroot.Extra(allowed[1], b"not a script", 0o755)])
        normalized = stockroot._normalize_extras(extras)
        stockroot._install_extras(self.root, normalized)
        after = stockroot._manifest(self.root)
        report = stockroot._check_extras(self.root, normalized)
        self.assertEqual([item["path"] for item in report],
                         sorted(path.as_posix() for path in allowed))
        stockroot._compare(before, after, set(), set(),
                           {item.path.as_posix() for item in normalized})
        with self.assertRaises(ValueError):
            stockroot._compare(before, after, set(), set())
        with self.assertRaises(ValueError):
            stockroot._install_extras(self.root, normalized)

        existing = self.root / allowed[0]
        existing.unlink()
        (self.root / allowed[1]).unlink()
        existing.write_bytes(b"occupied")
        with self.assertRaises(ValueError):
            stockroot._install_extras(self.root, normalized)
        self.assertFalse((self.root / allowed[1]).exists())

        existing.unlink()
        stockroot._install_extras(self.root, normalized)
        (self.root / "etc/rc.d/S95done").write_bytes(b"original\n")
        stockroot._install_trial_links(self.root)
        for name in stockroot.TRIAL_LINKS:
            self.assertEqual(os.readlink(self.root / name), stockroot.TRIAL_RC_TARGET)
        self.assertLess(stockroot.TRIAL_RC.name, "S000mount_all")
        self.assertGreater(stockroot.TRIAL_READY.name, "S99zmtk_boot_done")
        trial = stockroot._check_trial_links(self.root)
        self.assertEqual([item["path"] for item in trial["links"]],
                         [name.as_posix() for name in stockroot.TRIAL_LINKS])
        self.assertEqual({item["target"] for item in trial["links"]},
                         {stockroot.TRIAL_RC_TARGET})
        with self.assertRaises(ValueError):
            stockroot._install_trial_links(self.root)
        after = stockroot._manifest(self.root)
        added = {item.path.as_posix() for item in normalized} | {
            name.as_posix() for name in stockroot.TRIAL_LINKS} | {"etc/rc.d/S95done"}
        stockroot._compare(before, after, set(), set(), added)

    def test_slot_marker_and_guard_order(self):
        extra, added = stockroot._install_slot(self.root, "a")
        self.assertEqual((self.root / stockroot.SLOT_MARKER).read_bytes(), b"a\n")
        self.assertEqual(added, ["etc/rg500l-stock", "etc/rg500l-stock/slot"])
        report = stockroot._check_slot(self.root, "a")
        self.assertEqual(report["mtd"], 29)
        with self.assertRaises(ValueError):
            stockroot._check_slot(self.root, "b")
        self.assertNotIn("RG_STOCK_SLOT_BASE", PREINIT_ASSET)
        self.assertLess(PREINIT_ASSET.index("if ! stock_slot_guard; then"),
                        PREINIT_ASSET.index("mount_root start"))
        self.assertNotIn("mount_root start", PREINIT_ASSET.split("stock_slot_guard() {", 1)[0])

    def test_preinit_guard_accepts_only_matching_slot(self):
        base = Path(self.folder.name) / "guard"
        cmdline = "console=ttyS0 bootslot=a ubi.mtd=29 root=/dev/ubiblock0_0 loglevel=8"
        self.make_guard(base, "a", 29, cmdline)
        self.assertEqual(self.run_guard(base), 0)

        self.make_guard(base, "b", 42,
                        "bootslot=b ubi.mtd=42 root=/dev/ubiblock0_0")
        self.assertEqual(self.run_guard(base), 0)

        cases = [
            ("a", 29, "bootslot=b ubi.mtd=29 root=/dev/ubiblock0_0"),
            ("a", 29, "bootslot=a bootslot=a ubi.mtd=29 root=/dev/ubiblock0_0"),
            ("a", 29, "bootslot=a ubi.mtd=42 root=/dev/ubiblock0_0"),
            ("a", 29, "bootslot=a ubi.mtd=29 root=/dev/ubiblock1_0"),
            ("b", 42, "bootslot=b ubi.mtd=29 root=/dev/ubiblock0_0"),
        ]
        for slot, mtd, line in cases:
            with self.subTest(line=line):
                self.make_guard(base, slot, mtd, line)
                self.assertNotEqual(self.run_guard(base), 0)

        self.make_guard(base, "a", 29,
                        "bootslot=a ubi.mtd=29 root=/dev/ubiblock0_0")
        (base / "proc/device-tree/chosen/rg500l,stock-slot").write_bytes(b"b\0")
        self.assertNotEqual(self.run_guard(base), 0)

        self.make_guard(base, "a", 29,
                        "bootslot=a ubi.mtd=29 root=/dev/ubiblock0_0")
        (base / "sys/class/ubi/ubi0/mtd_num").write_text("42\n")
        self.assertNotEqual(self.run_guard(base), 0)

        self.make_guard(base, "a", 29,
                        "bootslot=a ubi.mtd=29 root=/dev/ubiblock0_0")
        (base / "sys/class/ubi/ubi1").mkdir()
        (base / "sys/class/ubi/ubi1/mtd_num").write_text("29\n")
        self.assertNotEqual(self.run_guard(base), 0)

    def make_guard(self, base, slot, mtd, cmdline):
        shutil.rmtree(base, ignore_errors=True)
        (base / "etc/rg500l-stock").mkdir(parents=True)
        (base / "dev").mkdir()
        (base / "etc/rg500l-stock/slot").write_text(slot + "\n")
        (base / "proc/device-tree/chosen").mkdir(parents=True)
        (base / "proc/device-tree/chosen/rg500l,stock-slot").write_bytes(
            slot.encode() + b"\0")
        (base / "proc/cmdline").write_text(cmdline + "\n")
        (base / "sys/class/ubi/ubi0").mkdir(parents=True)
        (base / "sys/class/ubi/ubi0/mtd_num").write_text(str(mtd) + "\n")
        (base / "sys/class/ubi/ubi0_0").mkdir()
        (base / "sys/class/ubi/ubi0_0/name").write_text("rootfs\n")
        (base / "sys/class/ubi/ubi0_1").mkdir()
        (base / "sys/class/ubi/ubi0_1/name").write_text("rootfs_data\n")

    def run_guard(self, base):
        script = Path(self.folder.name) / "guard.sh"
        text = GUARD_SCRIPT
        for absolute in ("/etc/rg500l-stock/slot", "/proc/cmdline",
                         "/proc/device-tree", "/sys/class/ubi", "/dev/kmsg"):
            text = text.replace(absolute, str(base) + absolute)
        script.write_text(text)
        return subprocess.run(["sh", str(script)], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE).returncode


@unittest.skipUnless(REAL_ROOT.is_dir(), "needs the extracted fixed 500L root")
class RealRoot(unittest.TestCase):
    def test_retirement_and_rejections(self):
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            tree = Path(folder) / "tree"
            subprocess.run(["cp", "-a", "--reflink=auto", str(REAL_ROOT), str(tree)],
                           check=True)
            actions = stockroot.retire(tree)
            self.assertIn("remove etc/rc.d/S99zmtk_boot_done", actions)
            report = stockroot.check_tree(tree, selector="rootfs_data")
            self.assertEqual(report["status"], "offline-root")
            self.assertFalse(report["flashable"])
            self.assertEqual(report["root"]["modules"], stock618.MODULE_COUNT)
            self.assertEqual(report["root"]["packages"], stock618.PACKAGE_COUNT)
            self.assertEqual(report["fstools"]["selector"], "rootfs_data")
            self.assertFalse(report["fstools"]["media_verified"])
            self.assertIn("70_initramfs_test", report["fstools"]["pre_mount_root_hooks"])
            self.assertTrue(report["blockers"])
            stockroot._install_slot(tree, "a")
            with_slot = stockroot.check_tree(tree, selector="rootfs_data", slot="a")
            self.assertEqual(with_slot["slot"]["mtd"], 29)
            self.assertEqual((tree / stockroot.SLOT_MARKER).read_bytes(), b"a\n")

            marker = tree / "etc/init.d/peer-repair"
            marker.write_bytes(b"#!/bin/sh\nab_image_sync _b\n")
            with self.assertRaises(ValueError):
                stockroot.check_tree(tree, selector="rootfs_data")
            marker.unlink()

            preinit = tree / "lib/preinit/80_mount_root"
            preinit.write_bytes(stockroot._asset("preinit-mount-root") +
                                b"\n# /data/sysupgrade.tgz\n")
            with self.assertRaises(ValueError):
                stockroot.check_tree(tree, selector="rootfs_data")


@unittest.skipUnless(stock618.OTA.is_file(), "needs the fixed 500L OTA")
class BootSelector(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = stock618.inspect()

    def test_selector_is_rootfs_data(self):
        self.assertEqual(stockroot._boot_selector(self.release), "rootfs_data")


@unittest.skipUnless(os.environ.get("RG_STOCKROOT_BUILD") == "1",
                     "set RG_STOCKROOT_BUILD=1 for the full offline build")
class Build(unittest.TestCase):
    def test_fixed_ota_build(self):
        binary = os.environ.get("RG_STOCK_TRIAL_BIN")
        init = os.environ.get("RG_STOCK_TRIAL_INIT")
        if not binary or not init or not Path(binary).is_file() or not Path(init).is_file():
            self.skipTest("set RG_STOCK_TRIAL_BIN and RG_STOCK_TRIAL_INIT")
        extras = [
            stockroot.Extra(stockroot.TRIAL_EXTRAS[0], Path(binary).read_bytes(), 0o755),
            stockroot.Extra(stockroot.TRIAL_EXTRAS[1], Path(init).read_bytes(), 0o755),
        ]
        with tempfile.TemporaryDirectory(dir=WORK) as folder:
            output = Path(folder) / "trial.sqfs"
            report = stockroot.build(output, extras=extras)
            self.assertEqual(report["slot"]["slot"], "a")
            self.assertEqual([item["target"] for item in report["trial"]["links"]],
                             [stockroot.TRIAL_RC_TARGET] * 2)
            self.assertFalse(report["flashable"])
            self.assertEqual(report["status"], "offline-root")
            self.assertTrue(output.is_file())
            self.assertGreaterEqual(report["output"]["lebs"], 1)
            self.assertEqual(report["fstools"]["selector"], "rootfs_data")


if __name__ == "__main__":
    unittest.main()
