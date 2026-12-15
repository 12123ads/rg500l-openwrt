import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from firmware import bench, exercise


class Bench(unittest.TestCase):
    def test_pstore_old_record_and_current_console(self):
        old = b"Oops: old record\n"
        previous = hashlib.sha256(old).digest()
        with tempfile.TemporaryDirectory() as tmp, patch("builtins.print"):
            for dmesg, console, faults in (
                (old, b"trial timeout", []),
                (old, b"[ 0.01] ramoops: using module parameters", []),
                (old, b"ramoops: enabled\n[ 1.2] Oops: 96000004", ["console"]),
                (old, b"<1>oops: chipid hidden", ["console"]),
                (old, b"NETDEV WATCHDOG: eth1", ["console"]),
                (b"Oops: new\nchipid hidden", b"", ["dmesg"]),
                (b"", b"Kernel panic", ["console"]),
            ):
                with self.subTest(faults=faults), patch.object(
                        bench, "pstore_record", side_effect=[dmesg,console]):
                    self.assertEqual(bench.capture(Path(tmp), previous), faults)
                    self.assertNotIn(b"hidden", (Path(tmp)/"dmesg.log").read_bytes())

    def test_both_route_families_required(self):
        routes = "v4 ccmni1\nv6 ccmni1\nv6 ccmni1\nPASS"
        self.assertTrue(exercise.valid_routes(routes, "ccmni1"))
        for bad in ("v4 ccmni1\nPASS", "v6 ccmni1\nPASS", routes.replace("PASS",""),
                    routes+"\nv6 ccmni2", routes.replace("v4 ccmni1","v4 ccmni0")):
            self.assertFalse(exercise.valid_routes(bad, "ccmni1"))

    def test_https_uses_trial_dns(self):
        with patch.object(exercise.subprocess, "run") as dig:
            dig.return_value.returncode = 0
            dig.return_value.stdout = "cdn.example.\n192.168.0.1\n1.1.1.1\n"
            self.assertEqual(exercise.dns_addresses("192.168.78.125","openwrt.org"),["1.1.1.1"])
            self.assertIn("@192.168.78.1",dig.call_args.args[0])
            with self.assertRaises(ValueError):
                exercise.dns_addresses("192.168.77.120","openwrt.org")
            dig.assert_called_once()

    def test_installed_trial_checks_mount_sources(self):
        mounts = ("overlay / overlay rw,relatime 0 0\n"
                  "/dev/ubiblock0_0 /rom squashfs ro,nodev 0 0\n"
                  "tmpfs /overlay tmpfs rw,nosuid 0 0\n")
        bench.live.verify_root(mounts)
        for altered in (mounts.replace("ubiblock0_0","ubiblock1_0"),
                        mounts.replace("ro,nodev","rw,nodev"), mounts + mounts,
                        mounts.replace("tmpfs /overlay tmpfs","ubi0:rootfs_data /overlay ubifs"),
                        mounts.replace("/rom", "/mnt"), ""):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                bench.live.verify_root(altered)

    def test_ambiguous_trial_mode_rejected_before_device_access(self):
        with patch.object(bench.board, "read") as read, self.assertRaises(ValueError):
            bench.supervise(None,False,reuse=True,install_a=True)
        read.assert_not_called()

    def test_publication_during_trial(self):
        with tempfile.TemporaryDirectory() as base:
            image = Path(base) / "boot-verified.img"
            folder = Path(base) / "trial"
            folder.mkdir()
            image.write_bytes(b"trial")
            with patch.object(bench.image, "BOOT", image):
                snapshot, digest = bench.pin_trial(folder)
                image.write_bytes(b"next")
                self.assertEqual(snapshot.read_bytes(), b"trial")
                self.assertEqual(digest, hashlib.sha256(b"trial").hexdigest())
                self.assertEqual((folder / "image.sha256").read_text(), digest + "\n")
                with self.assertRaises(FileExistsError):
                    bench.pin_trial(folder)

    def test_preinit_does_not_open_eth0(self):
        hook = Path(__file__).resolve().parents[1] / "firmware/files/lib/preinit/05_set_preinit_iface"
        self.assertEqual([s for s in hook.read_text().splitlines()
                          if s.strip() and not s.startswith("#")], [":"])
