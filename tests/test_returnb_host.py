"""Exercise the maintenance CLI with synthetic prepared records and USB replies."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import subprocess
import unittest
from unittest.mock import patch

from firmware import (backup, install, nfitrial, persistusb, resident, residentusb,
                      returnb, ubi)
from kernel import trial
from tests import test_install
from tests import test_residentupgrade as fixtures
from tests.test_residentusb import BOOT, REJECTED, response


class ReturnBHost(unittest.TestCase):
    def setUp(self):
        self.case = fixtures.ResidentUpgrade()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.case.prepare_apply()
        self.verified = self.case.stage / "returnb-verified"
        self.marker = self.case.stage / "returnb-started"
        self.calls = []
        self.observations = [response(REJECTED), response(REJECTED)]
        self.control = "0e0101000f000100"
        self.swap = (0, b"RG-RETURNB swapped\n")
        self.ecc_failure = False
        self.late_change = False
        self.lose_reboot = False
        self.stderr = b"private-ssh-error"
        for i in (40, 41):
            (backup.ORIGINAL / f"mtd{i}").write_bytes(bytes([i]))
        self.enterContext(patch.dict(backup.SIZES, {42: 4}))
        self.enterContext(patch.object(trial, "B_VOLUME", hashlib.sha256(b"root").hexdigest()))
        self.enterContext(patch.object(ubi, "root_volume", return_value=b"root"))
        self.enterContext(patch.object(returnb, "_compile", return_value=b"maintenance"))
        self.enterContext(patch.object(trial, "check_host"))
        self.enterContext(patch.object(trial, "control", return_value="0e0101000f010100"))
        self.guard = self.enterContext(patch.object(install, "guard", wraps=install.guard))
        self.running = self.enterContext(patch.object(trial, "check_running"))
        self.wait = self.enterContext(patch.object(nfitrial, "wait_b", return_value=test_install.START))
        residentusb.remote.side_effect = self.remote

    def remote(self, dev, hosts, script, *, timeout=30, first=False, data=None):
        self.assertEqual((dev, hosts, first), ("usb0", self.case.stage / "known_hosts", False))
        if script == residentusb.OBSERVE:
            return self.observations.pop(0)
        head = persistusb._head(BOOT)
        self.assertTrue(script.startswith(head))
        self.assertEqual(script.count(head), 1)
        cmd = script[len(head):].strip()
        code, out = 0, ""
        if cmd == resident.PROBE.strip():
            out = "".join(f"{i} {name} {off} {size} 0x400\n"
                          for i, (name, off, size, _) in enumerate(self.case.old.policy))
        elif cmd == "cat /proc/self/mountinfo":
            out = "1 0 0:1 / /tmp rw - tmpfs tmpfs rw\n"
        elif cmd.startswith("sha256sum "):
            node = cmd.split()[1]
            expected = {27: install.padded_digest(self.case.old.boot, 64),
                        28: install.padded_digest(b"signature", 64), 49: trial.PMT,
                        40: hashlib.sha256(bytes([40])).hexdigest(),
                        41: hashlib.sha256(bytes([41])).hexdigest()}
            out = f"{expected[int(node[8:-2])]}  {node}\n"
        elif cmd == "cat /dev/mtd42ro":
            self.assertEqual(data, b"")
            self.calls.append("B read")
            out = b"nand"
        elif "mktemp -d" in cmd:
            self.assertEqual(data, b"maintenance")
            if cmd.endswith("--check"):
                self.calls.append("check")
                out = b"RG-RETURNB checked\n"
            else:
                self.assertTrue(cmd.endswith("--swap-priorities"))
                self.assertTrue(self.marker.exists())
                self.calls.append("swap")
                if isinstance(self.swap, Exception):
                    raise self.swap
                code, out = self.swap
        elif "hexdump" in cmd:
            self.calls.append("readback")
            out = ("00414230ffffffff" + self.control + "\n") * 4
        elif cmd.endswith("\nreboot"):
            self.calls.append("reboot")
            if self.lose_reboot:
                raise ConnectionError("private-ssh-error")
        elif cmd == (returnb._STORAGE + returnb._ABSENT).strip():
            out = ""
        elif cmd == "uci changes" and not self.observations and self.late_change:
            out = "private-config"
        elif "ecc_failures" in cmd:
            if self.ecc_failure and "B read" in self.calls:
                code = 1
        else:
            out = self.case.config_reply(cmd)
            if data is None:
                out = out.decode()
        return subprocess.CompletedProcess(["ssh"], code, out, self.stderr)

    def invoke(self, *, write=True, success=False):
        args = [fixtures.TARGET, self.case.label]
        if write:
            args.append("--select-confirmed-b-and-reboot")
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            code = returnb.main(args)
        self.assertEqual(code, 0 if success else 1, output.getvalue())
        for secret in ("private-ssh-error", "private-config", str(self.case.root), BOOT):
            self.assertNotIn(secret, output.getvalue())
        return output.getvalue()

    def test_bad_arguments(self):
        with redirect_stderr(StringIO()) as output, self.assertRaises(SystemExit) as error:
            returnb.main([fixtures.TARGET, self.case.label, "--select-confirmed-b"])
        self.assertEqual(error.exception.code, 2)
        self.assertNotIn(fixtures.TARGET, output.getvalue())
        self.assertFalse(self.calls)

    def test_lock_error_is_private(self):
        with patch.object(resident, "exclusive", side_effect=OSError("private-config")):
            self.assertIn("resident lock", self.invoke())

    def test_changes_after_last_export(self):
        self.late_change = True
        self.assertIn("final source checks", self.invoke())
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.calls, ["B read", "check"])

    def test_reboot_disconnect_only_observes(self):
        self.lose_reboot = True
        self.invoke(success=True)
        self.assertEqual(self.calls.count("reboot"), 1)
        self.wait.assert_called_once_with(BOOT.encode())
        self.running.assert_called_once_with()

    def test_b_must_preserve_a(self):
        trial.control.return_value = "0e0001000f010100"
        self.assertIn("running B", self.invoke())
        self.running.assert_not_called()
        self.assertEqual(self.calls.count("reboot"), 1)

    def test_fixed_helper_diagnostic(self):
        self.swap = (1, b"")
        self.stderr = b"RG-RETURNB stopped at line 123; do not retry\n"
        self.assertIn("helper --swap-priorities line 123", self.invoke())
        self.assertEqual(self.calls[-1], "swap")

    def test_default_is_read_only(self):
        self.invoke(write=False, success=True)
        self.assertEqual(self.calls, ["B read", "check"])
        self.assertFalse(self.marker.exists())
        self.wait.assert_not_called()

    def test_swap_once_then_verify_running_b(self):
        self.invoke(success=True)
        self.assertEqual(self.calls, ["B read", "check", "swap", "readback", "reboot"])
        self.wait.assert_called_once_with(BOOT.encode())
        self.running.assert_called_once_with()
        self.guard.assert_called_with(test_install.START, "0e0101000f010100")
        self.assertEqual(self.verified.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.marker.is_file())
        self.calls.clear()
        self.invoke()
        self.assertFalse(self.calls)

    def test_verified_boot_allows_apply(self):
        self.invoke(success=True)
        self.case.apply_cli(success=True)
        with patch.object(test_install, "CONFIRMED", trial.control.return_value):
            self.case.apply_cli(write=True, success=True)
        self.assertEqual(self.case.device.written, [27])

    def reject_apply(self):
        for write in (False, True):
            self.case.apply_cli(write=write)
        self.assertFalse(self.case.device.written)
        self.case.transport.assert_not_called()
        self.assertFalse(self.case.log.exists())

    def test_failed_b_verification_blocks_apply(self):
        self.running.side_effect = ValueError("private-config")
        self.invoke()
        self.assertTrue(self.marker.is_file())
        self.assertFalse(self.verified.exists())
        self.running.reset_mock(side_effect=True)
        self.reject_apply()
        self.running.assert_not_called()

    def test_reboot_or_control_drift_blocks_apply(self):
        self.invoke(success=True)
        self.case.boot_id.return_value = b"aaaaaaaa-bbbb-4ccc-8ddd-000000000005"
        self.reject_apply()
        self.case.boot_id.return_value = test_install.START
        for ctrl in ("0e0100000f010100", "0e0001000f010100", "0e0101000f020100"):
            trial.control.return_value = ctrl
            self.reject_apply()

    def test_changed_label_cannot_borrow_boot(self):
        self.invoke(success=True)
        self.case.label = "other-upgrade"
        other = resident.RESIDENT / ("upgrade-" + self.case.label)
        self.case.stage.rename(other)
        self.reject_apply()

    def test_other_stage_started_blocks_apply(self):
        other = resident.RESIDENT / "upgrade-other"
        other.mkdir()
        (other / self.marker.name).touch()
        self.reject_apply()
        self.running.assert_not_called()

    def test_missing_started_or_damaged_verified_blocks_apply(self):
        self.invoke(success=True)
        self.marker.unlink()
        self.reject_apply()
        self.marker.touch(mode=0o600)
        self.verified.write_bytes(b"broken")
        self.reject_apply()

    def test_config_drift(self):
        self.case.exports["system"] += b"private-config"
        self.invoke()
        self.assertFalse(self.marker.exists())
        self.assertNotIn("swap", self.calls)

    def test_wrong_b_volume(self):
        ubi.root_volume.return_value = b"different"
        self.invoke()
        self.assertEqual(self.calls, ["B read"])

    def test_post_read_ecc(self):
        self.ecc_failure = True
        self.assertIn("post-read ECC", self.invoke())
        self.assertEqual(self.calls, ["B read"])

    def test_write_error(self):
        self.swap = (1, b"RG-RETURNB swapped\n")
        self.invoke()
        self.assertEqual(self.calls[-1], "swap")
        self.assertTrue(self.marker.exists())

    def test_ambiguous_response(self):
        self.swap = (0, b"private-ssh-error")
        self.invoke()
        self.invoke()
        self.assertEqual(self.calls, ["B read", "check", "swap"])
        self.wait.assert_not_called()

    def test_disconnect_does_not_retry(self):
        self.swap = ConnectionError("private-ssh-error")
        self.invoke()
        self.invoke()
        self.assertEqual(self.calls, ["B read", "check", "swap"])
        self.assertTrue(self.marker.exists())
        self.wait.assert_not_called()

    def test_changed_boot_before_swap(self):
        self.observations[-1].stdout = self.observations[-1].stdout.replace(
            BOOT, "aaaaaaaa-bbbb-4ccc-8ddd-000000000004")
        self.invoke()
        self.assertEqual(self.calls, ["B read", "check"])
        self.assertFalse(self.marker.exists())

    def test_used_label(self):
        (self.case.root / "log" / self.case.label).mkdir()
        self.invoke()
        self.assertEqual(len(self.observations), 2)
        self.assertFalse(self.marker.exists())

    def test_bad_readback(self):
        self.control = "0e0100000f000100"
        self.invoke()
        self.assertEqual(self.calls[-1], "readback")
        self.wait.assert_not_called()
