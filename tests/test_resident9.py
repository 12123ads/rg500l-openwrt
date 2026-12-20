"""Protected serial-nine field entry. All transports and MTDs are simulated."""
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from firmware import WORK, abbuild, abhealth, abrelease, resident9 as r

B = "11111111-1111-4111-8111-111111111111"
A = "22222222-2222-4222-8222-222222222222"
PIN = "b" * 64
MEDIA = "c" * 64
TAIL = "ff" * 16


class Media(unittest.TestCase):
    def test_real_writer_and_power_cuts(self):
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            folder = Path(name)
            pins = {s: "a"*64 for s in abrelease.ORDER if s not in abrelease.SYSTEM}
            header = abrelease.header(pins)
            # Preserve partition numbers, labels and offsets, with two erase
            # blocks apiece so the page and sync failure paths run in seconds.
            for size in {row["capacity"] for row in abrelease.regions("a", pins)}:
                for length in (0, size):
                    header = header.replace(f', {size}, {length}, "'.encode(),
                                            f', 524288, {524288 if length else 0}, "'.encode())
            (folder / "abparts.h").write_bytes(header)
            (folder / "abrefs.h").write_text(abhealth.header({49: "a"*64}, "2"*64, abhealth.KERNEL))
            (folder / "abunit.h").write_text('#define AB_UNIT_SHA256 "' + "3"*64 + '"\n')
            (folder / "abresident-input.h").write_text(
                f'#define AB_RESIDENT_SOURCE "{B}"\n#define AB_RESIDENT_PIN "{PIN}"\n'
                f'#define AB_RESIDENT_MEDIA "{MEDIA}"\n')
            calls = """main ab_live_read ab_verify_cached_manifest ab_verify_manifest ab_txn_read
                       ab_applied ab_check_seed ab_services ab_check_installed ab_check_template
                       ab_check_endc ab_sha256_fd geteuid statvfs statfs getcwd stat lstat opendir
                       readdir closedir fopen open read fstat close fcntl pread pwrite ioctl syscall""".split()
            abbuild.manager(folder, "abresident9.c",
                            sources=("abboard.c", "abtxn.c", "abcache.c", "abinput.c",
                                     Path(__file__).resolve().with_name("resident9_guest.c")),
                            flags=[f"-Wl,--wrap={call}" for call in calls])
            run = subprocess.run(["qemu-aarch64", "./rg-ab"], cwd=folder, capture_output=True, timeout=25)
            self.assertEqual(run.returncode, 0, run.stderr.decode(errors="replace"))
            self.assertEqual(run.stdout.decode().splitlines(), [
                r._receipt("check", B, PIN).strip(), r._receipt("commit", B, PIN).strip()])


