"""Offline tests for the bounded persistent-overlay A-slot trial controller.

No host or device access is real: the confirmed B boot, MTD29 snapshots,
pstore records and the management exercise are synthetic.  The controller is
also exercised through its CLI entry point.
"""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

from firmware import TOP, backup, persisttrial

KEY = "a" * 64
SNAPSHOT = "b" * 64
NEW_MEDIUM = "c" * 64
START = b"01234567-89ab-cdef-0123-456789abcdef"
AFTER = b"11234567-89ab-cdef-0123-456789abcdef"
CONFIRMED = "0e0600000f010100"
NEIGHBOR = "d" * 64
PARTS = {27: b"original boot", 28: b"root signature", 29: b"raw volume"}
SIZES = {27: 64, 28: 32, 29: 32, 40: 32, 41: 32}
SAVED = {40: "fallback boot", 41: "fallback signature"}
REPORT = {"rootfs_leb": 24, "rootfs_data_leb": 916, "mapped_data_leb": 3}
GOOD = (b"trial boot\n" + persisttrial.ENABLED + b"\n"
        b"Bad block table found at page 262080, version 0x01\n"
        b"Bad block table found at page 262016, version 0x01\n"
        + persisttrial.VERIFIED + b"\n" + persisttrial.SWITCH + b"\n"
        + persisttrial.STARTED + b"\n" + persisttrial.TIMEOUT + b"\n")
WANT = {i: persisttrial.install.padded_digest(PARTS[i], SIZES[i]) for i in (27, 28, 29)}
NEW = persisttrial.install.padded_digest(b"trial boot", SIZES[27])
TRIAL = b"trial boot"


class Evidence(unittest.TestCase):
    def test_accepts_only_one_complete_trial(self):
        persisttrial.check_evidence(GOOD)
        mutations = {
            "no kernel marker": GOOD.replace(persisttrial.ENABLED, b"missing"),
            "duplicate kernel marker": GOOD + persisttrial.ENABLED + b"\n",
            "no overlay marker": GOOD.replace(persisttrial.VERIFIED, b"missing"),
            "duplicate overlay marker": GOOD + persisttrial.VERIFIED + b"\n",
            "no ubifs switch": GOOD.replace(persisttrial.SWITCH, b"missing"),
            "no trial start": GOOD.replace(persisttrial.STARTED, b"missing"),
            "no timeout": GOOD.replace(persisttrial.TIMEOUT, b"missing"),
            "duplicate timeout": GOOD + persisttrial.TIMEOUT + b"\n",
            "no bbt": GOOD.replace(b"Bad block table found at page 262080, version 0x01\n",
                                   b""),
            "wrong bbt page": GOOD.replace(b"page 262016", b"page 262015"),
            "wrong bbt version": GOOD.replace(b"version 0x01", b"version 0x02"),
            "timeout first": GOOD.replace(persisttrial.STARTED, b"X")
                                   .replace(persisttrial.TIMEOUT, persisttrial.STARTED)
                                   .replace(b"X", persisttrial.TIMEOUT),
            "tmpfs": GOOD + b"mount_root: switching to tmpfs overlay\n",
            "ram fallback": GOOD + b"fallback to ramoverlay\n",
            "ubi error": GOOD + b"UBI error: cannot attach mtd29\n",
            "ubifs error": GOOD + b"UBIFS error (ubi0:1 pid 1): write failed\n",
            "kernel panic": GOOD + b"Kernel panic - not syncing\n",
            "oops": GOOD + b"Oops: 96000004\n",
            "bug": GOOD + b"BUG: unable to handle page fault\n",
            "call trace": GOOD + b"Call trace:\n",
        }
        for name, console in mutations.items():
            with self.subTest(name), self.assertRaises(ValueError):
                persisttrial.check_evidence(console)


