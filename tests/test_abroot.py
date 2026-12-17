"""Offline model 8 root assembly and target UBI tools."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import WORK, abrelease, abtools, dual, native, ubi, ubiprobe, upgrade
from firmware.full import install


class ReleaseRoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_identity_gate(self):
        script = (native.SRC / "ab-identity").read_text()
        before, _ = script.split("    /rom/lib/rg500l/ab-config restore\n")
        # Run the real gate in a private tree, with no network or UCI access.
        script = before + "    /rom/lib/rg500l/ab-config restore\n)\nboot\n"
        script = script.replace("/rom/", "./rom/").replace("/tmp/", "./tmp/")
        script = script.replace("/proc/", "./proc/").replace(' "/etc/', ' "./etc/')
        rom = self.folder / "rom/etc/rg500l"
        rom.mkdir(parents=True)
        (self.folder / "etc").symlink_to("rom/etc")
        (rom / "model").write_bytes(abrelease.MODEL)
        (rom / "maintenance.pub").write_bytes(b"test\n")
        action = self.folder / "proc/device-tree/chosen/rg500l,action"
        action.parent.mkdir(parents=True)
        config = self.folder / "rom/lib/rg500l/ab-config"
        install.put(config, b'#!/bin/sh\n[ "$1" = restore ]\n', 0o700)

        def accepted(cmdline):
            (self.folder / "proc/cmdline").write_text(cmdline + "\n")
            return subprocess.run(["sh"], cwd=self.folder, input=script.encode(),
                                  stderr=subprocess.PIPE, timeout=5).returncode == 0

        for slot in "ab":
            (rom / "release").write_bytes(abrelease.marker(8, "cd" * 16, slot))
            action.write_bytes(b"ab-" + slot.encode() + b"\0")
            self.assertTrue(accepted("bootslot=" + slot))
            self.assertFalse(accepted("bootslot=a bootslot=b"))
            self.assertFalse(accepted("bootslot=" + ("b" if slot == "a" else "a")))
            action.write_bytes(b"ab-rollback\0")
            self.assertFalse(accepted("bootslot=" + slot))
            state = self.folder / "tmp/rg500l-resident-state"
            state.write_text("pending\n")
            self.assertEqual(accepted("bootslot=" + slot), slot == "a")
            state.unlink()
        action.write_bytes(b"ab-b\0")
        config.unlink()
        self.assertFalse(accepted("bootslot=b"))

    def test_target_tools(self):
        for name, (data, mode) in abtools.files().items():
            install.put(self.folder / name, data, mode)
        private = self.folder / abtools.PREFIX
        cc, _ = ubiprobe.toolchain()
        runtime = cc.parent.parent / "lib"

        def run(name, *args):
            subprocess.run(["qemu-aarch64", runtime / "libc.so", "--library-path",
                            f"{private}/lib:{runtime}", private / "bin" / name, *args],
                           cwd=self.folder, check=True, timeout=30)

        (self.folder / "seed").mkdir()
        (self.folder / "seed/config").write_bytes(b"retained")
        run("mkfs.ubifs", "-m", "4096", "-e", "253952", "-c", "915", "-r", "seed", "-o", "data")
        (self.folder / "root").write_bytes(b"x" * (25 * ubi.LEB))
        (self.folder / "volumes").write_text("".join(
            f"[{name}]\nmode=ubi\nimage={source}\nvol_id={number}\nvol_type=dynamic\n"
            f"vol_name={name}\nvol_size={size * ubi.LEB}\n"
            for number, name, source, size in [(0, "rootfs", "root", 25),
                                               (1, "rootfs_data", "data", 915)]))
        run("ubinize", "-p", "262144", "-m", "4096", "-O", "4096", "-Q", "42",
            "-o", "media", "volumes")
        media = (self.folder / "media").read_bytes()
        self.assertEqual(media[:4], b"UBI#")
        self.assertEqual(media[27 * 262144 + 4096:27 * 262144 + 4108],
                         b"UBI!\x01\x01\x00\x00\x00\x00\x00\x01")
        self.assertEqual(media[27 * 262144 + 8192:28 * 262144],
                         (self.folder / "data").read_bytes()[:ubi.LEB])

    @unittest.skipUnless(os.getenv("RG_CELLULAR_PACKAGE"), "requires local signed cellular input")
    def test_assembly(self):
        _, squash, _ = dual.components(Path(os.environ["RG_CELLULAR_PACKAGE"]))
        public = self.folder / "test.pub"
        subprocess.run([upgrade.USIGN, "-G", "-p", public, "-s", self.folder / "test.sec"],
                       check=True)
        daemon = native.procd(self.folder)
        cc, env = ubiprobe.toolchain()
        binary = self.folder / "manager"
        subprocess.run([cc, "-Os", "-s", "-x", "c", "-", "-o", binary], env=env, check=True,
                       input=b"int main(void) { return 1; }")
        from firmware import abbuild
        extras = abbuild.scripts() | {"usr/sbin/rg-ab": (binary.read_bytes(), 0o700)}
        shadow = native.candidate_shadow(squash)
        batch = "ab" * 16
        for slot in "ab":
            stage = self.folder / slot
            stage.mkdir()
            result = native.build_release_root(stage, squash, public, daemon, slot, 8, batch,
                                               shadow, extras=extras)
            with upgrade.memory(result) as fd:
                self.assertEqual(native.check_release_root(fd, public, abrelease.marker(8, batch, slot)),
                                 shadow)
                with self.assertRaises(ValueError):
                    native.check_release_root(fd, public, abrelease.marker(9, batch, slot))
        legacy = self.folder / "legacy"
        legacy.mkdir()
        extras["lib/rg500l/ab-config-data"] = (b"#!/rom/bin/sh\nexit 1\n", 0o700)
        result = native.build_release_root(legacy, squash, public, daemon, "a", 8, batch,
                                           shadow, extras=extras)
        with upgrade.memory(result) as fd, self.assertRaisesRegex(ValueError, "ab-config-data"):
            native.check_release_root(fd, public, abrelease.marker(8, batch, "a"))
