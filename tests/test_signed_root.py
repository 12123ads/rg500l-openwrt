"""Inspect small SquashFS images without a device, private factory dump or target build."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, abrelease, abtools, adb, disk, root, upgrade


SCRIPT = b"#!/bin/sh\n# archived release\nexit 37\n"
ARM64 = b"\x7fELF\x02\x01\x01".ljust(18, b"\0") + b"\xb7\0"
PROCD = ARM64 + (b"/rom/lib/rg500l/download-check\0reboot_download\0rg500l-download-started\0"
                 b"/sbin/upgraded\0UPGRADE_OPT_\0")
SHADOW = b"root:$6$fixture$" + b"." * 86 + b":0:0:99999:7:::\n"


class SignedRoot(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.tree = self.folder / "root"
        self.enterContext(patch.object(disk, "TARGET_ROOT", self.folder / "absent"))
        self.public = self.folder / "maintenance.pub"
        self.public.write_bytes(b"fixture key A\n")
        self.expected = abrelease.marker(38, "ab" * 16, "a")
        files = dict.fromkeys((*disk.REQUIRED, *disk.STOCK, "etc/init.d/rg-ab",
                               "lib/rg500l/download-check", adb.INIT, adb.GADGET), (SCRIPT, 0o755))
        for name in abtools.PROGRAMS:
            files[f"{abtools.PREFIX}/bin/{name}"] = (ARM64, 0o755)
        files["lib/preinit/02_default_set_state"] = (SCRIPT, 0o644)
        files.update({
            "etc/rg500l/model": (abrelease.MODEL, 0o600),
            "etc/rg500l/release": (self.expected, 0o444),
            "etc/rg500l/maintenance.pub": (self.public.read_bytes(), 0o444),
            "usr/sbin/rg-ab": (ARM64, 0o700),
            "lib/upgrade/platform.sh": (b"archived_platform_check() { return 1; }\n", 0o644),
            "etc/uci-defaults/99-rg500l-ppe": (SCRIPT, 0o644),
            "sbin/procd": (PROCD, 0o755),
            "etc/shadow": (SHADOW, 0o600),
            adb.USB: (adb.USB_CONFIG, 0o644),
        })
        for name in disk.MODULE_PATHS:
            files[name] = (ARM64 + b"\0vermagic=6.18.67 SMP mod_unload aarch64\0", 0o644)
        # Supply fixture binaries and their pins. The reader still hashes extracted bytes.
        pins = {}
        for name, (source, _) in adb.FACTORY.items():
            data = source.encode("ascii")
            pins[name] = (source, hashlib.sha256(data).hexdigest())
            files[name] = (data, 0o755 if name == adb.DAEMON else 0o644)
        self.enterContext(patch.dict(adb.FACTORY, pins))
        for name, (data, mode) in files.items():
            upgrade.put(self.tree / name, data, mode)
        for name in disk.TOOL_DIRS:
            folder = self.tree / name
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o755)
        (self.tree / "etc/rc.d").mkdir()
        for name, target in (disk.LINKS | {"etc/rc.d/S13rg-usb": "../init.d/rg-usb"}).items():
            (self.tree / name).symlink_to(target)

    def squash(self):
        image = self.folder / "root.sqfs"
        subprocess.run([root._tool("mksquashfs4"), self.tree, image, "-noappend", "-all-root",
                        "-comp", "xz", "-processors", "1", "-no-progress"],
                       stdout=subprocess.DEVNULL, check=True)
        return image

    def check(self):
        with self.squash().open("rb") as image:
            return disk.check_signed_root(image.fileno(), self.public, self.expected)

    def test_archived_scripts_without_build_inputs(self):
        with self.squash().open("rb") as image:
            with self.assertRaisesRegex(ValueError, "stale USB script"):
                adb.check_root(image.fileno())
            missing = {name: self.folder / "absent" / name for name in adb.SCRIPTS}
            with patch.dict(adb.SCRIPTS, missing):
                self.assertEqual(disk.check_signed_root(image.fileno(), self.public, self.expected), SHADOW)

    def test_expected_key_and_release(self):
        other = self.folder / "other.pub"
        other.write_bytes(b"fixture key B\n")
        with self.squash().open("rb") as image:
            with self.assertRaisesRegex(ValueError, "changed installed file: etc/rg500l/maintenance.pub"):
                disk.check_signed_root(image.fileno(), other, self.expected)
            for serial, batch, slot in ((39, "ab" * 16, "a"), (38, "ba" * 16, "a"), (38, "ab" * 16, "b")):
                with self.subTest(serial=serial, batch=batch, slot=slot), self.assertRaisesRegex(
                        ValueError, "changed installed file: etc/rg500l/release"):
                    disk.check_signed_root(image.fileno(), self.public, abrelease.marker(serial, batch, slot))

    def test_forbidden_files(self):
        for name, error in (("etc/rg500l-trial", "local identity or trial code"),
                            ("etc/dropbear/authorized_keys", "local identity or trial code"),
                            (adb.OBSOLETE[0], "stale diagnostic service")):
            path = self.tree / name
            upgrade.put(path, b"old\n")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, error):
                self.check()
            path.unlink()

    def test_required_file_and_links(self):
        for name in ("etc/rc.d/S99rg-ab", "etc/rc.d/S13rg-usb"):
            path = self.tree / name
            target = path.readlink()
            path.unlink()
            path.symlink_to("../init.d/other")
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "unexpected .* link"):
                self.check()
            path.unlink()
            path.symlink_to(target)
        for name in ("lib/preinit/02_default_set_state", *(f"{abtools.PREFIX}/bin/{p}" for p in abtools.PROGRAMS)):
            path = self.tree / name
            data, mode = path.read_bytes(), path.stat().st_mode & 0o777
            path.unlink()
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "missing " + name):
                self.check()
            upgrade.put(path, data, mode)
        (self.tree / "usr/sbin/dropbear").unlink()
        with self.assertRaisesRegex(ValueError, "missing usr/sbin/dropbear"):
            self.check()

    def test_permissions(self):
        for name, mode, error in (("usr/sbin/rg-ab", 0o755, "manager permissions"),
                                  ("usr/lib/rg-ab/bin", 0o775, "tool directory permissions"),
                                  ("lib/rg500l/download-check", 0o644, "not executable"),
                                  (adb.GADGET, 0o644, "not executable"),
                                  ("etc/shadow", 0o644, "invalid release login")):
            path = self.tree / name
            original = path.stat().st_mode & 0o777
            path.chmod(mode)
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, error):
                self.check()
            path.chmod(original)

    def test_invalid_contents(self):
        for name, data, error in (("etc/rg500l/model", b"cellular\ngeneric\n7\n", "changed installed file"),
                                  ("sbin/procd", PROCD[1:], "expected little-endian ELF64 AArch64"),
                                  ("sbin/procd", PROCD[:-1], "missing guarded native procd handler"),
                                  ("lib/modules/6.18.67/nf_flow_table.ko", ARM64 + b"vermagic=6.18.66 ",
                                   "wrong module ABI"),
                                  ("etc/shadow", b"root:!:0:0:99999:7:::\n", "invalid release login"),
                                  (adb.DAEMON, b"changed binary", "wrong USB input"),
                                  (adb.USB, adb.USB_CONFIG.replace(b"'1'", b"'0'"), "ADB service disabled")):
            path = self.tree / name
            original = path.read_bytes()
            path.write_bytes(data)
            with self.subTest(name=name, error=error), self.assertRaisesRegex(ValueError, error):
                self.check()
            path.write_bytes(original)

    def test_new_build_compares_installed_package(self):
        for name, source in adb.SCRIPTS.items():
            (self.tree / name).write_bytes(source.read_bytes())
        package_file = "etc/config/fixture"
        upgrade.put(self.folder / "packages/example/files" / package_file, b"packaged\n")
        installed = self.tree / package_file
        upgrade.put(installed, b"version A\n")
        with self.squash().open("rb") as image, patch.object(disk, "HERE", self.folder), \
                patch.object(disk, "TARGET_ROOT", self.tree):
            self.assertEqual(disk.check_release_root(image.fileno(), self.public, self.expected, {}), SHADOW)
            installed.write_bytes(b"version B\n")
            with self.assertRaisesRegex(ValueError, "changed installed file: etc/config/fixture"):
                disk.check_release_root(image.fileno(), self.public, self.expected, {})
