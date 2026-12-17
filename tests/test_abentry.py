"""Offline checks only. No transport or firmware operations."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from firmware import WORK, abentry as entry


def misc():
    raw = bytearray(1 << 20)
    for p in range(2048, len(raw), entry.ubi.PEB):
        raw[p:p+16] = bytes.fromhex("00414230ffffffff" + entry.abvisit.B[1])
        raw[p+16:p+32] = bytes(range(16))
    return bytes(raw)


class Entry(unittest.TestCase):
    def test_public_entries_reject_wrong_binding_before_transport(self):
        for ctx in (SimpleNamespace(port="1-1.5", pin="a"*64),
                    SimpleNamespace(port="1-1.4", pin="")):
            with self.assertRaisesRegex(ValueError, "field binding"):
                entry.authorized_a(ctx, "usb0", exchange=True)
            with self.assertRaisesRegex(ValueError, "field binding"):
                entry.inspect_b(ctx)
            for evidence in (None, {}):
                with self.assertRaisesRegex(ValueError, "field binding"):
                    entry.stage_a(ctx, returned=evidence)

    def test_health_observation(self):
        boot = "12345678-1234-1234-1234-123456789abc"
        raw = entry._changed(misc(), "0f0401000e000100")
        zero = entry._changed(raw, entry.abvisit.A)
        with patch.object(entry.time, "sleep") as sleep:
            for sample, identity in ((zero, boot), (zero, "0"+boot[1:]),
                                     (zero[:-1]+b"x", boot), (raw, boot)):
                replies = iter([b"290\n", sample, (identity+"\n").encode()])
                def read(command):
                    return next(replies)
                if sample == zero and identity == boot:
                    self.assertEqual(entry._wait_health(read, boot, raw), zero)
                    sleep.assert_called_once_with(20)
                else:
                    with self.assertRaises(ValueError):
                        entry._wait_health(read, boot, raw)
            replies = iter([b"310\n", b"", (boot+"\n").encode()])
            with patch.object(entry.time, "monotonic", side_effect=[0, 1, 91]):
                with self.assertRaisesRegex(ValueError, "timed out"):
                    entry._wait_health(read, boot, raw)

    def test_exchange_veto_before_upload(self):
        boot = "12345678-1234-1234-1234-123456789abc"
        raw = entry._changed(misc(), "0f0101000e000100")
        ctx = SimpleNamespace(port="1-1.4", old_hosts=None, backup=None, refs=None)
        seen = []
        def veto(result, data):
            seen.append((result, data))
            return False

        with tempfile.TemporaryDirectory(dir=".") as tmp, \
                patch.object(entry, "_inputs"), patch.object(entry, "_directory") as folder, \
                patch.object(entry, "_ssh_a", return_value=("pin", ["ssh", "-nT", "host"], {})), \
                patch.object(entry.downloadreturn, "usb_port", return_value=ctx.port), \
                patch.object(entry.downloadreturn, "trust", return_value="pin"), \
                patch.object(entry.abvisit, "inspect_a"), patch.object(entry.abvisit, "check_chain"), \
                patch.object(entry, "_pins"), patch.object(entry.abbuild, "_unit",
                    return_value=entry.sha(b"0"*32)), patch.object(entry.subprocess, "run") as run:
            ctx.run = Path(tmp)
            with self.assertRaisesRegex(ValueError, "before_exchange"):
                entry.authorized_a(ctx, "usb0", exchange=True)
            run.assert_not_called()
            identity = (boot+"\n").encode()
            run.side_effect = [SimpleNamespace(returncode=0, stdout=value) for value in
                               (b"", identity, raw, b"N"+bytes(800), b"", identity, raw, b"")]
            with self.assertRaisesRegex(ValueError, "exchange rejected"):
                entry.authorized_a(ctx, "usb0", exchange=True, before_exchange=veto)
            folder.assert_not_called()
            self.assertEqual(seen, [(dict(active="a", boot_id=boot, control=entry._control(raw),
                                          writes=[], misc_sha256=entry.sha(raw)), raw)])

    def test_legacy_reboot_is_bound_and_not_retried(self):
        from firmware.abfield import Context
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            ctx = SimpleNamespace(run=Path(tmp), journal=Path(tmp)/"field", pin="a"*64)
            ctx.journal.mkdir(mode=0o700)
            ctx.event = lambda *a, **kw: Context.event(ctx, *a, **kw)
            initial = dict(boot_id="12345678-1234-1234-1234-123456789abc", active="a",
                           control="0f0101000e000100", misc_sha256="5"*64, writes=[])
            with patch.object(entry, "_ssh_a", return_value=("pin", ["ssh"], {})), \
                    patch.object(entry.subprocess, "run") as send:
                send.return_value.returncode = 255
                with self.assertRaisesRegex(ValueError, "do not resend"):
                    entry.reboot_a(ctx, "usb0", initial)
                with self.assertRaises(FileExistsError):
                    entry.reboot_a(ctx, "usb0", initial)
                send.assert_called_once()
                script = send.call_args.args[0][-1]
                self.assertIn(initial["boot_id"], script)
                self.assertIn(initial["misc_sha256"], script)
                self.assertEqual(script.splitlines()[-1], "exec ubus call system reboot")

    def test_copies_and_preservation(self):
        raw = misc()
        isolated = entry._changed(raw, entry.FAILED)
        self.assertEqual(entry._control(isolated), entry.FAILED)
        self.assertEqual(entry._changed(isolated, entry.abvisit.B[1]), raw)
        for off in (2048, 2056, 2079):
            damaged = bytearray(raw)
            damaged[3*entry.ubi.PEB+off] ^= 1
            with self.assertRaises(ValueError):
                entry._control(bytes(damaged))

    def test_rollback_binding(self):
        with tempfile.TemporaryDirectory(dir=WORK) as tmp:
            ctx = SimpleNamespace(run=Path(tmp), pin="a"*64, extras={"rollback.img": b"test"})
            folder = entry._directory(ctx, "entry-rollback")
            old, trial, new = (f"{i:08x}-0000-0000-0000-000000000000" for i in range(3))
            result = dict(active="b", phase="rollback", control=entry.trial.TRY_A, boot_id=old,
                          writes=[29, 28, 27], pin=ctx.pin, started=10,
                          boot_sha256=entry.install.padded_digest(b"test", 32 << 20))
            entry._save(folder, "receipt.json", entry.abseed._json(result))
            passed = dict(result, trial_boot_id=trial)
            self.assertEqual(entry._returned(ctx, passed, new, 310), trial)
            for item, boot, now in ((result, new, 310), (passed, old, 310), (passed, trial, 310),
                                    (passed, new, 309), (dict(passed, pin="b"*64), new, 310),
                                    (dict(passed, writes=[29, 27]), new, 310)):
                with self.assertRaises(ValueError):
                    entry._returned(ctx, item, boot, now)
            with self.assertRaises(ValueError):
                entry._directory(ctx, "entry-rollback")

    def test_unsafe_order_stops_before_transport(self):
        for order in ((27, 28, 29), (29, 28), (42, 41, 40), (29, 29, 27)):
            with self.assertRaises(ValueError):
                entry._program(self.fail, "", b"", b"", {}, dict.fromkeys(order), order)

    def test_old_adb_payload(self):
        ctx = SimpleNamespace(port="1-1.4")
        with patch.object(entry, "_transport", return_value="1"), patch.object(entry.trial, "check_host"), \
                patch.object(entry.subprocess, "check_output", return_value=b"RG_DONE") as send:
            read = entry._reader(ctx)
            with self.assertRaisesRegex(ValueError, "too long"):
                read("x" * 4096)
            send.assert_not_called()
            order = (29, 28, 27)
            send.return_value = b"synced-29\nsynced-28\nsynced-27\nRG_DONE"
            entry._program(read, "0"*36, misc(), b"line", {str(i): "a"*64 for i in order},
                           dict.fromkeys(order, "b"*64), order)
            send.assert_called_once()

    def test_missing_sync_rejects_without_retry(self):
        for order in ((29, 28, 27), (29, 27)):
            commands = []
            def incomplete(command):
                commands.append(command)
                return b"synced-29\n"
            with self.assertRaises(ValueError):
                entry._program(incomplete, "0"*36, misc(), b"line", {str(i): "a"*64 for i in order},
                               dict.fromkeys(order, "b"*64), order)
            command, = commands
            self.assertLess(command.index("flock -n"), command.index("flash_erase"))
            for i in order:
                tail = command.split(f"flash_erase -q /dev/mtd{i} ", 1)[1]
                self.assertNotIn(f"/dev/mtd{i}ro", tail)
            self.assertNotIn("reboot", command)
