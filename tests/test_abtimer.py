"""Test the preinit handoff using only a shell and an isolated directory."""
from pathlib import Path
import subprocess
import tempfile
import unittest

HOOK = Path(__file__).resolve().parents[1] / "firmware/nand/01_rg500l_ab"


class Preinit(unittest.TestCase):
    def test_private_slot_lock(self):
        hook = HOOK.read_text().replace("/tmp/rg500l-slot.lock", "./lock")
        with tempfile.TemporaryDirectory(dir="work/firmware") as directory:
            script = "boot_hook_add() { :; }\n" + hook + """
rg_ab_begin() { flock -x 9; }
rg_ab_hold() { exit 1; }
umask 022
rg_ab_preinit
touch ordinary
"""
            subprocess.run(["sh"], input=script, cwd=directory, text=True, check=True, timeout=3)
            self.assertEqual((Path(directory) / "lock").stat().st_mode & 0o777, 0o600)
            self.assertEqual((Path(directory) / "ordinary").stat().st_mode & 0o777, 0o644)

    def test_factory_control(self):
        script = "boot_hook_add() { :; }\n" + HOOK.read_text() + '\nrg_ab_state "$@"'
        for active, peer, state in (
                *((f"0f0{count}0000", "0e020100", "pending") for count in range(7)),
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

        for version in ("", "8", "9"):
            self.assertNotEqual(subprocess.run(["sh", "-c", script, "sh", "a", "0f0500000e000100",
                                                version], capture_output=True).returncode, 0)
