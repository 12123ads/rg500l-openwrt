"""Offline tests for the guarded rootfs_a UBIFS trial controller.

Device state, probe boots and pstore contents are synthetic.  The UBI image
fragments use the real on-disk headers, ubiprobe.fixed_volume and
persistcheck.verify_stream, and the controller is exercised through its module
entry point.
"""
import contextlib
import hashlib
import io
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

from firmware import TOP, backup, persistcheck, root, ubi, ubitrial
from tests.test_persistcheck import ec_header, layout_pebs, peb, vid_header, volume_table

PEB, PAGE, LEB = ubi.PEB, ubi.PAGE, ubi.LEB
ROOT_COUNT = 24
DATA_SIZE = 916
KEY = "a" * 64
START = b"01234567-89ab-cdef-0123-456789abcdef"
AFTER1 = b"11234567-89ab-cdef-0123-456789abcdef"
AFTER2 = b"22234567-89ab-cdef-0123-456789abcdef"
CONFIRMED = "0e0600000f010100"
NEIGHBOR = "b" * 64


ROOT_DATA = tuple(bytes([index + 1]) * LEB for index in range(ROOT_COUNT))


def candidate_raw(root_data=ROOT_DATA):
    table = volume_table(len(root_data), 5, flags=1)
    blocks = layout_pebs(table)
    blocks += [peb(ec_header(), vid_header(0, index, body=body), body)
               for index, body in enumerate(root_data)]
    return b"".join(blocks)


def expanded_raw(root_data=ROOT_DATA, data_lnums=((0, b"A" * LEB),),
                 root_order=None):
    table = volume_table(len(root_data), DATA_SIZE)
    blocks = layout_pebs(table)
    order = range(len(root_data)) if root_order is None else root_order
    for lnum in order:
        body = root_data[lnum]
        blocks.append(peb(ec_header(), vid_header(0, lnum, body=body), body))
    for lnum, body in data_lnums:
        blocks.append(peb(ec_header(), vid_header(1, lnum, copy=1, body=body), body))
    return b"".join(blocks)


CANDIDATE_RAW = candidate_raw()


def parts():
    return {27: b"original boot", 28: b"root signature", 29: CANDIDATE_RAW}


def report(**changes):
    value = {"rootfs_leb": ROOT_COUNT, "rootfs_data_leb": DATA_SIZE,
             "layout_copies": 2, "mapped_data_leb": 3, "free_peb": 0,
             "erased_peb": 900, "image_seq": 0x2000,
             "root_sha256": hashlib.sha256(b"volume").hexdigest()}
    value.update(changes)
    return value


