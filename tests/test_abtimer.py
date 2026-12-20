"""Test the preinit handoff using only a shell and an isolated directory."""
from pathlib import Path
import subprocess
import tempfile
import unittest

HOOK = Path(__file__).resolve().parents[1] / "firmware/nand/01_rg500l_ab"


class Timer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="work/firmware")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_control(self):
        hook = HOOK.read_text()
        for active, peer, state in (
                ("0f050000", "0e000100", "pending"), ("0f060000", "0e000100", "pending"),
                ("0f010100", "0e060000", "recovery"), ("0f020100", "0e040100", "confirmed"),
                ("0f070100", "0e000100", None), ("0f040000", "0e000100", None),
                ("0f050000", "0e010100", None), ("0f000100", "0e000101", None)):
            for slot in "ab":
                control = active + peer if slot == "a" else peer + active
                script = "boot_hook_add() { :; }\n" + hook + '\nrg_ab_state "$1" "$2"'
                run = subprocess.run(["sh", "-c", script, "sh", slot, control],
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode, int(state is None))
                self.assertEqual(run.stdout.strip(), state or "")

    def test_factory_control(self):
        script = "boot_hook_add() { :; }\n" + HOOK.read_text() + '\nrg_ab_state "$@"'
        for active, peer, state in (
                ("0f030000", "0e020100", "pending"), ("0f040000", "0e020100", "pending"),
                ("0f000000", "0e020100", "pending"), ("0f010000", "0e000100", "pending"),
                ("0f020102", "0e010000", "recovery"), ("0f010100", "0e040000", "recovery"),
                ("0f000100", "0e000100", "confirmed"), ("0f030000", "0e000000", None),
                ("0f070000", "0e000100", None), ("0f020102", "0e000100", None),
                ("0f000103", "0e000000", None)):
            for slot in "ab":
                control = active + peer if slot == "a" else peer + active
                with self.subTest(slot=slot, control=control):
                    run = subprocess.run(["sh", "-c", script, "sh", slot, control, "10"],
                                         capture_output=True, text=True)
                    self.assertEqual(run.returncode, int(state is None))
                    self.assertEqual(run.stdout.strip(), state or "")

    def test_preinit_timer_arguments(self):
        hook = HOOK.read_text()
        hook = hook.replace("/tmp/rg500l-slot.lock", "./lock")
        script = 'boot_hook_add() { :; }\n' + hook + r"""
rg_ab_begin() { printf '%s %s\n' "$boot" "$value"; }
rg_ab_timer() { printf '%s\n' "$#" "$@" >received; }
boot=$1
value=$2
rg_ab_preinit
wait
"""
        boot = "12345678-1234-1234-1234-123456789abc"
        for count in (5, 6):
            active = f"0f0{count}0000"
            for value in (active + "0e000100", "0e000100" + active):
                with self.subTest(control=value):
                    args = self.tmp / "received"
                    args.unlink(missing_ok=True)
                    subprocess.run(["sh", "-c", script, "sh", boot, value],
                                   cwd=self.tmp, check=True, timeout=5)
                    self.assertEqual(args.read_text().splitlines(), ["2", boot, value])

    def test_budget(self):
        hook = HOOK.read_text()
        hook = hook.replace("/proc/uptime", "uptime").replace("exec /proc/self/fd/6/usr/sbin/rg-ab",
                                                               "exec echo")
        hook = hook.replace("/proc/self/fd/6/lib/libc.so", "advance")
        script = """boot_hook_add() { :; }
advance() { echo "$5"; echo '300.00 0' >uptime; }
""" + hook + "\nrg_ab_timer id 0f0500000e000100"
        for seconds in (0, 239, 299, 300, 301):
            (self.tmp / "uptime").write_text(f"{seconds}.99 0\n")
            output = subprocess.check_output(["sh", "-c", script], cwd=self.tmp, text=True)
            wait = f"{300 - seconds}\n" if seconds < 300 else ""
            self.assertEqual(output, wait + "timeout id 0f0500000e000100\n")
