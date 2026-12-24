import struct
import subprocess
from pathlib import Path
import tempfile
import unittest

from firmware import TOP, WORK, image


class MedABI(unittest.TestCase):
    def test_transport_not_publishable(self):
        for marker in (b"rg_med_register_owner", b"MED stop unconfirmed"):
            with self.assertRaisesRegex(ValueError, "unqualified MED-MCU"):
                image.check_kernel(marker)

    def test_ports_no_address_disclosure(self):
        script = (TOP / "firmware/files/usr/sbin/rg-ports").read_text()
        with tempfile.TemporaryDirectory(dir=WORK) as name:
            root = Path(name)
            script = script.replace("/sys/", f"{root}/sys/").replace("/proc/", f"{root}/proc/")
            script = "ubus() { return 1; }\njsonfilter() { return 1; }\npidof() { return 1; }\n" + script
            dt = root / "sys/firmware/devicetree/base"
            node = dt / "medmcu@15f00000"
            desc = node / "reserve_memory_medmcu_desc"
            mem = dt / "reserved-memory"
            block = mem / "mblock-24-lk_medmcu_reserved_desc"

            def check(expected):
                data = subprocess.check_output(["sh", "-c", script], text=True, timeout=10)
                rows = [line for line in data.splitlines() if line.startswith("MEDMCU ")]
                self.assertEqual(rows, [f"MEDMCU descriptor={expected} mailbox=unverified forwarding=unverified"])

            node.mkdir(parents=True)
            (node / "compatible").write_bytes(b"mediatek,medmcu\0")
            (node / "status").write_bytes(b"okay\0")
            check("absent")
            raw = struct.pack("<QII", 0x61ab0000, 0x330000, 0)
            for bad in (raw[:-1], raw + b"\0", bytes(16), raw[::-1],
                        struct.pack("<QII", 0x6fce0000, 0x330000, 0)):
                desc.write_bytes(bad)
                check("invalid")
            desc.write_bytes(raw)
            check("unverified")
            block.mkdir(parents=True)
            (mem / "ranges").touch()
            for attr in ("#address-cells", "#size-cells"):
                (mem / attr).write_bytes(struct.pack(">I", 2))
            (block / "no-map").touch()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x330000))
            check("matched")
            (block / "reusable").touch()
            check("conflict")
            (block / "reusable").unlink()
            (block / "reg").write_bytes(struct.pack(">QQ", 0x61ab0000, 0x40000))
            check("conflict")
            self.assertEqual(desc.read_bytes(), raw)
