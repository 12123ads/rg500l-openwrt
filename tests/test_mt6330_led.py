"""Compile the MT6330 Isink sequence against a register mock."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class Mt6330Led(unittest.TestCase):
    def test_register_map_order_and_errors(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "work") as tmp:
            binary = Path(tmp) / "mt6330-led"
            subprocess.run(
                ["cc", "-std=gnu11", "-O1", "-g", "-pthread",
                 "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                 "-I", ROOT / "firmware/pmif", ROOT / "tests/mt6330_led.c",
                 "-o", binary],
                check=True)
            subprocess.run([binary], check=True, timeout=10)
