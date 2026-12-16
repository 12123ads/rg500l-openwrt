import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from firmware import WORK, soak, throughput


class ModelObservation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=WORK)))
        self.trust = self.root / "hosts"
        self.trust.write_text("pinned fixture\n")

    def test_usb_master_closes_on_interruption(self):
        with patch("firmware.soak.subprocess.run") as run:
            with self.assertRaises(KeyboardInterrupt):
                with soak.observation_command("192.168.77.1", self.trust, "usb0", True) as cmd:
                    self.assertIn("StrictHostKeyChecking=yes", cmd)
                    self.assertIn("PubkeyAuthentication=no", cmd)
                    self.assertIn("BatchMode=yes", cmd)
                    self.assertEqual(cmd[-1], soak.PROBE)
                    raise KeyboardInterrupt()
            self.assertIn("-MNf", run.call_args_list[0].args[0])
            self.assertIn("exit", run.call_args_list[-1].args[0])
            for host, dev in (("192.168.78.1", "lan"), ("192.168.77.1", None)):
                with self.assertRaises(ValueError), soak.observation_command(host, self.trust, dev, True):
                    self.fail("unexpected connection")
            self.assertEqual(run.call_count, 2)

    def test_bound_transfer(self):
        counter = self.root / "enp2s0/statistics/rx_bytes"
        counter.parent.mkdir(parents=True)
        gw, source, dest = "192.168.78.1", "192.168.78.50", "1.1.1.1"
        good = f"{source} {dest} 200 0 1000000 0.5"
        def run(cmd, **kw):
            if cmd[0] == "ip":
                return json.dumps([dict(gateway=gw, dev="enp2s0", prefsrc=source)])
            if cmd[0] == "dig":
                self.assertIn("@" + gw, cmd)
                return dest
            self.assertIn("if!enp2s0", cmd)
            self.assertIn("example.com:443:" + dest, cmd)
            counter.write_text(str(end))
            return response

        args = "enp2s0", "https://example.com/file", 1000000
        for response, end in ((good, 1000005), (good.replace(source, "192.168.77.7"), 1000005),
                              (good.replace("200", "302"), 1000005), (good, 5)):
            counter.write_text("5")
            if response == good and end > 5:
                self.assertEqual(throughput.measure(*args, run=run, net=self.root)["https_mbit_s"], 16)
            else:
                with self.assertRaises(ValueError):
                    throughput.measure(*args, run=run, net=self.root)
