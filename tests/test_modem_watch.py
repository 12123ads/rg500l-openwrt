"""Run the real ready watcher against isolated process and modem observations."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WATCH = ROOT / "firmware/packages/rg500l-modem/files/usr/libexec/rg500l/modem"


class ModemWatch(unittest.TestCase):
    def run_watch(self, scenario):
        with tempfile.TemporaryDirectory(dir=ROOT / "work") as tmp:
            root = Path(tmp)
            (root / "run").mkdir()
            (root / "pids").mkdir()
            (root / "bin").mkdir()
            (root / "boot-state").write_text("md1:4\n")
            (root / "run/modem").write_text("services\n")
            for name, pid in (("ccci_fsd", 201), ("ccci_mdinit", 202), ("mtk_netagent", 203),
                              ("ql_netd", 301), ("ql_ril_service", 401), ("atcid", 204)):
                (root / "pids" / name).write_text(str(pid) + "\n")

            def script(name, body):
                target = root / name
                target.write_text("#!/bin/sh\n" + body)
                target.chmod(0o700)

            script("bin/pidof", """
found=
for name do
    if [ -s "pids/$name" ]; then cat "pids/$name"; found=1; fi
done
[ -n "$found" ]
""")
            script("bin/logger", 'printf "%s\\n" "$*" >> published\n')
            script("rf", 'echo "$*" >> rf-calls\n')
            script("schedule", 'exit 0\n')
            script("bin/sleep", """
n=$(cat step 2>/dev/null || echo 0)
n=$((n+1)); echo "$n" > step
echo "$n $(cat run/modem)" >> observations
case "$scenario:$n" in
    initial:2|clients:3|fast:5|modem:6|shutdown:2) touch run/stop;;
    clients:1) echo 402 > pids/ql_ril_service;;
    shutdown:1) echo 211 > pids/ccci_fsd; touch run/stop;;
    fast:1) echo 211 > pids/ccci_fsd;;
    fast:3|modem:4) echo 302 > pids/ql_netd; echo 402 > pids/ql_ril_service;;
    modem:1) echo md1:1 > boot-state; rm pids/ccci_fsd;;
    modem:2) echo md1:4 > boot-state; echo 211 > pids/ccci_fsd;;
esac
[ "$n" -lt 10 ] || exit 99
""")
            source = WATCH.read_text().replace("work=/tmp/rg500l", "work=./run")
            source = source.replace("/sys/kernel/ccci/boot", "./boot-state")
            source = source.replace("/usr/libexec/rg500l/rf restore", "./rf restore")
            source = source.replace("/usr/libexec/rg-schedule ready", "./schedule ready")
            source = """kill() {
    [ "$1" = -TERM ] || exit 97
    case "$2" in 301|401) echo "$2" >> signalled;; *) exit 98;; esac
}
""" + source
            (root / "watch").write_text(source)
            result = subprocess.run(["sh", "watch", "watch"], cwd=root,
                                    env=dict(os.environ, PATH=str(root / "bin") + ":" + os.environ["PATH"],
                                             scenario=scenario),
                                    text=True, capture_output=True, timeout=4)
            self.assertEqual(result.returncode, 0, result.stderr)
            signals = (root / "signalled").read_text().splitlines() if (root / "signalled").exists() else []
            observations = dict(line.split() for line in (root / "observations").read_text().splitlines())
            ready = [line for line in (root / "published").read_text().splitlines() if line == "-t rg500l ready"]
            return signals, observations, ready

    def test_first_boot_does_not_restart_clients(self):
        signals, states, ready = self.run_watch("initial")
        self.assertEqual(signals, [])
        self.assertEqual(states, {"1": "ready", "2": "ready"})
        self.assertEqual(len(ready), 1)

    def test_modem_return_replaces_clients_once_before_ready(self):
        signals, states, ready = self.run_watch("modem")
        self.assertCountEqual(signals, ["301", "401"])
        self.assertEqual(states["2"], "handshake")
        self.assertEqual(states["3"], "services")
        self.assertEqual(states["4"], "services")
        self.assertEqual(states["5"], "ready")
        self.assertEqual(len(ready), 2)

    def test_restart_between_samples_is_detected_by_fsd(self):
        signals, states, ready = self.run_watch("fast")
        self.assertCountEqual(signals, ["301", "401"])
        self.assertEqual(states["2"], "services")
        self.assertEqual(states["3"], "services")
        self.assertEqual(states["4"], "ready")
        self.assertEqual(len(ready), 2)

    def test_client_only_restart_does_not_restart_its_peers(self):
        signals, states, ready = self.run_watch("clients")
        self.assertEqual(signals, [])
        self.assertTrue(all(value == "ready" for value in states.values()))
        self.assertEqual(len(ready), 2)

    def test_shutdown_prevents_client_restart(self):
        signals, _, ready = self.run_watch("shutdown")
        self.assertEqual(signals, [])
        self.assertEqual(len(ready), 1)
