"""Offline host checks for the persistent AB256 lab."""
import os
from pathlib import Path
import struct
import tempfile
import unittest

from firmware import WORK, mtdpolicy, ubi
from firmware.sim import ab, abcycle as lab, cycle


class CycleHost(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_loader(self):
        program = Path(os.environ.get("RG_PRELOADER", WORK / "log/ab-plan-k6z2Vks8/gfh"))
        if not program.is_file():
            self.skipTest("authenticated preloader unavailable")
        records = ab.preloader(self.folder, program)
        proof = lab.bridge_policy(self.folder)
        self.assertEqual(proof["from_a"]["0f0301000e000100"], "reject")
        self.assertEqual(proof["conflict"], "reject")
        self.assertEqual(proof["trial"], lab.PENDING.hex())
        for slot, (_, pending, attempt, rollback, confirmed) in zip("ab", records, strict=True):
            peer = "b" if slot == "a" else "a"
            self.assertEqual(lab.decide(self.folder, pending), (slot, attempt))
            self.assertEqual(lab.decide(self.folder, attempt), (peer, rollback))
            selected, value = lab.decide(self.folder, confirmed)
            self.assertEqual(selected, slot)
            self.assertEqual(value[4*"ab".index(slot)+1], 1)

    def test_snapshot_order(self):
        seen = set()
        for group in lab.case_groups():
            self.assertFalse(seen.intersection(group))
            self.assertEqual(len(group), len(set(group)))
            for case in group:
                parent = lab.dependency(case)
                if parent:
                    self.assertIn(parent, seen)
            seen.update(group)
        self.assertEqual(seen, set(lab.CASES))

    def test_reset_proof(self):
        lab.check_reset(b"ABCYCLE RESET\nABCYCLE CLEAN\n")
        for trace in (b"ABCYCLE RESET\n", b"ABCYCLE CLEAN\nABCYCLE RESET\n",
                      b"ABCYCLE RESET\nABCYCLE RESET\nABCYCLE CLEAN\n"):
            with self.assertRaises(ValueError):
                lab.check_reset(trace)

    def test_invalid_control(self):
        for raw in ("0f0701000e000100", "0f0001000f000100", "0f0001000e000101",
                    "0f0001000e000200", "0f000100"):
            with self.assertRaises(ValueError):
                lab.decide(self.folder, bytes.fromhex(raw))

    def test_control_interruption(self):
        path = self.folder / "flash"
        start = mtdpolicy.geometry()[3][1] // cycle.PAGE
        token = "ab-offline"
        stride = 4352
        bitmap = bytearray(cycle.PAGES // 8)
        with path.open("xb") as f:
            f.truncate(cycle.SIZE)
            for i in range(4):
                page = start + i*64
                bitmap[page//8] |= 1 << (page % 8)
                f.seek(page*stride + 2048)
                f.write(b"\0AB0" + b"\xff"*4 + (lab.PENDING if i < 2 else lab.PENDING[::-1])
                        + b"\xff"*16)
            f.seek(cycle.META)
            f.write(token.encode() + b"\0")
            f.seek(cycle.META+64)
            f.write(struct.pack("<4I", cycle.PAGE, 64, cycle.PAGES, stride))
            f.seek(cycle.META+4096)
            f.write(bitmap)
        medium = cycle.Medium(path, token)
        self.assertEqual(lab.records(medium), [lab.PENDING]*2 + [lab.PENDING[::-1]]*2)
        with self.assertRaises(ValueError):
            medium.control()
        part = lab.Partition(medium, "b")
        self.assertEqual(part.read(ubi.PEB), b"\xff"*ubi.PEB)
        with self.assertRaises(ValueError):
            part.read(ubi.ROOT_LIMIT)

    def test_cut_page_is_persistent(self):
        path = self.folder / "flash"
        token = "ab-page"
        stride = 4352
        start = mtdpolicy.geometry()[29][1] // cycle.PAGE
        page = b"N" * cycle.PAGE
        log = b"ABCYCLE PAGE " + lab.fullimage.sha(page).encode() + b"\n"
        with path.open("xb") as f:
            f.truncate(cycle.SIZE)
            f.seek(start * stride)
            f.write(page)
            f.seek(cycle.META)
            f.write(token.encode() + b"\0")
            f.seek(cycle.META + 64)
            f.write(struct.pack("<4I", cycle.PAGE, 64, cycle.PAGES, stride))
        for mask in (0, 3, 255, 1 << 63 | 1, 1):
            with path.open("r+b") as f:
                f.seek(cycle.META + 4096 + start // 8)
                f.write(mask.to_bytes(8, "little"))
            medium = cycle.Medium(path, token)
            if mask != 1:
                with self.assertRaises(ValueError):
                    lab.check_cut_page(medium, "a", "cut-root", log)
                continue
            lab.check_cut_page(medium, "a", "cut-root", log)
            for bad in (b"", log + log, log.replace(log[13:77], b"0" * 64)):
                with self.assertRaises(ValueError):
                    lab.check_cut_page(medium, "a", "cut-root", bad)

    def test_changed_login_requires_export(self):
        done = b"ABCYCLE DONE change 0\n"
        exported = b"ABCYCLE CREDENTIAL-EXPORT\n"
        lab.evidence(exported + done, "change", "", 10)
        for trace in (done, exported * 2 + done):
            with self.assertRaises(ValueError):
                lab.evidence(trace, "change", "", 10)
        with self.assertRaises(ValueError):
            lab.evidence(exported + b"ABCYCLE DONE status 0\n", "status", "", 10)

    def test_fault_evidence(self):
        reboot = b"Restarting system\n"
        for trace, fault in ((reboot, "timeout"), (reboot, "config"), (reboot, "table"),
                             (b"ABCYCLE DONE apply 0\n", "sync"),
                             (b"ABCYCLE CUT copy0\n", "copy1"),
                             (b"ABCYCLE WRITE boot\nABCYCLE WRITE root\n" + reboot, ""),
                             (b"ABCYCLE WRITE sig\nABCYCLE WRITE sig\n" + reboot, "")):
            with self.assertRaises(ValueError):
                lab.evidence(trace, "apply", fault, 299.9)
        failure = b"ABCYCLE CUT sync\nABCYCLE DONE apply 1\n"
        lab.evidence(failure, "apply", "sync", 10)
        with self.assertRaises(ValueError):
            lab.evidence(failure, "apply", "io", 10)
        with self.assertRaises(ValueError):
            lab.evidence(b"ABCYCLE DONE resume 0\n", "resume", "", 1, refuse=True)
        with self.assertRaises(ValueError):
            lab.evidence(b"ABCYCLE DONE resume 1\n", "resume", "", 1, conflict=True)

    def test_direction_and_control_evidence(self):
        for source in "ab":
            steps = lab.steps("upgrade-" + source)
            peer = "ab"[source == "a"]
            self.assertEqual([(s[0], s[1]) for s in steps], [
                (source, "apply"), (peer, "reconcile"), (source, "reconcile"), (source, "status")])
            selected = bytes.fromhex("0f0101000e000100" if source == "a" else "0e0001000f010100")
            trial = "0e0001000f050000" if source == "a" else "0f0500000e000100"
            event = dict(after=trial, copies=[trial]*4, restart=True, writes=["root", "sig", "boot"])
            lab.verify_transition(event, steps[0], selected, False, "a"*32)
            event["copies"][2] = selected.hex()
            with self.assertRaises(ValueError):
                lab.verify_transition(event, steps[0], selected, False, "a"*32)

    def test_real_timeout_requires_both_clocks(self):
        log = b"ABCYCLE CUT timeout\n[  300.001] reboot: Restarting system\n"
        self.assertTrue(lab.evidence(log, "reconcile", "timeout", 301)["restart"])
        for data, elapsed in ((log, 299), (log.replace(b"300.", b"299."), 310)):
            with self.assertRaises(ValueError):
                lab.evidence(data, "reconcile", "timeout", elapsed)

    def test_receipt_binding(self):
        folder = self.folder / "baseline"
        trace = folder / "000/serial"
        trace.parent.mkdir(parents=True)
        trace.write_bytes(b"boot evidence")
        path = folder / "result.json"
        lab.publish(path, dict(case="baseline", release="a"*64, tests={},
                              boots=[dict(serial_sha256=lab.digest(trace))]))
        args = (self.folder, "baseline", "a"*64, {}, lab.digest(path), self.folder, {})
        with self.assertRaises((ValueError, KeyError)):
            lab.verify_case(*args)
        with self.assertRaises(ValueError):
            lab.verify_case(self.folder, "baseline", "b"*64, {}, lab.digest(path), self.folder, {})
        trace.write_bytes(b"changed")
        with self.assertRaises((ValueError, KeyError)):
            lab.verify_case(*args)
        lab.publish(self.folder / "acceptance.json",
                    dict(format=lab.FORMAT, release="a"*64, serial=8, cases={}))
        with self.assertRaises(ValueError):
            lab.verify_receipt(self.folder, "a"*64)