class Host(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.journal = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=WORK)))
        stack.enter_context(patch.object(r, "JOURNAL", self.journal))
        self.before = dict(boot_id=B, header="00414230ffffffff" + r.field.RECOVERY + TAIL,
                           logs=[B, "a"*64+" 0", "b"*64+" 0", "absent", "absent"])
        self.pending = dict(boot_id=A, header="00414230ffffffff" + r.field.BOOTED_A + TAIL, uptime=30)
        self.prepared = r.Stage([(Path("rg-ab"), r.HELPER, "d"*64, "700")],
                                b'{"serial":13}\n', b"signature", "e"*64, MEDIA)
        self.actions = []
        self.fault = None

        @contextmanager
        def stage(*args):
            yield "checked\n"

        def read(script, *, timeout, before_dispatch=None):
            launch = script.splitlines()[-1].split()
            self.assertEqual(launch[0], "./rg-resident9")
            action = launch[1]
            self.assertEqual(launch[2], B)
            if before_dispatch:
                before_dispatch()
            self.actions.append(action)
            if action == self.fault:
                raise TimeoutError("lost device ACK")
            return r._receipt(action, B, PIN).encode()

        self.dev = SimpleNamespace(boot=B, read=read)
        self.active = SimpleNamespace(boot=A)
        self.observer = stack.enter_context(patch.object(r, "observe", return_value=self.pending))
        for name, func in (("stage_files", stage), ("_logs", lambda *a: self.before["logs"]),
                           ("_reboot", lambda *a: self.actions.append("reboot")),
                           ("_new_boot", lambda *a: self.active)):
            stack.enter_context(patch.object(r.field, name, func))
        stack.enter_context(patch.object(r, "_waiting_ready"))
        stack.enter_context(patch.object(r, "_wait_network"))
        stack.enter_context(patch.object(r.ar, "_metadata", return_value=dict(serial=13)))

    def install(self):
        return r._install(self.dev, self.before, PIN, self.prepared)

    def test_pending_is_never_accepted_during_install(self):
        self.assertEqual(self.install()["boot_id"], A)
        self.assertEqual(self.actions, ["check", "commit", "reboot"])
        self.assertEqual(sorted(os.listdir(self.journal)), ["pending.json", "selected.json", "started.json"])
        self.assertTrue(self.observer.call_args.kwargs["pending"])

    def test_uncertain_commit_has_no_reboot_or_retry(self):
        self.fault = "commit"
        with self.assertRaises(TimeoutError):
            self.install()
        self.assertEqual(os.listdir(self.journal), ["started.json"])
        self.assertEqual(self.actions, ["check", "commit"])
        with self.assertRaises(ValueError):
            self.install()
        self.assertEqual(self.actions, ["check", "commit"])

    def test_bad_target_leaves_fallback_selected(self):
        self.fault = "check"
        with self.assertRaises(TimeoutError):
            self.install()
        self.assertEqual(self.actions, ["check"])
        self.assertFalse(list(self.journal.iterdir()))

    def test_verified_requires_fresh_boot_and_stable_configuration(self):
        self.install()
        returned = SimpleNamespace(boot="33333333-3333-4333-8333-333333333333")
        network = dict(config="1"*64, interface="ccmni2", rat="13")
        good = "00414230ffffffff" + r.GOOD_A + TAIL
        def controls(script):
            self.assertEqual(script, r.field.COPIES)
            return ((good + "\n") * 4).encode()

        returned.read = controls

        def accept(script, *, before_dispatch):
            self.assertEqual(script, f"/rom/usr/sbin/rg-ab confirm-resident {PIN} {A}")
            before_dispatch()
            self.actions.append("confirm")
            return b""

        def observe(dev, start, data, *, pending):
            return self.pending if pending else dict(boot_id=dev.boot, phase="confirmed", header=good)

        self.active.read = accept
        self.observer.side_effect = observe
        opts = SimpleNamespace(pin=PIN, boot_id=A)
        with patch.object(r, "_selected", return_value=(dict(before=self.before), dict(serial=13))), \
             patch.object(r, "_device", return_value=self.active), \
             patch.object(r, "_network", return_value=network) as probe, \
             patch.object(r.field, "_new_boot", return_value=returned), \
             patch.object(r.field, "reboot_checked", side_effect=lambda *_: self.actions.append("restart")):
            final = r.confirm(opts, object())
            self.assertEqual((final["boot_id"], final["phase"]), (returned.boot, "verified"))
            self.assertEqual(self.actions, ["check", "commit", "reboot", "confirm", "restart"])
            with self.assertRaisesRegex(ValueError, "independent normal restart"):
                r.verify(PIN, object(), self.active)
            probe.return_value = network | {"config": "2"*64}
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                r.verify(PIN, object(), returned)

    def test_failed_independent_health_cannot_confirm(self):
        self.install()
        opts = SimpleNamespace(pin=PIN, boot_id=A)
        self.active.read = lambda *a, **kw: self.fail("A must receive no write")
        with patch.object(r, "_selected", return_value=(dict(before=self.before), dict(serial=13))), \
             patch.object(r, "_device", return_value=self.active), \
             patch.object(r, "_network", side_effect=ValueError("PDP disconnected")), \
             self.assertRaisesRegex(ValueError, "PDP"):
            r.confirm(opts, object())
        self.assertFalse((self.journal / "confirm-started.json").exists())
