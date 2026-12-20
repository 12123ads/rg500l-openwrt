"""No real USB, reboot, device logins or NAND access."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

from firmware import WORK, abfield as field


class Field(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=WORK)
        self.addCleanup(temp.cleanup)
        self.run_dir = Path(temp.name)
        self.ctx = field.Context(self.run_dir, "1"*64, *([None]*8),
                                 (dict(batch="a"*32, serial=8), ()), {})
        self.first = dict(active="a", batch="a"*32, serial=8, phase="await-return",
                          boot_id="11111111-1111-1111-1111-111111111111",
                          control="0f0101000e000100", config_sha256="2"*64,
                          public_https=True, identity_sha256="d"*64, key="e"*64,
                          matched_pairs=13, uptime=301)
        self.last = dict(self.first, boot_id="22222222-2222-2222-2222-222222222222",
                         control="0f0201000e000100")

    def test_no_replay(self):
        self.assertEqual(field._status(self.ctx)["state"], "no-field-operation")
        self.ctx.journal.mkdir(mode=0o700)
        self.ctx.event("request", boot_id=self.first["boot_id"])
        with self.assertRaises(FileExistsError):
            self.ctx.event("request")
        self.assertEqual(field._status(self.ctx)["state"], "incomplete-do-not-replay")
        link = self.ctx.journal / "accepted.json"
        link.symlink_to("request.json")
        with self.assertRaises(ValueError):
            field._status(self.ctx)
        link.unlink()
        os.link(self.ctx.journal / "request.json", link)
        with self.assertRaises(ValueError):
            field._status(self.ctx)

    def test_disconnected_request_cannot_replay(self):
        from firmware import abaccept
        self.ctx.journal.mkdir(mode=0o700)
        with patch.object(abaccept, "request", side_effect=RuntimeError("disconnected")) as request, \
                patch.object(field, "_preflight") as preflight:
            with self.assertRaises(RuntimeError):
                field._reboot(self.ctx, self.first)
            self.assertEqual(field._status(self.ctx)["state"], "incomplete-do-not-replay")
            with self.assertRaises(ValueError):
                field._migrate(self.ctx)
            request.assert_called_once()
            preflight.assert_not_called()

    def test_counted_legacy_read(self):
        from firmware import abentry, abtransport
        from tests.test_abentry import misc
        ctx = self.ctx
        before = abentry._changed(misc(), "0f0201000e000100")
        observed = abentry._changed(before, "0f0301000e000100")
        initial = dict(active="a", boot_id=self.first["boot_id"], control=abentry._control(before),
                       writes=[], misc_sha256=abentry.sha(before))
        receipt = dict(port=ctx.port, handshake="preloader-v3", operation="read-pmt-misc",
                       da_reboot_ack=True, control=abentry._control(observed),
                       misc_sha256=abentry.sha(observed))
        folder = ctx.run / "independent"
        folder.mkdir()
        (folder / "misc.bin").write_bytes(observed)
        records = dict(start=dict(port=ctx.port), preflight=initial, independent=receipt)
        records["legacy-reboot"] = dict(boot_id=initial["boot_id"], control=initial["control"])
        with patch.object(abtransport, "_receipt", return_value=receipt):
            raw = field._entry_read(ctx, records)
            with self.assertRaises(ValueError):
                field._entry_read(ctx, dict(records, preflight=dict(initial, misc_sha256="0"*64)))
        reset = abentry._changed(before, "0f0001000e000100")
        field._legacy_return(initial, raw, self.last, reset)
        for current, data in ((initial, reset), (self.last, observed), (self.last, reset[:-1]+b"x")):
            with self.assertRaises(ValueError):
                field._legacy_return(initial, raw, current, data)

    def test_boot_changed_after_ready(self):
        from firmware import abaccept
        with patch.object(abaccept, "wait_ready", return_value=self.first), \
                patch.object(abaccept, "accept", return_value=self.last), self.assertRaises(ValueError):
            field._ready(self.ctx, "a", "await-return", 2, self.first)

    def test_trial_deadline(self):
        from firmware import abaccept
        dispatched = dict(started=100, boot_id=self.first["boot_id"])
        with patch.object(abaccept, "_connect", return_value=("usb", ["adb"])), \
                patch.object(abaccept, "_run", return_value="39\n") as read, \
                patch.object(field.time, "monotonic", side_effect=[338, 339, 340, 341]), \
                self.assertRaisesRegex(ValueError, "too late"):
            field._observe_trial(self.ctx, dispatched)
        self.assertEqual(read.call_args.kwargs["timeout"], 1)
        self.assertFalse(self.ctx.journal.exists())

    def test_mirror(self):
        after = dict(self.last, active="b", phase="complete", matched_pairs=16,
                     control="0e0001000f000100")
        verify = lambda row: field._new(self.ctx, row, "b", "complete", 0, self.first)
        self.assertEqual(verify(after), after)
        receipt = dict(after, matched_pairs=None, evidence="receipt")
        self.assertEqual(verify(receipt), receipt)
        with self.assertRaises(ValueError):
            verify(dict(after, matched_pairs=None))
        for change in (dict(active="a"), dict(serial=7), dict(batch="b"*32),
                       dict(matched_pairs=15), dict(phase="pending"), dict(public_https=False),
                       dict(boot_id=self.first["boot_id"]), dict(config_sha256="a"*64),
                       dict(identity_sha256="0"*64), dict(control="0e0001000f060000")):
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                verify(dict(after, **change))

    def test_download(self):
        report = dict(port=self.ctx.port, active="a", serial=8, phase="await-return",
                      batch="a"*32, before_boot_id=self.first["boot_id"],
                      boot_id=self.last["boot_id"], intervention=False, registered_5g=True,
                      before_control=self.first["control"], control=self.last["control"],
                      handshake="preloader-v3", da_reboot_ack=True, usb_events=[{}, {}, {}])
        verify = lambda row: field._return(self.ctx, self.first, self.last, row)
        self.assertEqual(verify(report)["handshake"], "preloader-v3")
        for change in (dict(port="1-1"), dict(serial=7), dict(phase="complete"),
                       dict(handshake="unknown"), dict(intervention=True), dict(usb_events=[]),
                       dict(registered_5g=False), dict(da_reboot_ack=False),
                       dict(before_boot_id=self.last["boot_id"])):
            with self.subTest(keys=list(change)), self.assertRaises(ValueError):
                verify(dict(report, **change))

    def test_strict_trial(self):
        self.ctx.release[0]["slots"] = {"a": {"root_sha256": "5"*64}}
        boot = self.last["boot_id"]
        raw = ["8", "a"*32, "a", boot, "b"*64, "5"*64]
        raw += ["00414230ffffffff0f0600000e000100" + "f"*32]*4 + ["39"]
        descriptor = dict(rollback_kernel="b"*64, release=self.ctx.pin)
        with patch.object(field, "_read", return_value=descriptor):
            def read(data):
                return field._trial_evidence(self.ctx, "\n".join(data) + "\n", self.first["boot_id"])
            self.assertEqual(read(raw), boot)
            for i, other in ((2, "b"), (3, self.first["boot_id"]), (4, "c"*64),
                             (5, "8"*64), (8, raw[8][:-1]+"0"), (10, "300")):
                with self.subTest(i=i), self.assertRaises(ValueError):
                    read(raw[:i] + [other] + raw[i+1:])

    def test_private_boot_diagnostics(self):
        boot = self.first["boot_id"]
        script = 'dmesg() { echo "$CURRENT"; }\nlogread() { echo private-radio-data; }\n'
        script += field._LOGS.replace("/sys/fs/pstore/", "./").replace(
            "cat /proc/sys/kernel/random/boot_id", "echo " + boot)

        def sample(current="healthy"):
            return subprocess.check_output(["sh", "-c", script], env={"CURRENT": current},
                                           cwd=self.run_dir, text=True).splitlines()

        stored = self.run_dir / "dmesg-ramoops-0"
        stored.write_text("Kernel panic old\n")
        prior = sample("ramoops: registered")
        self.assertNotIn("private-radio-data", str(prior))
        field._check_logs(prior, boot, prior)
        stored.write_text("Kernel panic new\n")
        with self.assertRaises(ValueError):
            field._check_logs(sample(), boot, prior)
        stored.unlink()
        field._check_logs(sample(), boot, prior)
        for bad in (sample("UBIFS error"), sample("Oops:"), prior[:-1], ["other", *prior[1:]]):
            with self.assertRaises(ValueError):
                field._check_logs(bad, boot, prior)

    def test_status_from_observations(self):
        from firmware import abtransport, downloadreturn
        ctx = self.ctx
        ctx.journal.mkdir(mode=0o700)
        ctx.release[0]["slots"] = {"a": dict(kernel="c"*64, root_sha256="5"*64)}
        (ctx.run / "bootstrap").mkdir()
        field._save(ctx.run / "bootstrap/manifest.json", dict(release=ctx.pin, rollback_kernel="b"*64))

        def boot(n):
            return str(n)*8 + ("-" + str(n)*4)*3 + "-" + str(n)*12

        trace = dict(port=ctx.port, handshake="brom", operation="read-pmt-misc", da_reboot_ack=True)
        source = dict(active="b", boot_id=boot(3), control="0e0001000f000100",
                      previous={"27": "7"*64}, misc_sha256="8"*64)
        old = dict(source, boot_id=boot(5), control="0e0600000f010100", previous={"27": "9"*64})
        independent = dict(trace, control=source["control"], misc_sha256=source["misc_sha256"])
        ctx.event("start", port=ctx.port)
        for n in range(1, 9):
            logs = [boot(n), "a"*64+" 0", "b"*64+" 0", "absent", "absent"]
            ctx.event("logs-" + boot(n), sample=logs)
        ctx.event("preflight", **source)
        ctx.event("independent", **independent)
        ctx.event("recovery", blocked=[], service=[], boot_a_restore=True)
        ctx.event("rollback-start", **source)
        raw = ["8", "a"*32, "a", boot(4), "b"*64, "5"*64]
        raw += ["00414230ffffffff0f0600000e000100" + "f"*32]*4 + ["39"]
        ctx.event("trial-observed", boot_id=boot(4), sample="\n".join(raw), elapsed=41)
        ctx.event("rollback-verified", **old)
        ctx.event("bootstrap-start", boot_id=boot(5))
        for phase, row, targets in (("rollback", source, [29, 28, 27]), ("bootstrap", old, [29, 27])):
            entry = "entry-" + phase
            result = dict(row, control=field.trial.TRY_A, phase=phase, started=100,
                          writes=targets, pin=ctx.pin, boot_sha256="9"*64)
            (ctx.run / entry).mkdir()
            field._save(ctx.run / entry / "receipt.json", result)
            ctx.event(entry + "-writing", phase=phase, boot_id=row["boot_id"], targets=targets)
            ctx.event(entry + "-complete", **result)
            ctx.event(phase + "-dispatched", **result)
            with patch.object(field, "bind", return_value=ctx), patch.dict(os.environ), \
                    patch.object(abtransport, "_receipt", return_value=independent):
                status = field.execute("status", ctx.run)
                self.assertEqual(status["state"], "incomplete-do-not-replay")
                self.assertEqual(status["rollback"]["returned_boot_id"], boot(5))
                if phase == "rollback":
                    self.assertNotIn("bootstrap", status)
                else:
                    self.assertEqual(status["bootstrap"], dict(state="dispatched-unverified", writes=[29, 27]))
                    log = ctx.journal / ("logs-" + boot(4) + ".json")
                    saved = log.rename(ctx.run / log.name)
                    with self.assertRaises(KeyError):
                        field.execute("status", ctx.run)
                    saved.rename(log)
        a = dict(self.first, boot_id=boot(6), control="0f0001000e000100")
        b = dict(a, active="b", boot_id=boot(7), control="0e0001000f000100",
                 phase="complete", matched_pairs=16)
        final = dict(b, boot_id=boot(8))
        for row in (a, b):
            slot = row["active"]
            ctx.event(slot + "-confirmed", **row)
            ctx.event("adbd-restart-" + slot, active=slot, boot_id=row["boot_id"])
            ctx.event(slot + "-reboot", boot_id=row["boot_id"])
            ctx.event("request-reboot-" + slot, action="reboot", boot_id=row["boot_id"])
        ctx.event("a-restarted", **self.first)
        ctx.event("b-restarted", **final)
        for stage in ("download-armed", "download-request"):
            ctx.event(stage, boot_id=boot(1))
        ctx.event("request-download-a", action="download", boot_id=boot(1))
        ctx.event("download-returned", **self.last)
        ctx.event("mirror-request", boot_id=boot(2), batch=a["batch"])
        ctx.event("request-finish-bootstrap-a", action="finish-bootstrap", boot_id=boot(2))
        ctx.event("accepted", **final)

        for name, row, stamp in (("before", self.first, 100), ("after", self.last, 500)):
            status = dict(row, model=8, result="ok", state="confirmed", trust="verified",
                          online_upgrade=False, pair=None, reason="")
            header = "00414230ffffffff" + row["control"] + "f"*32
            line = f"{row['boot_id']} 301.00 {'c'*64} {'2'*64} ccmni0 11\n"
            sample = json.dumps(status) + "\n" + (header + "\n")*4 + line
            field._save(ctx.run / (name + ".json"), dict(start=stamp, end=stamp+1,
                        port=ctx.port, key=row["key"], sample=sample))
        session = ctx.run / "download"
        session.mkdir()
        pmt = bytes(524288)
        (session / "pmt.bin").write_bytes(pmt)
        misc = bytearray(1048576)
        for offset in range(2048, len(misc), 262144):
            misc[offset:offset+32] = bytes.fromhex("00414230ffffffff" + self.first["control"] + "f"*32)
        (session / "misc.bin").write_bytes(misc)
        events = [dict(time=t, port=ctx.port, action=action, usb=usb) for t, action, usb in
                  ((120, "remove", "1d6b:0104"), (130, "add", "0e8d:0003"), (190, "add", "1d6b:0104"))]
        field._save(session / "usb-events.json", dict(intervention=False, events=events))
        with patch.object(field, "bind", return_value=ctx), patch.dict(os.environ), \
                patch.object(abtransport, "_receipt", return_value=independent), \
                patch.object(downloadreturn, "_session", return_value=(trace, 110)), \
                patch.object(field.trial, "PMT", hashlib.sha256(pmt).hexdigest()):
            report = downloadreturn.verify_ab(session, ctx.run / "before.json", ctx.run / "after.json")
            ctx.event("download-verified", **field._return(ctx, self.first, self.last, report))
            self.assertEqual(field.execute("status", ctx.run)["state"], "complete")
            for stage, change in (("trial-observed", dict(boot_id=boot(5))),
                                  ("trial-observed", dict(elapsed=38)),
                                  ("logs-" + boot(8), dict(sample=logs[:3] + ["0"*64+" 1", "absent"])),
                                  ("bootstrap-dispatched", dict(writes=[29])),
                                  ("download-request", dict(boot_id=boot(2))),
                                  ("download-returned", dict(key="0"*64)),
                                  ("download-verified", dict(handshake="preloader-v3")),
                                  ("mirror-request", dict(batch="0"*32)),
                                  ("b-confirmed", dict(matched_pairs=15))):
                path = ctx.journal / (stage + ".json")
                original = field._read(path)
                path.unlink()
                ctx.event(stage, **dict(original["evidence"], **change))
                with self.subTest(stage=stage), self.assertRaises(ValueError):
                    field.execute("status", ctx.run)
                path.unlink()
                field._save(path, original)
            (ctx.run / "after.json").unlink()
            with self.assertRaises((OSError, ValueError)):
                field.execute("status", ctx.run)
    def test_status_needs_all_stages(self):
        self.ctx.journal.mkdir(mode=0o700)
        self.ctx.event("accepted", **self.last)
        with self.assertRaises(ValueError):
            field._status(self.ctx)

    def test_desktop_prompt_is_not_authorization(self):
        helper = self.run_dir / "helper"
        with patch.dict(os.environ, {"SSH_ASKPASS": str(helper)}):
            self.assertFalse(field._authorized_helper())
            helper.write_text("#!/bin/sh\nexit 1\n")
            helper.chmod(0o700)
            self.assertTrue(field._authorized_helper())
            helper.chmod(0o777)
            self.assertFalse(field._authorized_helper())

    def test_replacement_requires_failed_a_and_new_release(self):
        from types import SimpleNamespace
        from firmware import abentry, install

        boot = self.first["boot_id"]
        old = SimpleNamespace(pin="2"*64, release=(dict(batch="b"*32), [SimpleNamespace(boot=b"old")]))
        source = dict(active="b", control=abentry.FAILED, misc_sha256="3"*64,
                      boot_id=boot, writes=[])
        records = {"bootstrap-dispatched": dict(boot_sha256=install.padded_digest(b"old", 32 << 20)),
                   "rollback-verified": dict(misc_sha256=source["misc_sha256"], boot_id=self.last["boot_id"])}
        report = dict(state="incomplete-do-not-replay", bootstrap=dict(state="dispatched-unverified"))
        with patch.object(field, "_status", return_value=report), patch.object(field, "_records", return_value=records):
            self.assertEqual(field._replacement_origin(self.ctx, old, source)["boot_id"], boot)
            for change in (dict(boot_id=self.last["boot_id"]), dict(control="0e0001000f010100"),
                           dict(active="a"), dict(misc_sha256="4"*64)):
                with self.assertRaises(ValueError):
                    field._replacement_origin(self.ctx, old, dict(source, **change))
            records["a-confirmed"] = {}
            with self.assertRaises(ValueError):
                field._replacement_origin(self.ctx, old, source)

    def test_a_only_stops_before_mirror(self):
        from firmware import abaccept
        self.ctx.journal.mkdir(mode=0o700)
        returned = dict(self.last, matched_pairs=None, evidence="receipt")
        with patch.object(field, "_ready", return_value=self.first), \
                patch.object(field, "_reboot", return_value=self.first), \
                patch.object(field, "_download", return_value=returned), \
                patch.object(field, "_status", return_value={"state": "a-accepted"}), \
                patch.object(abaccept, "request") as request:
            field._accept(self.ctx, dict(boot_id="prior"), a_only=True)
            request.assert_not_called()
            self.assertEqual(field._records(self.ctx)["a-accepted"], returned)

    def test_missing_lab(self):
        with patch.object(field, "_usb") as usb, self.assertRaises((OSError, ValueError)):
            field.bind(self.run_dir)
        usb.assert_not_called()
