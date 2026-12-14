"""Host-only checks. No real ADB or MTD operations."""

import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mainline import image, prepare, trial, upstream, verify
from rg500l import ROOT


class Upstream(unittest.TestCase):
    def test_tree(self):
        if not (upstream.HERE / "openwrt").is_dir():
            self.skipTest("Run make mainline-prepare to populate the pinned upstream tree")
        upstream.verify()

    def test_git_modes_and_links(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "file").write_bytes(b"abc")
            (root / "link").symlink_to("file")
            original = upstream.tree_hash(root)
            (root / "file").chmod(0o755)
            self.assertNotEqual(upstream.tree_hash(root), original)
            (root / "file").chmod(0o644)
            (root / "link").unlink()
            (root / "link").symlink_to("other")
            self.assertNotEqual(upstream.tree_hash(root), original)

    def test_pinned_inputs(self):
        records = prepare.entries()
        self.assertEqual(len(records), 108)
        for name, digest in records.items():
            self.assertTrue(all(url.startswith("https://") for url in prepare.urls(name)))
            self.assertEqual(len(digest), 64)
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "input"
            file.write_bytes(b"invalid")
            with self.assertRaises(ValueError):
                prepare.check(file, hashlib.sha256(b"valid").hexdigest())

    def test_overlay_preserves_board_config(self):
        with tempfile.TemporaryDirectory() as folder:
            dest, src = (Path(folder) / x for x in ("board", "new"))
            for top in (dest, src):
                (top / "etc/config").mkdir(parents=True)
                (top / "etc/config/uhttpd").write_text(top.name)
                (top / "etc/config/usb").write_text(top.name)
                (top / "etc/fstab").write_text(top.name)
                (top / "etc/banner").write_text(top.name)
            image.overlay(src, dest, upstream=True)
            self.assertEqual((dest / "etc/config/uhttpd").read_text(), "board")
            self.assertEqual((dest / "etc/config/usb").read_text(), "board")
            self.assertEqual((dest / "etc/fstab").read_text(), "board")
            self.assertEqual((dest / "etc/banner").read_text(), "new")

    def test_overlay_refuses_linked_parent(self):
        with tempfile.TemporaryDirectory() as folder:
            dest, src = (Path(folder) / x for x in ("board", "new"))
            dest.mkdir()
            (dest / "etc").symlink_to("..")
            (src / "etc").mkdir(parents=True)
            with self.assertRaises(ValueError):
                image.overlay(src, dest, upstream=True)


class BootControl(unittest.TestCase):
    def test_mirrors(self):
        data = bytearray(1048576)
        state = "0f0201000e060000"
        for offset in range(2048, len(data), 262144):
            data[offset : offset + 16] = bytes.fromhex("00414230ffffffff" + state)
        self.assertEqual(trial.decode_control(data), state)
        data[2048 + 262144 + 9] ^= 1
        with self.assertRaises(ValueError):
            trial.decode_control(data)
        with self.assertRaises(ValueError):
            trial.decode_control(data[:-1])

    def test_confirmed_a_only(self):
        for value in ("0f0001000e000100", "0f0201000e060000"):
            self.assertTrue(trial.can_update(value))
        for value in (
            trial.TRY,
            trial.B,
            "0f0000000e000100",
            "0f0201000e060002",
            "0f0201000e060000ff",
        ):
            self.assertFalse(trial.can_update(value))

    def test_no_write_if_attached(self):
        def reader(cmd):
            return {
                "cat /proc/cmdline": b"bootslot=a ubi.mtd=29",
                trial.devicecheck.LAYOUT: b"boot_a rootfs_sig_a rootfs_a 29 rootfs",
                "cat /sys/class/ubi/ubi*/mtd_num": b"29 42 48",
            }[cmd]

        with (
            patch.object(trial, "read", reader),
            patch.object(trial, "control", return_value="0f0201000e060000"),
            self.assertRaisesRegex(ValueError, "B attached"),
        ):
            trial.inactive()

    def test_counter_does_not_suppress_rollback(self):
        script = (upstream.HERE / "files/etc/init.d/rg500l_trial").read_text()
        # Invoke only the predicate with mock reads, never the writer or reboot.
        for state, expected in [
            ("0e0001000f050000", 0),
            (trial.TRY, 0),
            (trial.B, 1),
            ("0f0101000e060000", 1),
            ("0e0000000f010000", 1),
        ]:
            fake = """
state() { echo "00414230ffffffff$1STATE"; }
grep() { return 0; }
cat() { echo 42; }
pending
""".replace("$1STATE", state)
            self.assertEqual(
                subprocess.run(["/bin/sh", "-c", script + fake], check=False).returncode, expected
            )

    def test_unsafe_image_list(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "unexpected").symlink_to(ROOT / "README.md")
            with self.assertRaisesRegex(ValueError, "symlink"):
                verify.images(path)


class Acceptance(unittest.TestCase):
    def test_vendor_mounts(self):
        mounts = "\n".join(
            f"/dev/block/{dev} /mnt/vendor/{path} {fs} rw,relatime 0 0"
            for dev, path, fs in sorted(verify.VENDOR_MOUNTS)
        )
        verify.check_mounts(mounts, live=True)
        verify.check_mounts(mounts.replace("rw,relatime", "defaults"))
        for invalid in (
            "# empty fstab",
            mounts.replace("/dev/block/nvdata", "/dev/block/nvram"),
            mounts.replace("rw,", "ro,", 1),
            mounts.replace("yaffs2", "jffs2"),
            mounts + "\n" + mounts.splitlines()[0],
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                verify.check_mounts(invalid, live=True)

    def test_wan_routes(self):
        from mainline.accept import check_wan

        wan = {
            "up": True,
            "proto": "ql_datacall",
            "l3_device": "ccmni2",
            "ipv4-address": [{}],
            "ipv6-address": [{}],
            "dns-server": ["192.0.2.53"],
            "route": [{"target": "0.0.0.0", "mask": 0}, {"target": "::", "mask": 0}],
        }
        check_wan(wan)
        for key in ("up", "route", "dns-server", "ipv4-address", "ipv6-address"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check_wan({**wan, key: None if key == "up" else []})
        with self.assertRaises(ValueError):
            check_wan({**wan, "l3_device": "br-lan"})

    def test_cannot_confirm_on_link_failure(self):
        from mainline import accept

        with (
            patch.object(trial, "read", return_value=b"boot"),
            patch.object(trial, "control", return_value=trial.TRY),
            patch.object(trial, "check_running"),
            patch.object(trial, "run", return_value=""),
            patch.object(verify, "check_mounts"),
            patch.object(accept, "check_link", side_effect=ValueError) as link,
            patch.object(trial, "choose") as write,
        ):
            with self.assertRaises(ValueError):
                accept.accept(Path("."), "lan", "usb", True)
            link.assert_called_once_with("lan")
            write.assert_not_called()
