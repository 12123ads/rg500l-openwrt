"""Offline model 8 root assembly and target UBI tools."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from firmware import HERE, WORK, abrelease, abtools, image, ubi, upgrade


class ReleaseRoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_identity_gate(self):
        script = ((HERE / "files") / "etc/init.d/rg-identity").read_text()
        # Run the real gate in a private tree; only the release manager, the
        # nft ruleset and the shared identity helper are stubbed.
        script = script.replace("/rom/", "./rom/").replace("/tmp/", "./tmp/")
        script = script.replace("/proc/", "./proc/").replace("/overlay/", "./overlay/")
        script = script.replace(' "/etc/', ' "./etc/')
        script += "\nboot\n"
        rom = self.folder / "rom"
        etc = rom / "etc/rg500l"
        etc.mkdir(parents=True)
        (self.folder / "etc").symlink_to("rom/etc")
        (etc / "model").write_bytes(abrelease.MODEL)
        (etc / "maintenance.pub").write_bytes(b"test\n")
        action = self.folder / "proc/device-tree/chosen/rg500l,action"
        action.parent.mkdir(parents=True)
        applied = self.folder / "overlay/rg-ab/applied"
        applied.parent.mkdir(parents=True)
        upgrade.put(applied, b'batch 0\n', 0o600)
        upgrade.put(rom / "usr/sbin/rg-ab", b'#!/bin/sh\nexit 0\n', 0o700)
        upgrade.put(rom / "lib/rg500l/config.sh", b'rg_identity() { return 0; }\n', 0o644)
        upgrade.put(self.folder / "bin/nft", b'#!/bin/sh\nexit 0\n', 0o755)

        def accepted(cmdline):
            (self.folder / "proc/cmdline").write_text(cmdline + "\n")
            env = dict(os.environ, PATH=str(self.folder / "bin") + ":" + os.environ["PATH"])
            return subprocess.run(["sh"], cwd=self.folder, input=script.encode(), env=env,
                                  stderr=subprocess.PIPE, timeout=5).returncode == 0

        for slot in "ab":
            (etc / "release").write_bytes(abrelease.marker(10, "cd" * 16, slot))
            action.write_bytes(b"ab-" + slot.encode() + b"\0")
            self.assertTrue(accepted("bootslot=" + slot))
            self.assertFalse(accepted("bootslot=a bootslot=b"))
            self.assertFalse(accepted("bootslot=" + ("b" if slot == "a" else "a")))
            action.write_bytes(b"ab-rollback\0")
            self.assertFalse(accepted("bootslot=" + slot))
            state = self.folder / "tmp/rg500l-resident-state"
            state.write_text("pending\n")
            self.assertFalse(accepted("bootslot=" + slot))
            state.unlink()
            (etc / "model").write_bytes(b"cellular\ngeneric\n7\n")
            self.assertFalse(accepted("bootslot=" + slot))
            (etc / "model").write_bytes(abrelease.MODEL)
            applied.write_bytes(b"")
            self.assertFalse(accepted("bootslot=" + slot))
            applied.write_bytes(b'batch 0\n')
        for slot in "ab":
            (etc / "release").write_bytes(abrelease.marker(39, "cd" * 16, slot))
            action.write_bytes(b"ab-" + slot.encode() + b"\0")
            med = action.with_name("rg500l,med-resident")
            self.assertFalse(accepted("bootslot=" + slot))
            med.write_bytes(b"")
            self.assertTrue(accepted("bootslot=" + slot))
            med.write_bytes(b"enabled")
            self.assertFalse(accepted("bootslot=" + slot))
            for serial in (38, 40):
                med.write_bytes(b"")
                (etc / "release").write_bytes(abrelease.marker(serial, "cd" * 16, slot))
                self.assertFalse(accepted("bootslot=" + slot))
                med.unlink()
                self.assertTrue(accepted("bootslot=" + slot))
        action.write_bytes(b"ab-b\0")
        (etc / "release").write_bytes(abrelease.marker(10, "cd" * 16, "b"))
        upgrade.put(rom / "usr/sbin/rg-ab", b'#!/bin/sh\nexit 1\n', 0o700)
        self.assertFalse(accepted("bootslot=b"))

    def test_target_tools(self):
        for name, (data, mode) in abtools.files().items():
            upgrade.put(self.folder / name, data, mode)
        private = self.folder / abtools.PREFIX
        cc, _ = image.toolchain()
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
