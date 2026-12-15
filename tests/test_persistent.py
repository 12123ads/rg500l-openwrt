"""Host-side guards for the isolated OpenWrt nandsim test. No QEMU or hardware."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from firmware import WORK, check, persistimage, ubi
from firmware.sim import persistent as sim


VERIFIED = b"RG-PERSIST verified logical root, starting OpenWrt preinit\n"
RECOVERED = b"UBIFS (ubi0:1): recovery completed\n"
FRESH = b"mount_root: overlay filesystem has not been fully initialized yet\n"
MOUNTED = b"mount_root: switching to ubifs overlay\n"


class Persistent(unittest.TestCase):
    def test_persistent_boot_requires_its_own_verification_marker(self):
        log = Mock()
        marker = persistimage.VERIFIED
        log.read_bytes.return_value = marker + b"\n" + FRESH + MOUNTED
        sim.check_log(log, 1, marker=marker)
        for output in (VERIFIED + FRESH + MOUNTED, marker + FRESH + MOUNTED + b"RG-OVERLAY FAIL"):
            log.read_bytes.return_value = output
            with self.assertRaises(ValueError):
                sim.check_log(log, 1, marker=marker)

    def test_rejects_other_phases_and_corrupt_evidence(self):
        WORK.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            folder = Path(tmp)
            source = folder / "verify"
            source.mkdir()
            console = (b"lab kernel: guarded rootfs_a UBI writes enabled\n"
                       b"Bad block table found at page 262080, version 0x01\n"
                       b"Bad block table found at page 262016, version 0x01\n")
            log = source / "console.log"
            log.write_bytes(console + b"RG-UBI seed PASS\n")
            with self.assertRaisesRegex(ValueError, "verify result"):
                persistimage.copy_state(folder / "state", b"", b"", source)
            log.write_bytes(console + b"RG-UBI verify PASS\n")
            (source / "mtd29.sha256").write_text("0" * 64 + "  mtd29\n")
            data = bytes(ubi.PEB)
            (source / "mtd29").write_bytes(data)
            with patch.object(ubi, "ROOT_LIMIT", ubi.PEB), self.assertRaisesRegex(
                    ValueError, "snapshot digest mismatch"):
                persistimage.copy_state(folder / "state", b"", b"", source)
            self.assertEqual((source / "mtd29").read_bytes(), data)

    def test_signed_reference_exact_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state"
            for data in (b"root", b"roo", b"Root", b"root\x00"):
                with self.subTest(data=data):
                    with state.open("wb") as stream:
                        stream.seek(ubi.ROOT_LIMIT)
                        stream.write(data)
                    if data == b"root":
                        sim.check_reference(state, b"root")
                    else:
                        with self.assertRaises(ValueError):
                            sim.check_reference(state, b"root")

    def test_first_reboot_and_reset_distinct(self):
        states = (VERIFIED + FRESH + MOUNTED, VERIFIED + RECOVERED + MOUNTED,
                  VERIFIED + RECOVERED + FRESH + MOUNTED)
        for correct, data in enumerate(states, 1):
            log = Mock()
            log.read_bytes.return_value = data
            sim.check_log(log, correct)
            for other in (1, 2, 3):
                if other != correct:
                    with self.subTest(expected=correct, actual=other), self.assertRaises(ValueError):
                        sim.check_log(log, other)

    def test_incomplete_or_faulty_launch_rejected(self):
        log = Mock()
        for data in (FRESH + MOUNTED, VERIFIED + FRESH, MOUNTED + FRESH + VERIFIED,
                     VERIFIED + FRESH + MOUNTED + b"Kernel panic",
                     VERIFIED + FRESH + MOUNTED + b"UBIFS error",
                     VERIFIED + FRESH + MOUNTED + b"fallback to ramoverlay"):
            with self.subTest(data=data), self.assertRaises(ValueError):
                log.read_bytes.return_value = data
                sim.check_log(log, 1)

    def test_reset_and_dump_guarded_in_same_shell(self):
        for reset in (True, False):
            run = Mock()
            sim.snapshot(run, reset)
            run.assert_called_once()
            script = run.call_args.args[0]
            self.assertTrue(script.startswith(sim.GUARD))
            self.assertIn("NAND simulator partition 0", sim.GUARD)
            self.assertIn("/dev/ubi0_1 /overlay ubifs rw,", sim.GUARD)
            self.assertIn("dd if=/dev/mtd0ro of=/dev/vda", script)
            self.assertEqual("factoryreset -y" in script, reset)
            if reset:
                self.assertLess(script.index("factoryreset"), script.index("dd if="))

    def test_restricted_management_ports(self):
        with patch.object(check, "port", side_effect=[10001, 10001, 10002]):
            command, _, ssh, https = check.qemu_command("Image", lan_ip=sim.CHANGED, append=sim.APPEND)
        self.assertNotEqual(ssh, https)
        net = command[command.index("-netdev") + 1]
        self.assertIn("restrict=on,", net)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{ssh}-{sim.CHANGED}:22", net)
        self.assertIn(f"hostfwd=tcp:127.0.0.1:{https}-{sim.CHANGED}:443", net)
        self.assertIn(" rgtest=qemu rdinit=/persist ", command[command.index("-append") + 1])

    def test_credential_supplied_only_on_stdin(self):
        with patch.object(check.subprocess, "run") as run:
            check.ssh("127.0.0.1", 10001, "passwd root", "hosts", stdin="sample-secret\n")
        self.assertNotIn("sample-secret", " ".join(run.call_args.args[0]))
        self.assertEqual(run.call_args.kwargs["input"], "sample-secret\n")
