import os
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware.full import spflash
from firmware.fullimage import load_layout, sha


class Factory(unittest.TestCase):
    def test_reject_wrong_layout_and_scatter(self):
        layout = load_layout()
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            for bad in (replace(layout, board="wrong"),
                        replace(layout, boot_index=layout.sig_index, sig_index=layout.boot_index)):
                with self.assertRaisesRegex(ValueError, "unexpected SPFT layout"):
                    spflash.verify_factory(base, bad)
            (base / spflash.SCATTER).write_bytes(b"<root/>")
            with self.assertRaisesRegex(ValueError, "unexpected SPFT input"):
                spflash.verify_factory(base, layout)

    def test_reject_replaced_agents(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            agent = base / "download_agent"
            agent.mkdir()
            pins = {}
            for name in spflash.AGENTS:
                (agent / name).write_bytes(name.encode())
                pins[name] = sha(name.encode())
            layout = load_layout()
            rows = []
            for i, (name, start, size, _) in enumerate(layout.parts):
                op = ""
                if name == "user_data":
                    op, size = "NEEDRESIZE", 0x2000000
                elif name == "pmt":
                    op, start = "RESERVED", 0xFFFF0004
                rows.append(f'<partition_index name="SYS{i}"><partition_name>{name}</partition_name>'
                            f'<linear_start_addr>{start:x}</linear_start_addr>'
                            f'<physical_start_addr>{start:x}</physical_start_addr>'
                            f'<partition_size>{size:x}</partition_size>'
                            f'<operation_type>{op}</operation_type></partition_index>')
            xml = ("<root><storage_type>" + "".join(rows) + "</storage_type></root>").encode()
            (base / spflash.SCATTER).write_bytes(xml)
            with patch.dict(spflash.AGENTS, pins), patch.object(spflash, "FACTORY_SHA", sha(xml)):
                spflash.verify_factory(base, layout)
                for name in pins:
                    path = agent / name
                    path.write_bytes(b"changed")
                    with self.subTest(name=name), self.assertRaises(ValueError):
                        spflash.verify_factory(base, layout)
                    path.write_bytes(name.encode())

    @unittest.skipUnless(os.environ.get("FACTORY"), "set FACTORY to the original vendor directory")
    def test_factory(self):
        spflash.verify_factory(Path(os.environ["FACTORY"]).absolute(), load_layout())
