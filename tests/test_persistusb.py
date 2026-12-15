"""Offline USB persistence-phase checks. Synthetic artifacts, no device or network."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, health, install, live
from firmware import persistusb as usb


BOOT = b"trial boot"
SIGNATURE = b"root signature"
ROOT_VOLUME = b"logical root volume"
PARTS = {27: BOOT, 28: SIGNATURE, 29: b"signed ubi container"}
UUID = "aaaaaaaa-bbbb-4ccc-8ddd-000000000001"
EXPECTED = (install.padded_digest(BOOT, 32 << 20),
            install.padded_digest(SIGNATURE, 1 << 20),
            hashlib.sha256(ROOT_VOLUME).hexdigest())


def sample(expected=EXPECTED):
    lines = ["slot a", "/etc yes", "/rom/etc yes", "ubi 29 0 253952",
             "vol0 rootfs 0 0", "vol1 rootfs_data 0 0", "watchdog active 30",
             "radio ready absent RG_SIM_MISSING", "wan down",
             f"boot {UUID} 123.45 0"]
    lines.extend("digest " + value for value in expected)
    lines.extend((
        "mount overlayfs:/overlay / overlay rw,lowerdir=/,upperdir=/overlay/upper,"
        "workdir=/overlay/work",
        "mount /dev/ubiblock0_0 /rom squashfs ro",
        "mount ubi0:rootfs_data /overlay ubifs rw"))
    lines.extend(f"{key} yes" for key in sorted(health.FLAGS))
    lines.extend(f"mtd{i} {name} {offset} {size} 0"
                 for i, (name, offset, size) in health.GEOMETRY.items())
    lines.extend(f"ecc {i} 0 2 " + ("0x400" if i == 29 else "0x0") for i in range(50))
    return ("\n".join(lines + ["end", ""])).encode()


class Tunnel:
    instances = []

    def __init__(self, command, **options):
        self.command = command
        self.options = options
        self.terminated = False
        Tunnel.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.terminate()

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.terminated = True


class Exercise(unittest.TestCase):
    def setUp(self):
        Tunnel.instances = []
        WORK.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.log = self.tmp / "logs"
        self.log.mkdir(mode=0o700)
        self.sys = self.tmp / "sys"
        device = self.sys / "devices/usb1/1-1"
        device.mkdir(parents=True)
        (device / "idVendor").write_text("1d6b\n")
        (device / "idProduct").write_text("0104\n")
        (device / "product").write_text("RG500L-EU USB management\n")
        interface = device / "1-1:1.0"
        interface.mkdir()
        net = self.sys / "class/net/usb0"
        net.mkdir(parents=True)
        (net / "device").symlink_to(interface)
        self.probe = health.PROBE.replace("# OPTIONAL_HASHES", health.HASHES)
        self.calls = []
        self.actions = []
        self.probe_results = []
        self.sample = sample().decode("ascii")
        self.action_rc = 0
        self.logins = 0
        self.clock = [0.0]
        self.enterContext(patch.object(
            usb.time, "monotonic", side_effect=lambda: self.clock[0]))
        self.enterContext(patch.object(usb.time, "sleep", side_effect=self.advance))
        self.login = self.enterContext(
            patch.object(usb.check, "login", side_effect=self.login_once))
        self.enterContext(patch.object(usb, "SYS", self.sys))
        self.enterContext(patch.object(usb.ubi, "root_volume", return_value=ROOT_VOLUME))
        self.enterContext(patch.object(usb.live, "routes",
                                       return_value={live.USB: "usb0"}))
        self.enterContext(patch.object(usb.check, "ssh", side_effect=self.ssh))
        self.enterContext(patch.object(usb.check, "port", return_value=4443))
        self.enterContext(patch.object(usb.subprocess, "Popen", Tunnel))

    def advance(self, seconds):
        self.clock[0] += seconds

    def login_once(self, _port):
        self.logins += 1

    def ssh(self, host, sshport, command, hosts, bind=None, timeout=15):
        self.assertEqual((host, sshport, bind), (live.USB, 22, "usb0"))
        self.assertTrue(Path(hosts).is_file())
        self.calls.append(command)
        if command == self.probe:
            if self.probe_results:
                return self.probe_results.pop(0)
            return subprocess.CompletedProcess([], 0, self.sample, "")
        self.actions.append(command)
        return subprocess.CompletedProcess([], self.action_rc, "", "")

    def run_phase(self, phase, *, boot=BOOT, parts=PARTS):
        return usb.exercise(boot, parts, self.log, phase)

    def reset_calls(self):
        self.calls = []
        self.actions = []
        self.probe_results = []
        self.logins = 0

    def test_observe_accepts_trial_without_sim_or_wan(self):
        self.assertIsNone(self.run_phase("observe"))
        self.assertEqual(self.calls, [self.probe])
        self.assertEqual(self.actions, [])
        self.assertEqual(self.logins, 1)
        self.assertEqual(len(Tunnel.instances), 1)
        command = Tunnel.instances[0].command
        self.assertIn("-B", command)
        self.assertEqual(command[command.index("-B") + 1], "usb0")
        self.assertIn("127.0.0.1:4443:127.0.0.1:443", command)
        self.assertFalse(any("192.168.78" in item for item in command))
        self.assertTrue(Tunnel.instances[0].terminated)

    def test_probe_accepts_check_ssh_text_output(self):
        self.assertIsInstance(self.sample, str)
        self.assertIsNone(self.run_phase("observe"))
        self.probe_results = [subprocess.CompletedProcess([], 0, sample(), "")]
        self.reset_calls()
        self.assertIsNone(usb.exercise(BOOT, PARTS, self.log, "observe"))

    def test_waits_for_baseband_and_management_to_become_ready(self):
        self.probe_results = [
            subprocess.CompletedProcess([], 0, self.sample.replace(
                "radio ready", "radio starting").replace(
                "management yes", "management no"), ""),
            subprocess.CompletedProcess([], 0, self.sample, "")]
        self.assertIsNone(self.run_phase("observe"))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.logins, 1)

    def test_signature_or_protection_mismatch_stops_immediately(self):
        for old, new in (("digest " + EXPECTED[0], "digest " + "0" * 64),
                         ("ecc 29 0 2 0x400", "ecc 29 0 2 0x0")):
            with self.subTest(old=old):
                self.reset_calls()
                self.probe_results = [
                    subprocess.CompletedProcess([], 0, self.sample.replace(old, new), ""),
                    subprocess.CompletedProcess([], 0, self.sample, "")]
                with self.assertRaises(ValueError):
                    self.run_phase("observe")
                self.assertEqual(len(self.calls), 1)
                self.assertEqual(self.logins, 0)

    def test_save_writes_one_fixed_marker_with_noclobber(self):
        self.assertIsNone(self.run_phase("save"))
        self.assertEqual(len(self.actions), 1)
        script = self.actions[0]
        self.assertIn(f'test "$(cat /proc/sys/kernel/random/boot_id)" = {UUID}', script)
        self.assertIn("test ! -e /etc/config/rgpersist", script)
        self.assertIn("test ! -L /etc/config/rgpersist", script)
        self.assertIn("! uci -q show rgpersist", script)
        self.assertIn("test ! -e /tmp/.uci/rgpersist", script)
        self.assertIn("set -C", script)
        create = "cat > /etc/config/rgpersist <<'RGEOF'\n"
        self.assertEqual(script.count(create), 1)
        self.assertLess(script.index("set -C"), script.index(create))
        self.assertIn(usb.CONTENT, script)
        self.assertIn("sync", script)
        self.assertIn(usb.CONTENT_DIGEST, script)
        self.assertIn(usb.SHOW, script)
        for forbidden in ("uci set", "uci commit", "uci revert", "network.",
                          "firewall", "reboot", "factoryreset", "bootslot",
                          "sysupgrade", "nandwrite"):
            self.assertNotIn(forbidden, script)
        self.assertEqual(self.logins, 1)

    def test_check_only_reads_back_the_exact_configuration(self):
        self.assertIsNone(self.run_phase("check"))
        self.assertEqual(len(self.actions), 1)
        script = self.actions[0]
        self.assertIn(usb.CONTENT_DIGEST, script)
        self.assertIn(usb.SHOW, script)
        for mutation in ("uci set", "uci commit", "rm -f", "sync", "revert",
                         "set -C", "cat >", "bootslot", "reboot"):
            self.assertNotIn(mutation, script)

    def test_clean_verifies_before_one_delete_and_sync(self):
        self.assertIsNone(self.run_phase("clean"))
        self.assertEqual(len(self.actions), 1)
        script = self.actions[0]
        remove = script.index("rm -f -- /etc/config/rgpersist")
        self.assertLess(script.index(usb.CONTENT_DIGEST), remove)
        self.assertLess(script.index(usb.SHOW), remove)
        self.assertLess(remove, script.index("sync"))
        self.assertIn("test ! -e /etc/config/rgpersist", script[remove:])
        for forbidden in ("uci set", "uci commit", "uci revert", "set -C"):
            self.assertNotIn(forbidden, script)

    def test_marker_script_rejects_invalid_phase_or_boot_id(self):
        with self.assertRaisesRegex(ValueError, "marker phase"):
            usb.marker_script("observe", UUID)
        for boot in ("", UUID.upper(), UUID[:-1], UUID + "; reboot", 7):
            with self.subTest(boot=boot), self.assertRaisesRegex(ValueError, "boot id"):
                usb.marker_script("save", boot)
        for phase in ("save", "check", "clean"):
            script = usb.marker_script(phase, UUID)
            self.assertIn(f'test "$(cat /proc/sys/kernel/random/boot_id)" = {UUID}', script)

    def test_existing_file_marker_or_pending_change_is_not_overwritten(self):
        self.action_rc = 1
        with self.assertRaisesRegex(ValueError, "SSH operation failed"):
            self.run_phase("save")
        self.assertEqual(len(self.actions), 1)
        self.assertIn("test ! -e /etc/config/rgpersist", self.actions[0])
        self.assertIn("test ! -L /etc/config/rgpersist", self.actions[0])
        self.assertIn("test ! -e /tmp/.uci/rgpersist", self.actions[0])
        self.assertEqual(len(self.calls), 2)

    def test_ssh_retries_before_a_write_but_not_after(self):
        self.probe_results = [subprocess.CompletedProcess([], 255, "", ""),
                              subprocess.CompletedProcess([], 0, self.sample, "")]
        self.assertIsNone(self.run_phase("save"))
        self.assertEqual(sum(command == self.probe for command in self.calls), 2)
        self.assertEqual(len(self.actions), 1)

        self.reset_calls()
        self.action_rc = 1
        with self.assertRaisesRegex(ValueError, "SSH operation failed"):
            self.run_phase("save")
        self.assertEqual(len(self.actions), 1)

    def test_wrong_board_fails_before_retry(self):
        self.probe_results = [subprocess.CompletedProcess([], 42, "", "")]
        with self.assertRaisesRegex(ValueError, "wrong board"):
            self.run_phase("observe")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.logins, 0)

    def test_luci_failure_stops_before_any_mutation(self):
        self.login.side_effect = ValueError("login rejected")
        with self.assertRaisesRegex(ValueError, "login rejected"):
            self.run_phase("save")
        self.assertEqual(self.actions, [])

    def test_probe_must_prove_trial_integrity_and_local_state(self):
        changes = {
            "slot": (b"slot a\n", b"slot b\n"),
            "marker": (b"slot a\n/etc yes\n", b"slot a\n/etc no\n"),
            "root digest": (EXPECTED[2].encode(), b"-"),
            "watchdog": (b"watchdog active 30", b"watchdog inactive 30"),
            "management": (b"management yes\n", b"management no\n"),
            "firewall": (b"firewall yes\n", b"firewall no\n"),
            "baseband": (b"radio ready", b"radio stopped"),
            "protection": (b"ecc 29 0 2 0x400", b"ecc 29 0 2 0x0"),
            "fifty areas": (b"ecc 49 0 2 0x0\n", b""),
            "layout": (b"rootfs_b", b"rootfs_a"),
        }
        for name, (old, new) in changes.items():
            with self.subTest(name=name):
                self.reset_calls()
                self.sample = sample().replace(old, new).decode("ascii")
                self.assertNotEqual(self.sample.encode("ascii"), sample())
                with self.assertRaises(ValueError):
                    self.run_phase("observe")
                self.assertEqual(self.logins, 0)
                self.assertEqual(self.actions, [])
                self.sample = sample().decode("ascii")

    def test_signed_boot_must_match_the_running_boot_partition(self):
        with self.assertRaisesRegex(ValueError, "signature or root volume"):
            self.run_phase("observe", boot=b"other trial boot")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.logins, 0)

    def test_invalid_boot_and_parts_are_rejected_before_ssh(self):
        for broken in (b"", bytearray(BOOT)):
            with self.subTest(boot=broken), self.assertRaises(ValueError):
                self.run_phase("observe", boot=broken)
        for parts in ({27: BOOT, 28: SIGNATURE}, PARTS | {40: b"B"},
                      PARTS | {29: b""}):
            with self.subTest(parts=parts), self.assertRaises(ValueError):
                self.run_phase("observe", parts=parts)
        self.assertEqual(self.calls, [])

    def test_usb_gadget_identity_and_product_are_required(self):
        device = self.sys / "devices/usb1/1-1"
        for name, value in (("idProduct", "0105\n"), ("idVendor", "0525\n"),
                            ("product", "Other gadget\n")):
            with self.subTest(name=name):
                path = device / name
                good = path.read_text()
                path.write_text(value)
                self.reset_calls()
                with self.assertRaisesRegex(ValueError, "USB"):
                    self.run_phase("observe")
                self.assertEqual(self.calls, [])
                self.assertEqual(self.logins, 0)
                path.write_text(good)

    def test_waiting_for_the_management_address_is_bounded(self):
        with patch.object(usb.live, "routes", return_value={}), \
                patch.object(usb, "WINDOW", 0.5):
            with self.assertRaisesRegex(ValueError, "did not appear"):
                self.run_phase("observe")
        self.assertEqual(self.calls, [])

    def test_private_directory_and_phase_are_enforced(self):
        self.log.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "accessible"):
            self.run_phase("observe")
        self.log.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.run_phase("install")
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
