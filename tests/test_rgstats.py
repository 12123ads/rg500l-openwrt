import json
from pathlib import Path
import subprocess
import unittest


FILES = Path(__file__).resolve().parents[1] / "firmware/packages/rg500l-modem/files"
AWK = FILES / "usr/libexec/rg500l/history.awk"


def run(action, state="", **values):
    args = ["awk", "-v", "action=" + action]
    for key, value in values.items():
        args.extend(["-v", f"{key}={value}"])
    return subprocess.run(args + ["-f", AWK], input=state, text=True,
                          check=True, capture_output=True).stdout


class History(unittest.TestCase):
    def test_rpc(self):
        rpc = FILES / "usr/libexec/rpcd/rgstats"
        self.assertEqual(json.loads(subprocess.check_output([rpc, "list"])), {"status": {}})
        self.assertFalse(json.loads(subprocess.check_output(
            [rpc, "call", "status"], input=b"{}\n"))["ready"])
        self.assertEqual(subprocess.run([rpc, "call", "reset"]).returncode, 2)

    def test_sessions(self):
        state = ""
        now = 100
        def sample(rx, **overrides):
            nonlocal state, now
            now += 30
            params = dict(now=now, wall=1700000000+now, up=now, device="ccmni1",
                          idx=5, rx=rx, tx=now, stamp=now, csq=0, rat=11, persistent=0)
            state = run("sample", state, **(params | overrides))
            return json.loads(run("status", state, now=now))

        base = 2**64 - 100
        self.assertFalse(sample(base)["samples"][-1]["valid"])
        first = sample(base+1)
        self.assertEqual((first["rx"], first["tx"]), ("1", "30"))
        self.assertEqual(first["samples"][-1]["csq"], 0)
        for changes in [dict(up=1), dict(device="ccmni2"), dict(idx=9), {},
                        dict(rx=0), dict(rx=""), dict(rx=2**64)]:
            row = sample(**({"rx": base+2, "csq": 99} | changes))["samples"][-1]
            self.assertFalse(row["valid"])
            self.assertEqual(row["csq"], -1)
        saved = run("restore", " ".join(state.split()[:2])).strip()
        state = ""
        restored = sample(100, saved=saved, stamp=1)
        self.assertEqual(restored["rx"], "1")
        self.assertEqual(restored["samples"][0]["csq"], -1)
        self.assertFalse(restored["samples"][0]["valid"])
        for i in range(120):
            result = sample(101+i)
        self.assertEqual(result["rx"], "121")
        self.assertEqual(len(result["samples"]), 120)
        self.assertTrue(result["samples"][0]["valid"])
        self.assertFalse(json.loads(run("status", state, now=now+91))["ready"])
        with self.assertRaises(subprocess.CalledProcessError):
            run("restore", "1 bad")
