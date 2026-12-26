"""Run the real ucode rf helper under the target qemu environment."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
RF = ROOT / "firmware/packages/rg500l-modem/files/usr/libexec/rg500l/rf"


class FlightPanel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="rf-", dir=ROOT / "work")
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        (self.cwd / "delta").mkdir(mode=0o700)
        (self.cwd / "modem").write_text("ready\n")
        (self.cwd / "modem.generation").write_text("00000000-0000-4000-8000-000000000001\n")
        (self.cwd / "radio-power").write_text("1\n")
        (self.cwd / "rg500l").write_text(
            "config radio 'radio'\n\toption flight_mode '0'\n"
            "config mobile 'mobile'\n\toption rf '1'\n")
        for name, body in {
            "cli": '#!/bin/sh\ncase "$2" in\n'
                   " 'AT+CFUN?') printf '+CFUN: %s\\r\\n\\r\\nOK\\r\\n' \"$(cat radio-power)\";;\n"
                   " 'AT+CFUN=4') echo 4 > radio-power; echo OK;;\n"
                   " *) echo ERROR;;\nesac\n",
            "quota": '#!/bin/sh\necho "$QUOTA_REPLY"\n',
            "panel-event": '#!/bin/sh\necho "$*" >> panel-events\n',
        }.items():
            path = self.cwd / name
            path.write_text(body)
            path.chmod(0o700)
        source = RF.read_text()
        for old, new in (
            ("cursor()", "cursor('.', './delta', '')"),
            ("cursor('/etc/config', directory, '')", "cursor('.', directory, '')"),
            ("/etc/config/rg500l", str(self.cwd / "rg500l")),
            ("/tmp/rg500l/", "./"),
            ("const cli = 'timeout -s KILL 4 chroot /modemroot /usr/bin/mipc_wan_cli --at_cmd ';",
             "const cli = './cli --at_cmd ';"),
            ("const quota = '/usr/libexec/rg500l/quota ';", "const quota = './quota ';"),
            ("fs.popen('/usr/libexec/rg-panel reload', 'r')", "fs.popen('./panel-event reload', 'r')"),
        ):
            source = source.replace(old, new)
        (self.cwd / "rf").write_text(source)
        self.cmd = ["qemu-aarch64", "-L", str(TARGET), "-E",
                    f"LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib",
                    TARGET / "usr/bin/ucode", "-L", TARGET / "usr/lib/ucode/*.so",
                    "rf"]

    def run_rf(self, *args, quota='{"ok":true,"flight_mode":1}'):
        env = dict(os.environ, PATH=str(self.cwd) + ":" + os.environ["PATH"],
                   QUOTA_REPLY=quota)
        out = subprocess.run(self.cmd + list(args), cwd=self.cwd, env=env,
                             capture_output=True, text=True, check=True, timeout=10)
        return json.loads(out.stdout)

    def test_applied_but_policy_unconfirmed_still_notifies(self):
        result = self.run_rf("flight_set", "1",
                             quota='{"ok":false,"flight_mode":1}')
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "policy_unconfirmed")
        self.assertTrue(result["saved"])
        self.assertEqual((self.cwd / "panel-events").read_text().strip(), "reload")

    def test_success_notifies_and_noop_restore_does_not(self):
        self.run_rf("flight_set", "1")
        self.assertEqual((self.cwd / "panel-events").read_text().strip(), "reload")
        (self.cwd / "panel-events").unlink()
        (self.cwd / "rg500l").write_text(
            "config radio 'radio'\n\toption flight_mode '0'\n"
            "config mobile 'mobile'\n\toption rf '1'\n")
        result = self.run_rf("restore", "00000000-0000-4000-8000-000000000001")
        self.assertTrue(result["ok"])
        self.assertFalse((self.cwd / "panel-events").exists())
