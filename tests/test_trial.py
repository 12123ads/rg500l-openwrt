"""Exercise the A-slot trial guards with a confirmed B, without an ADB transport."""
import hashlib
import struct
import unittest
from unittest.mock import patch

from kernel import trial


START = b"a" * 36
CONFIRMED = "0e0600000f010100"


def status(cmd):
    if cmd == "cat /sys/class/ubi/ubi*/mtd_num":
        return "42 48"
    if cmd == "cat /sys/class/ubi/ubi0/mtd_num":
        return "42"
    if cmd == "sha256sum /dev/mtd49ro":
        return trial.PMT + "  /dev/mtd49ro"
    for index, (name, offset, size) in trial.GEOMETRY.items():
        if cmd.startswith(f"cat /sys/class/mtd/mtd{index}/name "):
            return f"{name} {offset} {size} 4096 262144 0 0"
    raise AssertionError(cmd)


class Trial(unittest.TestCase):
    def setUp(self):
        self.taint = self.enterContext(patch.object(trial, "HOST_TAINT"))
        self.taint.read_text.return_value = "0\n"
        # Suppress device status messages from simulated checks.
        self.enterContext(patch("builtins.print"))

    def test_reuse_only_matching_full_partition(self):
        from unittest.mock import Mock
        path = Mock()
        path.read_bytes.return_value = b"verified"
        digest = hashlib.sha256(b"verified".ljust(16, b"\xff")).hexdigest()
        with (patch.object(trial.pack, "BOOT_SIZE", 16),
              patch.object(trial, "read", return_value=START),
              patch.object(trial, "control", return_value=CONFIRMED),
              patch.object(trial, "guard") as guard,
              patch.object(trial, "check_running") as check,
              patch.object(trial, "shell") as shell,
              patch.object(trial.subprocess, "run") as send,
              patch.object(trial, "choose_a") as choose):
            verify = Mock()
            shell.return_value = hashlib.sha256(b"verified").hexdigest()
            with self.assertRaisesRegex(ValueError, "refusing to reuse"):
                trial.trial_image(path, verify, write=True, reuse=True)
            choose.assert_not_called()
            send.assert_not_called()
            shell.assert_called_once_with("sha256sum /dev/mtd27ro")
            shell.reset_mock()
            shell.return_value = digest + "  /dev/mtd27ro"
            trial.trial_image(path, verify, write=True, reuse=True)
            self.assertEqual(verify.call_count, 2)
            self.assertEqual(check.call_count, 2)
            guard.assert_called_with(START, CONFIRMED)
            shell.assert_called_once_with("sha256sum /dev/mtd27ro")
            choose.assert_called_once_with(CONFIRMED)
            send.assert_called_once_with([trial.DEV, "reboot"], check=True)

    def test_faulted_host_stops_before_usb(self):
        for value in ("0", "12800"):
            self.taint.read_text.return_value = value
            trial.check_host()
        for value in ("12928", "16", "32", "16384", "", "-1", "0x0"):
            self.taint.read_text.return_value = value
            with self.subTest(value=value), patch.object(trial, "read") as read:
                with self.assertRaises(ValueError):
                    trial.run(write=True)
                with self.assertRaises(ValueError):
                    trial.choose_a(CONFIRMED)
                read.assert_not_called()

    def test_mirrors(self):
        data = bytearray(1048576)
        for offset in range(2048, len(data), 262144):
            data[offset:offset+16] = bytes.fromhex("00414230ffffffff" + CONFIRMED)
        self.assertEqual(trial.decode_control(data), CONFIRMED)
        data[2048 + 262144 + 9] ^= 1
        with self.assertRaises(ValueError):
            trial.decode_control(data)
        with self.assertRaises(ValueError):
            trial.decode_control(data[:-1])

    def test_required_state(self):
        with (patch.object(trial, "read", return_value=START),
              patch.object(trial, "control", return_value=CONFIRMED) as control,
              patch.object(trial, "shell", side_effect=status)):
            trial.guard(START, CONFIRMED)
            for state in (trial.TRY_A, "0e0600000f010000", "0f0001000e000100", CONFIRMED + "ff"):
                control.return_value = state
                with self.subTest(state=state), self.assertRaisesRegex(ValueError, "confirmed B"):
                    trial.guard(START, state)
            with self.assertRaisesRegex(ValueError, "boot changed"):
                trial.guard(b"b" * 36, CONFIRMED)

    def test_fail_before_writes(self):
        for command, response in (
            ("ubi*/mtd_num", "42 29"), ("ubi0/mtd_num", "29"),
            ("mtd27/name", "boot_a 290455552 33554432 4096 262144 0 1"),
            ("mtd40/name", "boot_b 699400192 33554432 4096 262144 1 0"),
            ("mtd49ro", "wrong"),
        ):
            def reply(cmd):
                return response if command in cmd else status(cmd)

            with (self.subTest(command=command), patch.object(trial.pack, "BOOT"),
                  patch.object(trial.pack, "verify"), patch.object(trial, "read", return_value=START),
                  patch.object(trial, "control", return_value=CONFIRMED),
                  patch.object(trial, "shell", side_effect=reply),
                  patch.object(trial.subprocess, "run") as send,
                  patch.object(trial, "choose_a") as choose):
                with self.assertRaises(ValueError):
                    trial.run(write=True)
                send.assert_not_called()
                choose.assert_not_called()

    def test_rollback_contents_and_chip(self):
        cmdline = "cat /proc/cmdline"
        chip = "cat /sys/bus/nvmem/devices/mtk-devinfo0/nvmem"
        devinfo = bytearray(800)
        struct.pack_into("<4I", devinfo, 48, 1, 2, 3, 4)
        values = {
            cmdline: b"bootslot=b ubi.mtd=42",
            chip: devinfo,
            "head -c 6407808 /dev/mtd40ro": b"boot",
            "head -c 3680 /dev/mtd41ro": b"signature",
            "cat /dev/ubi0_0": b"volume",
        }
        tree = b" androidboot.chipid=0x00000001000000020000000300000004\0"

        def shell(cmd):
            return "rootfs" if "ubi0_0/name" in cmd else "r39359-16caa1fe55"

        with (patch.object(trial, "read", side_effect=values.__getitem__),
              patch.object(trial, "shell", side_effect=shell),
              patch.object(trial.mtk, "boot_tree", return_value=tree),
              patch.object(trial, "B_BOOT", hashlib.sha256(b"boot").hexdigest()),
              patch.object(trial, "B_SIGNATURE", hashlib.sha256(b"signature").hexdigest()),
              patch.object(trial, "B_VOLUME", hashlib.sha256(b"volume").hexdigest())):
            trial.check_running()
            for key in values:
                bad = {cmdline: values[cmdline] + b" bootslot=a", chip: bytes(800)}.get(key, b"wrong")
                with self.subTest(key=key), patch.dict(values, {key: bad}), self.assertRaises(ValueError):
                    trial.check_running()

    def test_default_is_read_only(self):
        with (patch.object(trial.pack, "BOOT"), patch.object(trial.pack, "verify"),
              patch.object(trial, "read", return_value=START),
              patch.object(trial, "control", return_value=CONFIRMED),
              patch.object(trial, "shell", side_effect=status),
              patch.object(trial, "check_running") as check,
              patch.object(trial.subprocess, "run") as send,
              patch.object(trial, "choose_a") as choose):
            trial.run()
            check.assert_called_once()
            send.assert_not_called()
            choose.assert_not_called()

    def test_write_and_sync_without_boot_readback(self):
        raw = b"candidate"
        tmp = "/tmp/rgkernel.12345678"
        commands = []

        def reply(cmd):
            commands.append(cmd)
            if cmd.startswith("mktemp "):
                return tmp
            if cmd == "sha256sum " + tmp:
                return hashlib.sha256(raw).hexdigest()
            if cmd.startswith("flash_erase "):
                self.assertEqual(cmd, f"flash_erase -q /dev/mtd27 0 0 && nandwrite -q -p -k /dev/mtd27 {tmp} && sync")
                return ""
            if cmd == "rm -f " + tmp:
                return ""
            return status(cmd)

        with (patch.object(trial.pack, "BOOT") as boot, patch.object(trial.pack, "verify"),
              patch.object(trial, "read", return_value=START),
              patch.object(trial, "control", return_value=CONFIRMED),
              patch.object(trial, "shell", side_effect=reply),
              patch.object(trial, "check_running"), patch.object(trial.subprocess, "run") as send,
              patch.object(trial, "choose_a") as choose):
            boot.read_bytes.return_value = raw
            trial.run(write=True)
            self.assertTrue(any(cmd.startswith("flash_erase ") for cmd in commands))
            self.assertNotIn("sha256sum /dev/mtd27ro", commands)
            choose.assert_called_once_with(CONFIRMED)
            send.assert_called_with([trial.DEV, "reboot"], check=True)