class Medium(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(persisttrial.os, "umask"))

    def test_read_once_cross_checks_digest_boot_and_verifies(self):
        data = b"m" * 32
        digest = hashlib.sha256(data).hexdigest()

        def send(args, *, stdout, check, timeout):
            self.assertEqual(args, [persisttrial.trial.DEV, "exec-out", "cat /dev/mtd29ro"])
            self.assertTrue(check)
            self.assertEqual(timeout, 190)
            stdout.write(data)

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(backup, "SIZES", {29: len(data)}), \
                patch.object(persisttrial.subprocess, "run", side_effect=send), \
                patch.object(persisttrial.install, "guard") as guard, \
                patch.object(persisttrial.install, "device_digest", return_value=digest), \
                patch.object(persisttrial.trial, "check_host"), \
                patch.object(persisttrial.trial, "read", return_value=START), \
                patch.object(persisttrial.ubitrial, "verify_expanded",
                             return_value=REPORT) as verify:
            got, report = persisttrial.read_medium(
                Path(folder), "mtd29-before", b"raw", b"volume", START, CONFIRMED,
                expected=digest)
            self.assertEqual((got, report), (digest, REPORT))
            self.assertEqual((Path(folder) / "mtd29-before").read_bytes(), data)
            self.assertEqual((Path(folder) / "mtd29-before.sha256").read_text(),
                             digest + "\n")
            source = verify.call_args.args[0]
            self.assertEqual(source.suffix, ".part")
            self.assertEqual(verify.call_args.args[1:], (b"raw", b"volume"))
            self.assertEqual(guard.call_count, 2)
            self.assertEqual(list(Path(folder).glob("*.part")), [])

    def test_rejections_happen_before_or_after_the_read(self):
        data = b"m" * 32
        digest = hashlib.sha256(data).hexdigest()

        def send(args, *, stdout, check, timeout):
            stdout.write(data)

        base = {
            "subprocess.run": patch.object(persisttrial.subprocess, "run", side_effect=send),
            "install.guard": patch.object(persisttrial.install, "guard"),
            "device_digest": patch.object(persisttrial.install, "device_digest",
                                          return_value=digest),
            "check_host": patch.object(persisttrial.trial, "check_host"),
            "read": patch.object(persisttrial.trial, "read", return_value=START),
            "verify": patch.object(persisttrial.ubitrial, "verify_expanded",
                                   return_value=REPORT),
            "SIZES": patch.object(backup, "SIZES", {29: len(data)}),
        }
        for name, patches in base.items():
            patches.start()
            self.addCleanup(patches.stop)
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with self.assertRaisesRegex(ValueError, "does not match"):
                persisttrial.read_medium(directory, "one", b"raw", b"volume", START,
                                         CONFIRMED, expected="e" * 64)
            with self.assertRaisesRegex(ValueError, "unsafe MTD29 snapshot"):
                persisttrial.read_medium(directory, "one", b"raw", b"volume", START,
                                         CONFIRMED)
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(persisttrial.subprocess, "run",
                             side_effect=lambda args, **kw: kw["stdout"].write(data[:-1])):
            with self.assertRaisesRegex(ValueError, "short MTD29"):
                persisttrial.read_medium(Path(folder), "short", b"raw", b"volume", START,
                                         CONFIRMED)
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(persisttrial.install, "device_digest", return_value="f" * 64):
                with self.assertRaisesRegex(ValueError, "changed during readback"):
                    persisttrial.read_medium(Path(folder), "changed", b"raw", b"volume",
                                             START, CONFIRMED)
            self.assertFalse((Path(folder) / "changed.sha256").exists())
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(persisttrial.trial, "read", return_value=AFTER):
                with self.assertRaisesRegex(ValueError, "boot changed"):
                    persisttrial.read_medium(Path(folder), "boot", b"raw", b"volume",
                                             START, CONFIRMED)
        with tempfile.TemporaryDirectory() as folder:
            with patch.object(persisttrial.ubitrial, "verify_expanded",
                              side_effect=ValueError("bad UBI")):
                with self.assertRaisesRegex(ValueError, "bad UBI"):
                    persisttrial.read_medium(Path(folder), "ubi", b"raw", b"volume",
                                             START, CONFIRMED)
            self.assertFalse((Path(folder) / "ubi.sha256").exists())

    def test_verified_snapshot_is_rechecked_before_reuse(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            data = b"s" * 32
            digest = hashlib.sha256(data).hexdigest()
            path = directory / "mtd29-before"
            path.write_bytes(data)
            (directory / "mtd29-before.sha256").write_text(digest + "\n")
            with patch.object(persisttrial.ubitrial, "verify_expanded",
                              return_value=REPORT) as verify:
                self.assertEqual(persisttrial.verified_snapshot(
                    directory, digest, b"raw", b"volume"), REPORT)
                verify.assert_called_once_with(path, b"raw", b"volume")
                self.assertIsNone(persisttrial.verified_snapshot(
                    directory, "e" * 64, b"raw", b"volume"))
                path.write_bytes(b"s" * 31 + b"t")
                with self.assertRaisesRegex(ValueError, "snapshot changed"):
                    persisttrial.verified_snapshot(directory, digest, b"raw", b"volume")
                path.unlink()
                with self.assertRaisesRegex(ValueError, "missing private"):
                    persisttrial.verified_snapshot(directory, digest, b"raw", b"volume")

    def test_current_medium_prefers_a_verified_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            with patch.object(persisttrial, "verified_snapshot", return_value=REPORT):
                with patch.object(persisttrial, "read_medium") as read:
                    self.assertEqual(persisttrial.current_medium(
                        directory, b"raw", b"volume", START, CONFIRMED, SNAPSHOT),
                        (SNAPSHOT, REPORT))
                    read.assert_not_called()
            with patch.object(persisttrial, "verified_snapshot", return_value=None), \
                    patch.object(persisttrial, "read_medium",
                                 return_value=(NEW_MEDIUM, REPORT)) as read:
                self.assertEqual(persisttrial.current_medium(
                    directory, b"raw", b"volume", START, CONFIRMED, NEW_MEDIUM),
                    (NEW_MEDIUM, REPORT))
                read.assert_called_once_with(directory, "mtd29-" + NEW_MEDIUM[:16],
                                             b"raw", b"volume", START, CONFIRMED,
                                             expected=NEW_MEDIUM)


class Flow(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(persisttrial.os, "umask"))
        self.enterContext(patch.object(backup, "SIZES", SIZES))

    def _execute(self, *, phase="check", exercise_error=None, console=GOOD,
                 stale=False, after_boot="new", after_root=NEW_MEDIUM,
                 wait_error=None):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        work = Path(folder)
        (work / "log").mkdir()
        directory = work / "log" / "trial-1"
        state = {"boot": WANT[27], "root": SNAPSHOT}
        bootid = [START]
        reads = []
        inspections = []
        replaces = []

        def read(cmd):
            self.assertEqual(cmd, persisttrial.trial.BOOT_ID)
            return bootid[0]

        def dev(i):
            if i == 27:
                return state["boot"]
            if i == 28:
                return WANT[28]
            if i == 29:
                return state["root"]
            return SAVED[i]

        def replace(start, ctrl, old, data):
            self.assertEqual(old, state["boot"])
            replaces.append((start, ctrl, old, data))
            state["boot"] = persisttrial.install.padded_digest(data, SIZES[27])
            return state["boot"]

        def inspect(expected, neighbor):
            inspections.append((dict(expected), neighbor))
            start = START if len(inspections) == 1 else AFTER
            return (start, CONFIRMED, NEIGHBOR)

        def reboot(args, check):
            self.assertEqual(args, [persisttrial.trial.DEV, "reboot"])
            self.assertTrue(check)
            bootid[0] = AFTER
            state["root"] = after_root
            state["boot"] = NEW if after_boot == "new" else after_boot

        def pstore(item):
            if bootid[0] == START:
                return b"old " + item.encode()
            if stale:
                return b"old console"
            return GOOD if item == "console" else b"fresh dmesg"

        def capture(log, previous):
            (log / "console.log").write_bytes(console)
            return []

        def reader(folder, name, raw, volume, start, ctrl, expected=None):
            reads.append((name, raw, volume, start, ctrl, expected))
            return (SNAPSHOT, REPORT) if name == "mtd29-before" else (expected, REPORT)

        def exercise(boot, parts, log, selected):
            self.assertEqual(selected, phase)
            if exercise_error is not None:
                raise exercise_error
            return None

        wait = Mock(return_value=AFTER)
        if wait_error is not None:
            wait.side_effect = wait_error
        with contextlib.ExitStack() as stack:
            def patch_object(target, name, **kwargs):
                return stack.enter_context(patch.object(target, name, **kwargs))
            patch_object(persisttrial, "WORK", new=work)
            patch_object(persisttrial.install, "candidate", return_value=PARTS)
            patch_object(persisttrial.persistimage, "load_boot", return_value=TRIAL)
            patch_object(persisttrial.bench, "pin_package",
                         return_value=(work / "pinned", WANT))
            patch_object(persisttrial.install, "recovery_manifest", return_value=SAVED)
            patch_object(persisttrial.nfitrial, "check_neighbor", return_value=NEIGHBOR)
            patch_object(persisttrial.nfitrial, "inspect", side_effect=inspect)
            patch_object(persisttrial.nfitrial, "replace_boot", side_effect=replace)
            patch_object(persisttrial.trial, "check_host")
            patch_object(persisttrial.trial, "read", side_effect=read)
            patch_object(persisttrial.trial, "control", return_value=CONFIRMED)
            choose = patch_object(persisttrial.trial, "choose_a")
            patch_object(persisttrial.trial, "check_running")
            patch_object(persisttrial.install, "guard")
            patch_object(persisttrial.install, "device_digest", side_effect=dev)
            root_write = patch_object(persisttrial.install, "write_partition")
            patch_object(persisttrial.ubiprobe, "fixed_volume", return_value=b"volume")
            reader_mock = patch_object(persisttrial, "read_medium", side_effect=reader)
            patch_object(persisttrial, "verified_snapshot", return_value=None)
            patch_object(persisttrial.bench, "pstore_record", side_effect=pstore)
            patch_object(persisttrial.bench, "capture", side_effect=capture)
            reboot_mock = patch_object(persisttrial.subprocess, "run", side_effect=reboot)
            patch_object(persisttrial.nfitrial, "wait_b", new=wait)
            manage = patch_object(persisttrial.persistusb, "exercise", side_effect=exercise)
            error = None
            try:
                persisttrial.execute(KEY, "trial-1", SNAPSHOT, phase)
            except (ValueError, TimeoutError) as caught:
                error = caught
            return {
                "error": error, "directory": directory, "state": state,
                "choose": choose, "root_write": root_write, "replace": replaces,
                "reads": reads, "reader": reader_mock, "manage": manage,
                "reboot": reboot_mock, "wait": wait, "inspections": inspections,
                "choose_args": choose.call_args_list,
            }

    def test_one_write_one_trial_and_boot_only_restore(self):
        outcome = self._execute()
        self.assertIsNone(outcome["error"])
        directory = outcome["directory"]
        self.assertEqual(outcome["choose"].call_count, 1)
        outcome["root_write"].assert_not_called()
        self.assertEqual(outcome["replace"],
                         [(START, CONFIRMED, WANT[27], TRIAL),
                          (AFTER, CONFIRMED, NEW, PARTS[27])])
        self.assertEqual(outcome["reads"][0][0], "mtd29-before")
        self.assertEqual(outcome["reads"][0][5], SNAPSHOT)
        self.assertEqual(outcome["reads"][1][0], "mtd29-after")
        self.assertEqual(outcome["reads"][1][5], NEW_MEDIUM)
        outcome["manage"].assert_called_once_with(TRIAL, PARTS, directory, "check")
        outcome["reboot"].assert_called_once_with([persisttrial.trial.DEV, "reboot"], check=True)
        self.assertEqual(outcome["inspections"][0][0],
                         {27: WANT[27], 28: WANT[28], 29: SNAPSHOT})
        self.assertEqual(outcome["inspections"][1][0],
                         {27: NEW, 28: WANT[28], 29: NEW_MEDIUM})
        self.assertEqual(len(outcome["inspections"]), 2)
        self.assertEqual((directory / "kernel.sha256").read_text(), KEY + "\n")
        self.assertEqual((directory / "snapshot.sha256").read_text(), SNAPSHOT + "\n")
        self.assertEqual((directory / "neighbor.sha256").read_text(), NEIGHBOR + "\n")
        self.assertEqual((directory / "boot.img").read_bytes(), TRIAL)
        previous = (directory / "trial" / "previous.sha256").read_text().splitlines()
        self.assertEqual(len(previous), 2)
        result = (directory / "result").read_text()
        self.assertIn("target boot_a " + WANT[27], result)
        self.assertIn("MTD29 " + NEW_MEDIUM, result)
        self.assertIn("fallback mtd40 " + SAVED[40], result)
        self.assertIn("fallback mtd41 " + SAVED[41], result)
        self.assertIn("management PASS check", result)
        self.assertIn("next snapshot " + NEW_MEDIUM, result)

    def test_after_state_is_snapshotted_even_when_unchanged(self):
        outcome = self._execute(after_root=SNAPSHOT)
        self.assertIsNone(outcome["error"])
        self.assertEqual(outcome["reads"][1][0], "mtd29-after")
        self.assertEqual(outcome["reads"][1][5], SNAPSHOT)
        self.assertIn("MTD29 " + SNAPSHOT,
                      (outcome["directory"] / "result").read_text())

    def test_management_failure_restores_but_never_passes(self):
        outcome = self._execute(exercise_error=ValueError("no management link"))
        self.assertIsNotNone(outcome["error"])
        self.assertIn("management failed: no management link", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 2)
        self.assertEqual(outcome["state"]["boot"], WANT[27])
        self.assertEqual(outcome["choose"].call_count, 1)
        self.assertIn("management FAIL: no management link",
                      (outcome["directory"] / "result").read_text())

    def test_bad_console_evidence_restores_boot_a(self):
        outcome = self._execute(console=GOOD.replace(persisttrial.VERIFIED, b"missing"))
        self.assertIsNotNone(outcome["error"])
        self.assertIn("confirmation failed", str(outcome["error"]))
        self.assertIn("RG-OVERLAY verified persistent trial", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 2)
        self.assertIn("console FAIL:", (outcome["directory"] / "result").read_text())

    def test_kernel_or_ubi_error_stops_before_restoring(self):
        outcome = self._execute(console=GOOD + b"UBI error: cannot attach mtd29\n")
        self.assertIsNotNone(outcome["error"])
        self.assertIn("kernel or UBI error", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 1)
        self.assertEqual(outcome["state"]["boot"], NEW)
        result = (outcome["directory"] / "result").read_text()
        self.assertIn("mode fault", result)
        self.assertIn("boot_a " + NEW, result)
        self.assertIn("console FAIL:", result)

    def test_tmpfs_fallback_is_a_confirmation_failure_not_a_write_stop(self):
        outcome = self._execute(
            console=GOOD + b"mount_root: switching to tmpfs overlay\n")
        self.assertIsNotNone(outcome["error"])
        self.assertIn("confirmation failed", str(outcome["error"]))
        self.assertNotIn("kernel or UBI error", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 2)

    def test_stale_console_restores_boot_a(self):
        outcome = self._execute(stale=True)
        self.assertIsNotNone(outcome["error"])
        self.assertIn("stale trial console", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 2)

    def test_unexpected_boot_stops_before_restore(self):
        outcome = self._execute(after_boot=b"unknown")
        self.assertIsNotNone(outcome["error"])
        self.assertIn("unexpected boot_a", str(outcome["error"]))
        self.assertEqual(len(outcome["replace"]), 1)
        self.assertFalse((outcome["directory"] / "result").exists())

    def test_wait_timeout_cannot_restore_an_unreachable_slot(self):
        outcome = self._execute(wait_error=TimeoutError("B did not return"))
        self.assertIsInstance(outcome["error"], TimeoutError)
        self.assertEqual(len(outcome["replace"]), 1)


class Preflight(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(persisttrial.os, "umask"))
        self.enterContext(patch.object(backup, "SIZES", SIZES))

    def test_read_only_preflight_checks_every_gate(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(persisttrial, "WORK", Path(folder)), \
                patch.object(persisttrial.trial, "check_host"), \
                patch.object(persisttrial.install, "candidate", return_value=PARTS), \
                patch.object(persisttrial.persistimage, "load_boot", return_value=TRIAL), \
                patch.object(persisttrial.install, "recovery_manifest", return_value=SAVED), \
                patch.object(persisttrial.nfitrial, "check_neighbor", return_value=NEIGHBOR), \
                patch.object(persisttrial.nfitrial, "inspect",
                             return_value=(START, CONFIRMED, NEIGHBOR)) as inspect, \
                patch.object(persisttrial.install, "device_digest",
                             side_effect=lambda i: {27: WANT[27], 40: SAVED[40],
                                                    41: SAVED[41]}[i]) as digest, \
                patch.object(persisttrial.ubiprobe, "fixed_volume", return_value=b"volume"), \
                patch.object(persisttrial, "read_medium",
                             return_value=(SNAPSHOT, REPORT)) as reader:
            result = persisttrial.preflight(KEY, SNAPSHOT)
            inspect.assert_called_once_with(
                {27: WANT[27], 28: WANT[28], 29: SNAPSHOT}, NEIGHBOR)
            reader.assert_called_once()
            args, kwargs = reader.call_args
            self.assertEqual(args[2:], (PARTS[29], b"volume", START, CONFIRMED))
            self.assertEqual(kwargs, {"expected": SNAPSHOT})
            self.assertEqual([call(27), call(40), call(41)], digest.call_args_list)
            self.assertEqual(result, (SNAPSHOT, REPORT, SAVED, NEIGHBOR, START, CONFIRMED))

    def test_rejects_an_original_boot_digest_before_device_access(self):
        with patch.object(persisttrial.trial, "check_host"), \
                patch.object(persisttrial.install, "candidate", return_value=PARTS), \
                patch.object(persisttrial.persistimage, "load_boot",
                             return_value=PARTS[27]), \
                patch.object(persisttrial, "device_state") as state:
            with self.assertRaisesRegex(ValueError, "does not differ"):
                persisttrial.preflight(KEY, SNAPSHOT)
            state.assert_not_called()

    def test_rejects_a_changed_fallback(self):
        with patch.object(persisttrial.trial, "check_host"), \
                patch.object(persisttrial.install, "candidate", return_value=PARTS), \
                patch.object(persisttrial.persistimage, "load_boot", return_value=TRIAL), \
                patch.object(persisttrial.install, "recovery_manifest", return_value=SAVED), \
                patch.object(persisttrial.nfitrial, "check_neighbor", return_value=NEIGHBOR), \
                patch.object(persisttrial.nfitrial, "inspect",
                             return_value=(START, CONFIRMED, NEIGHBOR)), \
                patch.object(persisttrial.install, "device_digest",
                             side_effect=lambda i: {27: WANT[27], 40: "changed",
                                                    41: SAVED[41]}[i]):
            with self.assertRaisesRegex(ValueError, "fallback changed"):
                persisttrial.preflight(KEY, SNAPSHOT)


class Interrupted(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(persisttrial.os, "umask"))
        self.enterContext(patch.object(backup, "SIZES", SIZES))

    def _directory(self, work, *, boot=TRIAL, kernel=KEY, snapshot=SNAPSHOT,
                   baseline=True, console=None, baseline_link=False,
                   neighbor_link=False):
        directory = work / "log" / "lab"
        directory.mkdir(parents=True)
        (directory / "kernel.sha256").write_text(kernel + "\n")
        (directory / "snapshot.sha256").write_text(snapshot + "\n")
        if neighbor_link:
            target = work / "neighbor.target"
            target.write_text(NEIGHBOR + "\n")
            (directory / "neighbor.sha256").symlink_to(target)
        else:
            (directory / "neighbor.sha256").write_text(NEIGHBOR + "\n")
        (directory / "boot.img").write_bytes(boot)
        (directory / "boot.sha256").write_text(hashlib.sha256(boot).hexdigest() + "\n")
        (directory / "install").mkdir()
        (directory / "trial").mkdir()
        if console is not None:
            (directory / "trial" / "console.log").write_bytes(console)
        if baseline:
            (directory / "trial" / "previous.sha256").write_text(
                hashlib.sha256(b"dmesg").hexdigest() + "\n"
                + hashlib.sha256(GOOD).hexdigest() + "\n")
        if baseline_link:
            target = work / "baseline"
            (directory / "trial").rename(target)
            (directory / "trial").symlink_to(target)
        return directory

    def _inspect(self, work, *, boot=NEW, root=SNAPSHOT, restore=False, faults=(),
                 baseline=True, console=None, baseline_link=False,
                 neighbor_link=False, private_boot=TRIAL, read_ids=None):
        directory = self._directory(work, boot=private_boot, baseline=baseline,
                                    console=console, baseline_link=baseline_link,
                                    neighbor_link=neighbor_link)
        capture = Mock(return_value=list(faults))
        replace = Mock()
        check = Mock(return_value=(START, CONFIRMED, NEIGHBOR))
        current = Mock(return_value=(root, REPORT))
        read = Mock(return_value=START)
        if read_ids is not None:
            read = Mock(side_effect=read_ids)
        with (patch.object(persisttrial, "WORK", work),
              patch.object(persisttrial.install, "candidate", return_value=PARTS),
              patch.object(persisttrial.persistimage, "load_boot",
                           return_value=TRIAL),
              patch.object(persisttrial.ubiprobe, "fixed_volume", return_value=b"volume"),
              patch.object(persisttrial.trial, "check_host"),
              patch.object(persisttrial.trial, "read", read),
              patch.object(persisttrial.trial, "control", return_value=CONFIRMED),
              patch.object(persisttrial.trial, "choose_a") as choose,
              patch.object(persisttrial.trial, "check_running"),
              patch.object(persisttrial.install, "guard"),
              patch.object(persisttrial.install, "recovery_manifest", return_value=SAVED),
              patch.object(persisttrial.install, "device_digest",
                           side_effect=lambda i: {27: boot, 28: WANT[28], 29: root,
                                                  40: SAVED[40], 41: SAVED[41]}[i]),
              patch.object(persisttrial, "current_medium", current),
              patch.object(persisttrial.nfitrial, "inspect", check),
              patch.object(persisttrial.nfitrial, "replace_boot", replace),
              patch.object(persisttrial.bench, "capture", capture)):
            try:
                result = persisttrial.inspect_interrupted(KEY, "lab", SNAPSHOT, restore)
                error = None
            except ValueError as caught:
                result, error = None, caught
            outcome = {
                "result": result, "error": error, "directory": directory,
                "choose": choose, "replace": replace, "check": check,
                "capture": capture, "current": current,
                "files": sorted(p.name for p in directory.iterdir()),
            }
            if (directory / "result").exists():
                outcome["record"] = (directory / "result").read_text()
            return outcome

    def test_read_only_classification_and_unknown_states(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, root=SNAPSHOT)
            self.assertEqual(outcome["result"], (NEW, SNAPSHOT))
            self.assertIsNone(outcome["error"])
            outcome["replace"].assert_not_called()
            outcome["choose"].assert_not_called()
            self.assertEqual(outcome["check"].call_count, 1)
            self.assertIn("mode inspect", outcome["record"])
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=WANT[27], root=NEW_MEDIUM)
            self.assertEqual(outcome["result"], (WANT[27], NEW_MEDIUM))
            outcome["replace"].assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=b"unexpected", root=SNAPSHOT)
            self.assertIsNotNone(outcome["error"])
            self.assertIn("unexpected boot_a", str(outcome["error"]))
            outcome["replace"].assert_not_called()
            outcome["current"].assert_not_called()
            self.assertFalse((outcome["directory"] / "result").exists())

    def test_restore_only_replaces_boot_a_once(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, root=NEW_MEDIUM, restore=True)
            self.assertEqual(outcome["result"], (WANT[27], NEW_MEDIUM))
            outcome["capture"].assert_called_once()
            outcome["replace"].assert_called_once_with(
                START, CONFIRMED, NEW, PARTS[27])
            outcome["check"].assert_called_once()
            outcome["choose"].assert_not_called()
            self.assertIn("target boot_a " + WANT[27], outcome["record"])
            self.assertIn("MTD29 " + NEW_MEDIUM, outcome["record"])

    def test_already_original_needs_no_write(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=WANT[27], root=NEW_MEDIUM,
                                    restore=True)
            self.assertEqual(outcome["result"], (WANT[27], NEW_MEDIUM))
            outcome["replace"].assert_not_called()
            outcome["capture"].assert_not_called()
            self.assertEqual(outcome["check"].call_count, 1)

    def test_new_pstore_fault_blocks_the_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, restore=True,
                                    faults=("console",))
            self.assertIsNotNone(outcome["error"])
            self.assertIn("kernel fault", str(outcome["error"]))
            outcome["replace"].assert_not_called()

    def test_missing_baseline_blocks_the_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, restore=True,
                                    baseline=False)
            self.assertIsNotNone(outcome["error"])
            self.assertIn("missing pstore baseline", str(outcome["error"]))
            outcome["replace"].assert_not_called()

    def test_private_boot_is_rebuilt_from_the_signed_candidate(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), private_boot=b"forged boot")
            self.assertIsNotNone(outcome["error"])
            self.assertIn("does not match the signed candidate", str(outcome["error"]))
            outcome["replace"].assert_not_called()
            outcome["check"].assert_not_called()

    def test_neighbor_and_baseline_links_are_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), neighbor_link=True)
            self.assertIsNotNone(outcome["error"])
            self.assertIn("unsafe neighbor record", str(outcome["error"]))
            outcome["replace"].assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, restore=True,
                                    baseline_link=True)
            self.assertIsNotNone(outcome["error"])
            self.assertIn("unsafe trial baseline directory", str(outcome["error"]))
            outcome["replace"].assert_not_called()

    def test_trial_console_fault_blocks_the_restore(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, restore=True,
                                    console=b"boot\nUBI error: cannot attach mtd29\n")
            self.assertIsNotNone(outcome["error"])
            self.assertIn("kernel or UBI error", str(outcome["error"]))
            outcome["replace"].assert_not_called()

    def test_boot_id_is_checked_after_the_medium(self):
        with tempfile.TemporaryDirectory() as folder:
            outcome = self._inspect(Path(folder), boot=NEW, restore=True,
                                    read_ids=[START, START, AFTER])
            self.assertIsNotNone(outcome["error"])
            self.assertIn("boot changed during MTD29 check", str(outcome["error"]))
            outcome["replace"].assert_not_called()

    def test_record_keeps_an_existing_inspection_result(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            result = directory / "result"
            result.write_text("keep\n")
            persisttrial.record(directory, "inspect", KEY, TRIAL, WANT[27],
                                SNAPSHOT, WANT, SAVED)
            self.assertEqual(result.read_text(), "keep\n")
            persisttrial.record(directory, "restore", KEY, TRIAL, WANT[27],
                                SNAPSHOT, WANT, SAVED)
            self.assertIn("mode restore", result.read_text())
            target = directory / "elsewhere"
            target.write_text("x")
            result.unlink()
            result.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "unsafe result record"):
                persisttrial.record(directory, "restore", KEY, TRIAL, WANT[27],
                                    SNAPSHOT, WANT, SAVED)

    def test_wrong_records_and_unsafe_directory_stop_before_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            self._directory(work, kernel="e" * 64)
            with patch.object(persisttrial, "WORK", work), \
                    self.assertRaisesRegex(ValueError, "wrong interrupted trial"):
                persisttrial.inspect_interrupted(KEY, "lab", SNAPSHOT, False)
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            self._directory(work, snapshot="e" * 64)
            with patch.object(persisttrial, "WORK", work), \
                    self.assertRaisesRegex(ValueError, "wrong known MTD29"):
                persisttrial.inspect_interrupted(KEY, "lab", SNAPSHOT, False)
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            target = work / "target"
            target.mkdir()
            (work / "log").mkdir()
            (work / "log" / "lab").symlink_to(target)
            with patch.object(persisttrial, "WORK", work), \
                    self.assertRaisesRegex(ValueError, "unsafe interrupted"):
                persisttrial.inspect_interrupted(KEY, "lab", SNAPSHOT, False)