class UbiTrial(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(ubitrial.os, "umask"))

    def test_fixed_volume_accepts_installed_a(self):
        volume = ubitrial.ubiprobe.fixed_volume(parts()[29])
        self.assertEqual(len(volume), ROOT_COUNT * LEB)
        self.assertEqual(root.check_space(len(volume)), DATA_SIZE)

    def test_fixed_volume_rejections(self):
        raw = CANDIDATE_RAW
        cases = {
            "short image": raw[:-PEB],
            "moved layout": raw[:PEB] + raw[2 * PEB:3 * PEB] + raw[2 * PEB:],
            "data volume": raw[:2 * PEB] + peb(
                ec_header(), vid_header(1, 0, copy=1, body=b"x" * LEB), b"x" * LEB)
            + raw[3 * PEB:],
        }
        for name, bad in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                ubitrial.ubiprobe.fixed_volume(bad)

    def test_evidence_requires_each_marker(self):
        good = (b"log\n" + ubitrial.MARKER + b"\n" + ubitrial.RESULTS["seed"]
                + b"\nBad block table found at page 262080, version 0x01"
                + b"\nBad block table found at page 262016, version 0x01\n")
        ubitrial.check_evidence(good, "seed")
        mutations = {
            "marker": good.replace(ubitrial.MARKER, b"marker missing"),
            "pass": good.replace(ubitrial.RESULTS["seed"], b"RG-UBI seed FAIL"),
            "fail": good + b"\nRG-UBI FAIL\n",
            "conflict": good + b"RG-UBI verify PASS\n",
            "duplicate": good + good,
            "unexpected suffix": good.replace(b"seed PASS", b"seed PASSED"),
            "different table version": good.replace(b"0x01", b"0x010"),
            "late fault": good + b"UBIFS error (ubi0:1 pid 1): write failed\n",
            "rejected": good + b"\nRG-UBI rejected line 9\n",
            "ubi": good + b"\nUBI error: cannot attach mtd29\n",
            "kernel": good + b"\nKernel panic - not syncing\n",
            "bbt0": good.replace(b"page 262080", b"page 262081"),
            "bbt1": good.replace(b"page 262016", b"page 262015"),
        }
        for name, console in mutations.items():
            with self.subTest(name), self.assertRaises(ValueError):
                ubitrial.check_evidence(console, "seed")
        with self.assertRaises(ValueError):
            ubitrial.check_evidence(good, "verify")

    def test_verify_expanded_reads_full_snapshot(self):
        candidate = CANDIDATE_RAW
        volume = ubitrial.ubiprobe.fixed_volume(candidate)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "mtd29"

            def check(data):
                pebs = len(data) // PEB
                with patch.object(persistcheck, "TOTAL_PEBS", pebs), \
                        patch.object(persistcheck, "SIZE", len(data)):
                    return ubitrial.verify_expanded(path, candidate, volume)

            raw = expanded_raw()
            path.write_bytes(raw)
            # A device snapshot has 1024 PEBs; shortening the virtual size keeps
            # this test fast while exercising the real persistcheck reader.
            result = check(raw)
            self.assertEqual(result["rootfs_leb"], ROOT_COUNT)
            self.assertEqual(result["rootfs_data_leb"], DATA_SIZE)
            self.assertEqual(result["mapped_data_leb"], 1)
            bad = bytearray(raw)
            bad[3 * PEB + 2 * PAGE] ^= 1
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                check(bad)
            path.write_bytes(expanded_raw(root_order=list(reversed(range(ROOT_COUNT)))))
            with self.assertRaisesRegex(ValueError, "moved or changed"):
                check(expanded_raw(root_order=list(reversed(range(ROOT_COUNT)))))
            path.write_bytes(expanded_raw(data_lnums=()))
            with self.assertRaisesRegex(ValueError, "mapped configuration"):
                check(expanded_raw(data_lnums=()))

    def test_read_a_end_to_end(self):
        raw = expanded_raw()
        candidate = CANDIDATE_RAW
        volume = ubitrial.ubiprobe.fixed_volume(candidate)
        digest = hashlib.sha256(raw).hexdigest()

        def send(args, *, stdout, check, timeout):
            self.assertEqual(args, [ubitrial.trial.DEV, "exec-out", "cat /dev/mtd29ro"])
            self.assertTrue(check)
            self.assertEqual(timeout, 190)
            stdout.write(raw)

        with tempfile.TemporaryDirectory() as folder:
            with (patch.object(ubitrial.subprocess, "run", side_effect=send),
                  patch.object(ubitrial.install, "device_digest", return_value=digest),
                  patch.object(ubitrial.backup, "SIZES", {29: len(raw)}),
                  patch.object(ubitrial.persistcheck, "TOTAL_PEBS",
                               len(raw) // PEB),
                  patch.object(ubitrial.persistcheck, "SIZE", len(raw)),
                  patch.object(ubitrial.trial, "check_host")):
                got, result = ubitrial.read_a(Path(folder), candidate, volume, "seed")
            self.assertEqual(got, digest)
            self.assertEqual(result["rootfs_data_leb"], DATA_SIZE)
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_preflight_uses_real_fixed_volume_and_stops_on_bad_pair(self):
        with (patch.object(ubitrial.trial, "check_host"),
              patch.object(ubitrial.install, "candidate", return_value=parts()),
              patch.object(ubitrial.ubiprobe, "load_pair",
                           side_effect=ValueError("bad probe pair")) as load,
              patch.object(ubitrial.nfitrial, "inspect") as inspect):
            with self.assertRaisesRegex(ValueError, "bad probe pair"):
                ubitrial.preflight(KEY)
            load.assert_called_once()
            inspect.assert_not_called()

    def test_preflight_checks_every_gate(self):
        candidate = parts()
        pair = {"seed": b"seed", "verify": b"verify"}
        saved = {40: "fallback boot", 41: "fallback signature"}
        with (patch.object(ubitrial.trial, "check_host"),
              patch.object(ubitrial.install, "candidate", return_value=candidate),
              patch.object(ubitrial.ubiprobe, "load_pair", return_value=pair),
              patch.object(ubitrial.install, "recovery_manifest", return_value=saved),
              patch.object(ubitrial.install, "device_digest",
                           side_effect=lambda i: saved[i]),
              patch.object(ubitrial.nfitrial, "inspect",
                           return_value=(START, CONFIRMED, NEIGHBOR)) as inspect,
              patch.object(ubitrial.install, "guard")):
            result = ubitrial.preflight(KEY)
            want = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                    for i, data in candidate.items()}
            self.assertEqual(result, (candidate, pair, ubitrial.ubiprobe.fixed_volume(candidate[29]),
                                      want, saved, NEIGHBOR, START, CONFIRMED))
            inspect.assert_called_once_with(want)

    def test_preflight_rejects_non_fixed_candidate(self):
        candidate = parts()
        candidate[29] = CANDIDATE_RAW[:-PEB]
        with (patch.object(ubitrial.trial, "check_host"),
              patch.object(ubitrial.install, "candidate", return_value=candidate),
              patch.object(ubitrial.ubiprobe, "load_pair") as load,
              patch.object(ubitrial.nfitrial, "inspect") as inspect):
            with self.assertRaisesRegex(ValueError, "exactly 26"):
                ubitrial.preflight(KEY)
            load.assert_not_called()
            inspect.assert_not_called()

    def test_default_run_is_read_only(self):
        with (patch.object(ubitrial, "preflight") as preflight,
              patch.object(ubitrial, "finish") as finish):
            preflight.return_value = (parts(), {}, b"", {}, {}, NEIGHBOR,
                                      START, CONFIRMED)
            ubitrial.run(KEY, "lab")
            preflight.assert_called_once_with(KEY)
            finish.assert_not_called()

    def test_write_run_pins_then_finishes(self):
        candidate = parts()
        pair = {"seed": b"seed", "verify": b"verify"}
        want = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                for i, data in candidate.items()}
        saved = {40: "b40", 41: "b41"}
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "log").mkdir()
            with (patch.object(ubitrial, "WORK", work),
                  patch.object(ubitrial, "preflight",
                               return_value=(candidate, pair, b"", want, saved,
                                             NEIGHBOR, START, CONFIRMED)),
                  patch.object(ubitrial.bench, "pin_package",
                               return_value=(work / "pinned", want)) as pin,
                  patch.object(ubitrial.install, "candidate",
                               return_value=candidate),
                  patch.object(ubitrial, "finish") as finish):
                ubitrial.run(KEY, "lab", execute=True)
            directory = work / "log" / "lab"
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
            self.assertEqual((directory / "kernel.sha256").read_text(), KEY + "\n")
            self.assertEqual((directory / "neighbor.sha256").read_text(), NEIGHBOR + "\n")
            pin.assert_called_once_with(directory)
            finish.assert_called_once_with(directory, pair, candidate, b"", want,
                                           saved, NEIGHBOR, START, CONFIRMED)

    def test_write_run_refuses_changed_pin_and_existing_directory(self):
        candidate = parts()
        want = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                for i, data in candidate.items()}
        saved = {40: "b40", 41: "b41"}
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            (work / "log").mkdir()
            with (patch.object(ubitrial, "WORK", work),
                  patch.object(ubitrial, "preflight",
                               return_value=(candidate, {}, b"", want, saved,
                                             NEIGHBOR, START, CONFIRMED)),
                  patch.object(ubitrial.bench, "pin_package",
                               return_value=(work / "pinned", {})),
                  patch.object(ubitrial.install, "candidate",
                               return_value=candidate),
                  patch.object(ubitrial, "finish") as finish):
                with self.assertRaisesRegex(ValueError, "candidate changed"):
                    ubitrial.run(KEY, "lab", execute=True)
                finish.assert_not_called()
            shutil.rmtree(work / "log" / "lab")
            (work / "log" / "lab").mkdir()
            with (patch.object(ubitrial, "WORK", work),
                  patch.object(ubitrial, "preflight") as preflight):
                with self.assertRaisesRegex(ValueError, "unsafe trial directory"):
                    ubitrial.run(KEY, "lab", execute=True)
                preflight.assert_not_called()

    def test_finish_seed_verify_and_restore_boot_only(self):
        candidate = parts()
        volume = ubitrial.ubiprobe.fixed_volume(candidate[29])
        pair = {"seed": b"seed boot", "verify": b"verify boot"}
        saved = {40: "fallback boot", 41: "fallback signature"}
        original = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                    for i, data in candidate.items()}
        want = dict(original)
        calls = []

        def replace(start, ctrl, old, data):
            calls.append((start, ctrl, old, data))
            return ubitrial.install.padded_digest(data, backup.SIZES[27])

        def capture(folder, previous):
            folder.mkdir(exist_ok=True)
            (folder / "console.log").write_bytes(b"console")
            return []

        reports = report(), report(mapped_data_leb=4)
        snapshots = []

        def inspect_state(state, neighbor):
            snapshots.append(dict(state))
            return [(AFTER1, CONFIRMED, NEIGHBOR),
                    (AFTER2, CONFIRMED, NEIGHBOR)][len(snapshots) - 1]

        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / "lab"
            directory.mkdir()
            with (patch.object(ubitrial.trial, "check_host"),
                  patch.object(ubitrial.bench, "pstore_record",
                               side_effect=[b"d0", b"c0", b"c1",
                                            b"d1", b"c2", b"c3"]),
                  patch.object(ubitrial.bench, "capture", side_effect=capture),
                  patch.object(ubitrial, "check_evidence"),
                  patch.object(ubitrial.nfitrial, "replace_boot",
                               side_effect=replace),
                  patch.object(ubitrial.install, "guard"),
                  patch.object(ubitrial.trial, "choose_a"),
                  patch.object(ubitrial.trial, "read",
                               side_effect=[START, AFTER1, AFTER1, AFTER2]),
                  patch.object(ubitrial.subprocess, "run") as reboot,
                  patch.object(ubitrial.nfitrial, "wait_b",
                               side_effect=[AFTER1, AFTER2]),
                  patch.object(ubitrial, "read_a",
                               side_effect=[("expanded-1", reports[0]),
                                            ("expanded-2", reports[1])]) as reader,
                  patch.object(ubitrial.install, "device_digest",
                               side_effect=lambda i: saved[i]) as digests,
                  patch.object(ubitrial.nfitrial, "inspect",
                               side_effect=inspect_state) as inspect):
                ubitrial.finish(directory, pair, candidate, volume, want, saved,
                                NEIGHBOR, START, CONFIRMED)
        self.assertEqual([entry[3] for entry in calls],
                         [pair["seed"], pair["verify"], candidate[27]])
        self.assertEqual([entry[0] for entry in calls],
                         [START, AFTER1, AFTER2])
        self.assertTrue(all(entry[1] == CONFIRMED for entry in calls))
        self.assertEqual(reboot.call_count, 2)
        reboot.assert_called_with([ubitrial.trial.DEV, "reboot"], check=True)
        self.assertEqual(reader.call_args_list[0].args[1], candidate[29])
        self.assertEqual(reader.call_args_list[1].args[1], candidate[29])
        self.assertEqual(snapshots[0][29], "expanded-1")
        self.assertEqual(snapshots[1][27],
                         ubitrial.install.padded_digest(pair["verify"],
                                                        backup.SIZES[27]))
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[1][29], "expanded-2")
        for i in (40, 41):
            self.assertEqual(digests.call_args_list.count(call(i)), 2)

    def test_finish_real_read_a_regression(self):
        """The finish path must hand read_a the mtd29 bytes, not the parts dict."""
        candidate = parts()
        volume = ubitrial.ubiprobe.fixed_volume(candidate[29])
        pair = {"seed": b"seed boot", "verify": b"verify boot"}
        saved = {40: "fallback boot", 41: "fallback signature"}
        raw = expanded_raw()
        digest = hashlib.sha256(raw).hexdigest()
        original = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                    for i, data in candidate.items()}
        want = dict(original)
        reboots = []
        snapshots = []

        def send(args, *, stdout=None, check=None, timeout=None):
            if args[1] == "reboot":
                reboots.append(args)
            else:
                self.assertEqual(args, [ubitrial.trial.DEV, "exec-out",
                                        "cat /dev/mtd29ro"])
                stdout.write(raw)

        def replace(start, ctrl, old, data):
            return ubitrial.install.padded_digest(data, backup.SIZES[27])

        def capture(folder, previous):
            folder.mkdir(exist_ok=True)
            (folder / "console.log").write_bytes(b"console")
            return []

        def inspect_state(state, neighbor):
            snapshots.append(dict(state))
            return [(AFTER1, CONFIRMED, NEIGHBOR),
                    (AFTER2, CONFIRMED, NEIGHBOR)][len(snapshots) - 1]

        def device(i):
            return {29: digest, 40: saved[40], 41: saved[41]}[i]

        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / "lab"
            directory.mkdir()
            with (patch.object(ubitrial.trial, "check_host"),
                  patch.object(ubitrial.bench, "pstore_record",
                               side_effect=[b"d0", b"c0", b"c1",
                                            b"d1", b"c2", b"c3"]),
                  patch.object(ubitrial.bench, "capture", side_effect=capture),
                  patch.object(ubitrial, "check_evidence"),
                  patch.object(ubitrial.nfitrial, "replace_boot",
                               side_effect=replace),
                  patch.object(ubitrial.install, "guard"),
                  patch.object(ubitrial.trial, "choose_a"),
                  patch.object(ubitrial.trial, "read",
                               side_effect=[START, AFTER1, AFTER1, AFTER2]),
                  patch.object(ubitrial.subprocess, "run", side_effect=send),
                  patch.object(ubitrial.nfitrial, "wait_b",
                               side_effect=[AFTER1, AFTER2]),
                  patch.object(ubitrial.install, "device_digest",
                               side_effect=device),
                  patch.object(ubitrial.backup, "SIZES", {27: backup.SIZES[27],
                                                         29: len(raw)}),
                  patch.object(ubitrial.persistcheck, "TOTAL_PEBS",
                               len(raw) // PEB),
                  patch.object(ubitrial.persistcheck, "SIZE", len(raw)),
                  patch.object(ubitrial.nfitrial, "inspect",
                               side_effect=inspect_state)):
                ubitrial.finish(directory, pair, candidate, volume, want, saved,
                                NEIGHBOR, START, CONFIRMED)
        self.assertEqual(len(reboots), 2)
        self.assertEqual(len(snapshots), 2)
        self.assertEqual(snapshots[0][29], digest)
        self.assertEqual(snapshots[1][29], digest)

    def _interrupted_directory(self, folder):
        work = Path(folder)
        directory = work / "log" / "lab"
        directory.mkdir(parents=True)
        (directory / "kernel.sha256").write_text(KEY + "\n")
        (directory / "neighbor.sha256").write_text(NEIGHBOR + "\n")
        (directory / "install").mkdir()
        return work, directory

    def _interrupted(self, work, boot, root_digest, restore, *, faults=(),
                     verified_seed=None, console=b""):
        directory = work / "log" / "lab"
        candidate = parts()
        volume = ubitrial.ubiprobe.fixed_volume(candidate[29])
        pair = {"seed": b"seed", "verify": b"verify"}
        saved = {40: "b40", 41: "b41"}
        want = {i: ubitrial.install.padded_digest(data, backup.SIZES[i])
                for i, data in candidate.items()}
        probes = {phase: ubitrial.install.padded_digest(data, backup.SIZES[27])
                  for phase, data in pair.items()}
        boot_digest = {"seed": probes["seed"], "verify": probes["verify"],
                       "original": want[27]}.get(boot, boot)
        def capture_log(folder, previous):
            (folder / "console.log").write_bytes(console)
            return list(faults)
        capture = Mock(side_effect=capture_log)
        with (patch.object(ubitrial, "WORK", work),
              patch.object(ubitrial.install, "candidate", return_value=candidate),
              patch.object(ubitrial.ubiprobe, "load_pair", return_value=pair),
              patch.object(ubitrial.install, "recovery_manifest", return_value=saved),
              patch.object(ubitrial.trial, "check_host"),
              patch.object(ubitrial.trial, "read", return_value=START),
              patch.object(ubitrial.trial, "control", return_value=CONFIRMED),
              patch.object(ubitrial.install, "guard"),
              patch.object(ubitrial.trial, "check_running"),
              patch.object(ubitrial.install, "device_digest",
                           side_effect=lambda i: {27: boot_digest, 28: want[28],
                                                  29: root_digest, 40: saved[40],
                                                  41: saved[41]}[i]),
              patch.object(ubitrial, "read_a",
                           return_value=(root_digest, report())),
              patch.object(ubitrial.bench, "capture", capture),
              patch.object(ubitrial.bench, "pstore_record", return_value=console),
              patch.object(ubitrial.nfitrial, "inspect") as check,
              patch.object(ubitrial.nfitrial, "replace_boot") as write):
            try:
                result = ubitrial.inspect_interrupted(KEY, "lab", restore=restore,
                                                     verified_seed=verified_seed)
            except ValueError:
                return None, check, write, capture
            return result, check, write, capture

    def test_continue_only_an_unconsumed_replayed_seed(self):
        good = (ubitrial.MARKER + b"\nRG-UBI seed PASS\n"
                b"Bad block table found at page 262080, version 0x01\n"
                b"Bad block table found at page 262016, version 0x01\n")
        digest = "d" * 64
        with tempfile.TemporaryDirectory() as folder, patch.object(ubitrial, "finish") as finish:
            work, directory = self._interrupted_directory(folder)
            seed = directory / "seed"
            seed.mkdir()
            (seed / "console.log").write_bytes(good)
            def attempt(boot="seed", current=digest, log=good, faults=()):
                return self._interrupted(work, boot, current, False, faults=faults,
                                         verified_seed=digest, console=log)[0]
            self.assertIsNone(attempt())
            baseline = seed / "previous.sha256"
            baseline.write_text(KEY + "\n" + hashlib.sha256(good).hexdigest() + "\n")
            self.assertIsNone(attempt())
            baseline.write_text(KEY + "\n" + "0" * 64 + "\n")
            self.assertIsNone(attempt("verify"))
            self.assertIsNone(attempt("original"))
            self.assertIsNone(attempt(current="f" * 64))
            self.assertIsNone(attempt(log=good + b"RG-UBI FAIL\n"))
            self.assertIsNone(attempt(log=good + b"other boot\n"))
            self.assertIsNone(attempt(faults=("dmesg",)))
            finish.assert_not_called()
            self.assertEqual(attempt(), ("original", "expanded"))
            finish.assert_called_once()
            self.assertTrue(finish.call_args.kwargs["verify_only"])
            self.assertEqual(finish.call_args.args[4][29], digest)
            (directory / "verify").mkdir()
            self.assertIsNone(attempt())
            self.assertEqual(finish.call_count, 1)

    def test_interrupted_inspection_is_read_only(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            result, check, write, capture = self._interrupted(
                work, "seed", "expanded-digest", False)
            self.assertEqual(result, ("seed", "expanded"))
            check.assert_called_once()
            write.assert_not_called()
            capture.assert_not_called()

    def test_interrupted_restore_only_matching_experiment_boot(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            result, check, write, capture = self._interrupted(
                work, "verify", "expanded-digest", True)
            self.assertEqual(result, ("verify", "expanded"))
            self.assertEqual(write.call_count, 1)
            self.assertEqual(write.call_args.args[3], parts()[27])
            check.assert_called_once()
            capture.assert_called_once()

    def test_interrupted_already_restored(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            result, _, write, capture = self._interrupted(
                work, "original", "expanded-digest", True)
            self.assertEqual(result, ("original", "expanded"))
            write.assert_not_called()
            capture.assert_not_called()

    def test_interrupted_restore_from_untouched_volume(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            candidate = parts()
            installed = ubitrial.install.padded_digest(candidate[29],
                                                       backup.SIZES[29])
            result, _, write, _ = self._interrupted(
                work, "seed", installed, True)
            self.assertEqual(result, ("seed", "installed"))
            self.assertEqual(write.call_count, 1)

    def test_interrupted_unknown_boot_refuses_write(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            result, check, write, _ = self._interrupted(
                work, "unknown", "expanded-digest", True)
            self.assertIsNone(result)
            write.assert_not_called()
            check.assert_not_called()

    def test_interrupted_restore_rejects_new_pstore_fault(self):
        with tempfile.TemporaryDirectory() as folder:
            work, _ = self._interrupted_directory(folder)
            result, _, write, capture = self._interrupted(
                work, "seed", "expanded-digest", True, faults=("console",))
            self.assertIsNone(result)
            capture.assert_called_once()
            write.assert_not_called()

    def test_interrupted_rejects_wrong_baseline_and_replacement(self):
        with tempfile.TemporaryDirectory() as folder:
            work, directory = self._interrupted_directory(folder)
            (directory / "kernel.sha256").write_text("c" * 64 + "\n")
            with patch.object(ubitrial, "WORK", work), \
                    self.assertRaisesRegex(ValueError, "wrong interrupted trial"):
                ubitrial.inspect_interrupted(KEY, "lab")
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            target = work / "target"
            target.mkdir()
            (work / "log").mkdir()
            (work / "log" / "lab").symlink_to(target)
            with patch.object(ubitrial, "WORK", work), \
                    self.assertRaisesRegex(ValueError, "unsafe interrupted"):
                ubitrial.inspect_interrupted(KEY, "lab")

    def test_interrupted_restore_uses_phase_baseline(self):
        with tempfile.TemporaryDirectory() as folder:
            work, directory = self._interrupted_directory(folder)
            (directory / "seed").mkdir()
            previous = hashlib.sha256(b"dmesg").hexdigest()
            console = hashlib.sha256(b"console").hexdigest()
            (directory / "seed" / "previous.sha256").write_text(
                previous + "\n" + console + "\n")
            _, _, _, capture = self._interrupted(
                work, "seed", "expanded-digest", True)
            self.assertEqual(capture.call_args.args[1], bytes.fromhex(previous))

    def test_cli_maps_modes(self):
        with patch.object(ubitrial, "run") as run:
            ubitrial.main([KEY, "lab"])
            run.assert_called_once_with(KEY, "lab", False,
                                        interrupted=False, restore=False)
            run.reset_mock()
            ubitrial.main([KEY, "lab", "--write-ubi-and-reboot-twice"])
            run.assert_called_once_with(KEY, "lab", True,
                                        interrupted=False, restore=False)
            run.reset_mock()
            ubitrial.main([KEY, "lab", "--inspect-interrupted"])
            run.assert_called_once_with(KEY, "lab", False,
                                        interrupted=True, restore=False)
            run.reset_mock()
            ubitrial.main([KEY, "lab", "--continue-verify", "d" * 64])
            run.assert_called_once_with(KEY, "lab", verified_seed="d" * 64)
            run.reset_mock()
            ubitrial.main([KEY, "lab", "--restore-boot-only"])
            run.assert_called_once_with(KEY, "lab", False,
                                        interrupted=True, restore=True)
        with patch.object(ubitrial, "run"), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            ubitrial.main([KEY, "lab", "--inspect-interrupted",
                           "--restore-boot-only"])

    def test_module_entry_point(self):
        help_run = subprocess.run([sys.executable, "-B", "-m", "firmware.ubitrial",
                                   "--help"], cwd=TOP, capture_output=True, text=True)
        self.assertEqual(help_run.returncode, 0)
        self.assertIn("--write-ubi-and-reboot-twice", help_run.stdout)
        empty = subprocess.run([sys.executable, "-B", "-m", "firmware.ubitrial"],
                               cwd=TOP, capture_output=True, text=True)
        self.assertEqual(empty.returncode, 2)
        self.assertIn("usage", empty.stderr.lower())


if __name__ == "__main__":
    unittest.main()
