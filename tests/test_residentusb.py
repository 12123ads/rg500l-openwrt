"""Offline resident A observations. No device, network or confirmation writes."""
from contextlib import redirect_stdout
import hashlib
from io import StringIO
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import residentusb as usb


BOOT = "aaaaaaaa-bbbb-4ccc-8ddd-000000000002"
REBOOT = "0f0101000e000100"
REJECTED = "rejected " + usb.INITIAL_PREINIT


def response(state, ctrl=REBOOT, *, key=usb.INITIAL_KEY, up="406.23", fs="2", failed="0"):
    head = "00414230ffffffff" + ctrl
    lines = [BOOT, "resident\0", key + "\0", *([head] * 4), state, up, fs, failed, BOOT, ""]
    return subprocess.CompletedProcess(["ssh"], 0, "\n".join(lines))


class ResidentControl(unittest.TestCase):
    def test_confirmed_boot_preserves_counter(self):
        for count in range(7):
            ctrl = f"0f{count:02x}01000e000100"
            sample = usb._sample(response("confirmed", ctrl, key="a" * 64, up="1"))
            self.assertEqual(sample["ctrl"], ctrl)
            self.assertTrue(usb.is_confirmed(sample))
        for ctrl in (*usb.PENDING, "0f0701000e000100", "0f0101000e010100", REBOOT + "00"):
            with self.subTest(ctrl=ctrl), self.assertRaises(ValueError):
                usb._sample(response("confirmed", ctrl))

    def test_same_boot_confirmation(self):
        for ctrl in usb.PENDING:
            self.assertFalse(usb.is_confirmed(usb._sample(response("pending", ctrl))))
        self.assertRaises(ValueError, usb._sample, response("pending", REBOOT))
        for state, ctrl in (("pending", usb.CONFIRMED), ("pending", REBOOT),
                            ("confirmed", usb.CONFIRMED), (REJECTED, REBOOT)):
            result = response(state, ctrl)
            result.stdout = result.stdout.encode()
            with self.subTest(state=state, ctrl=ctrl), patch.object(usb, "remote", return_value=result):
                args = ("usb0", None, BOOT, usb.INITIAL_KEY, usb.PENDING[0], b"helper")
                if state == "pending" and ctrl == usb.CONFIRMED:
                    self.assertTrue(usb.is_confirmed(usb.confirm_once(*args)))
                else:
                    self.assertRaises(ValueError, usb.confirm_once, *args)

    def test_legacy_requires_all_evidence(self):
        for ctrl in (REBOOT, "0f0601000e000100"):
            sample = usb._sample(response(REJECTED, ctrl, up="300.01"))
            self.assertEqual((sample["state"], sample["ctrl"]), ("legacy", ctrl))
            self.assertTrue(usb.is_confirmed(sample))
        for change in (dict(key="a" * 64), dict(up="300.00"), dict(fs="1"), dict(failed="1"),
                       dict(state=""), dict(state="legacy"), dict(state="rejected " + "a" * 64),
                       dict(ctrl=usb.CONFIRMED), dict(ctrl=usb.PENDING[0]), dict(ctrl="0f0701000e000100")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                usb._sample(response(**({"state": REJECTED} | change)))
        mixed = response(REJECTED)
        mixed.stdout = mixed.stdout.replace(REBOOT, usb.CONFIRMED, 1)
        self.assertRaises(ValueError, usb._sample, mixed)


class ResidentObservation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=Path(__file__).parent)))
        self.marker = self.root / "tmp/rg500l-resident-state"
        self.ctrl = REBOOT
        files = {
            "proc/sys/kernel/random/boot_id": BOOT + "\n",
            "tmp/sysinfo/board_name": "cyber,rg500l-eu-aa\n",
            "proc/cmdline": "bootslot=a\n",
            "proc/device-tree/chosen/rg500l,action": "resident\0",
            "proc/device-tree/chosen/rg500l,kernel-sha256": usb.INITIAL_KEY + "\0",
            "tmp/rg500l-slot.lock": "",
            "proc/mounts": "/dev/ubiblock0_0 /rom squashfs ro,relatime 0 0\n",
            "rom/lib/preinit/01_rg500l_trial": "initial preinit",
            "log": "[    3.141592] RG-RESIDENT rejected boot state\n",
            "proc/uptime": "406.23 400.00\n",
        }
        for attr in ("ecc_failures", "corrected_bits", "bad_blocks"):
            files["sys/class/mtd/mtd3/" + attr] = "0\n"
        for name, value in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
        (self.root / "overlay").mkdir()
        (self.root / "overlay/.fs_state").symlink_to("2")
        digest = hashlib.sha256(b"initial preinit").hexdigest()
        self.enterContext(patch.object(usb, "INITIAL_PREINIT", digest))
        self.enterContext(patch.object(usb, "remote", side_effect=self.remote))

    def remote(self, dev, hosts, script, **kwargs):
        # Exercise the actual read-only shell checks against the fixture tree.
        for prefix in ("/proc/", "/tmp/", "/sys/class/", "/rom/lib/", "/overlay/"):
            script = script.replace(prefix, "." + prefix)
        script = script.replace("/dev/mtd3", "/dev/null")
        sh = ("dmesg() { cat log; }\n"
              f"hexdump() {{ printf '00414230ffffffff{self.ctrl}'; }}\n")
        return subprocess.run(["sh", "-c", sh + script], cwd=self.root, capture_output=True, text=True)

    def test_probe_reboot(self):
        attempt = self.root / "attempt"
        attempt.mkdir(mode=0o700)
        (attempt / "state.json").write_text('{"a_boot_id":"aaaaaaaa-bbbb-4ccc-8ddd-000000000001"}')
        hosts = self.root / "known_hosts"
        hosts.write_text("pin\n")
        hosts.chmod(0o600)
        policy = [[*part, i in (3, 29)] for i, part in enumerate(usb.mtdpolicy.geometry())]
        self.enterContext(patch.object(usb.persistusb, "_wait_link", return_value="usb0"))
        self.enterContext(patch.object(usb.persistusb, "_luci"))
        self.enterContext(patch.object(usb, "_ecm"))
        self.enterContext(patch.object(usb, "_health", side_effect=lambda *args: (406, args[-1])))
        output = StringIO()
        with redirect_stdout(output):
            _, sample = usb.probe(usb.INITIAL_KEY, policy, attempt, confirmed=True)
            self.assertEqual(sample["state"], "legacy")
            self.assertIn("WARNING: legacy", output.getvalue())
            self.assertFalse(self.marker.exists())
            self.marker.write_text("confirmed\n")
            (self.root / "log").unlink()
            _, sample = usb.probe(usb.INITIAL_KEY, policy, attempt, confirmed=True)
            self.assertEqual(sample["state"], "confirmed")
            self.ctrl = usb.CONFIRMED
            self.marker.write_text("pending\n")
            with self.assertRaisesRegex(ValueError, "boot control mismatch"):
                usb.probe(usb.INITIAL_KEY, policy, attempt, confirmed=True)

    def test_reject_bad_marker_or_missing_evidence(self):
        self.marker.symlink_to("absent")
        self.assertRaises(ValueError, usb.observe, "usb0", None)
        self.marker.unlink()
        self.marker.write_text("rejected " + usb.INITIAL_PREINIT + "\n")
        self.assertRaises(ValueError, usb.observe, "usb0", None)
        self.marker.unlink()
        for name, bad in (("log", "RG-RESIDENT pending timeout\n"),
                          ("proc/mounts", "/dev/ubiblock0_0 /rom squashfs rw 0 0\n"),
                          ("rom/lib/preinit/01_rg500l_trial", "different preinit"),
                          ("sys/class/mtd/mtd3/ecc_failures", "1\n")):
            path = self.root / name
            original = path.read_text()
            path.write_text(bad)
            with self.subTest(name=name), self.assertRaises(ValueError):
                usb.observe("usb0", None)
            path.write_text(original)