class Cli(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))

    def test_modes_map_to_run(self):
        with patch.object(persisttrial, "run") as run:
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT])
            run.assert_called_once_with(KEY, "lab", False, interrupted=False,
                                        restore=False, snapshot=SNAPSHOT,
                                        phase="observe")
            run.reset_mock()
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT,
                               "--write-boot-and-reboot", "--phase", "save"])
            run.assert_called_once_with(KEY, "lab", True, interrupted=False,
                                        restore=False, snapshot=SNAPSHOT,
                                        phase="save")
            run.reset_mock()
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT,
                               "--inspect-interrupted"])
            run.assert_called_once_with(KEY, "lab", False, interrupted=True,
                                        restore=False, snapshot=SNAPSHOT,
                                        phase="observe")
            run.reset_mock()
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT,
                               "--restore-boot-only"])
            run.assert_called_once_with(KEY, "lab", False, interrupted=True,
                                        restore=True, snapshot=SNAPSHOT,
                                        phase="observe")

    def test_argument_rejections(self):
        with patch.object(persisttrial, "run"), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            persisttrial.main([KEY, "lab"])
        with patch.object(persisttrial, "run"), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT,
                               "--inspect-interrupted", "--restore-boot-only"])
        with patch.object(persisttrial, "run"), \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            persisttrial.main([KEY, "lab", "--snapshot-sha256", SNAPSHOT,
                               "--phase", "unknown"])
        for kwargs in ({"snapshot": "not-a-digest"},
                       {"snapshot": SNAPSHOT, "phase": "unknown"},
                       {"snapshot": SNAPSHOT, "restore": True},
                       {"snapshot": SNAPSHOT, "write": True, "interrupted": True}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                persisttrial.run(KEY, "lab", **kwargs)

    def test_module_entry_point(self):
        help_run = subprocess.run([sys.executable, "-B", "-m", "firmware.persisttrial",
                                   "--help"], cwd=TOP, capture_output=True, text=True)
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn("--snapshot-sha256", help_run.stdout)
        self.assertIn("--write-boot-and-reboot", help_run.stdout)
        self.assertIn("--phase", help_run.stdout)
        empty = subprocess.run([sys.executable, "-B", "-m", "firmware.persisttrial"],
                               cwd=TOP, capture_output=True, text=True)
        self.assertEqual(empty.returncode, 2)
        self.assertIn("usage", empty.stderr.lower())


if __name__ == "__main__":
    unittest.main()
