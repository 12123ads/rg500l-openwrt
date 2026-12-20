"""Drive the split rg-modem instances and readiness publisher without the device."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "firmware/packages/rg500l-modem/files"
INIT = FILES / "etc/init.d/rg-modem"
MODEM = FILES / "usr/libexec/rg500l/modem"
CORE = ("ccci_fsd", "mtk_netagent", "ql_netd", "ql_ril_service", "atcid")
ALL = CORE + ("ccci_mdinit",)
VENDOR = ("nvram_daemon", "ccci_fsd", "ccci_mdinit", "mtk_netagent", "ql_netd",
          "ql_ril_service", "atci_service", "atcid", "mipc_submonitor")


def rewritten():
    """Rebase the device paths onto the temporary directory."""
    text = MODEM.read_text()
    text = text.replace('chroot "$root" /usr/bin/', './bin/')
    text = text.replace('/modemroot', 'root')
    text = text.replace('/tmp/rg500l', 'work')
    text = text.replace('/sys/kernel/ccci/boot', 'boot')
    text = text.replace('/proc/sys/kernel/random/uuid', 'uuid')
    text = text.replace('/sys/power/', 'power/')
    text = text.replace('/usr/libexec/rg500l/mount', './bin/mount')
    return text


class ModemService(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.tmp.cleanup)
        self.cwd = Path(self.tmp.name)
        self.bin = self.cwd / "bin"
        self.bin.mkdir()
        (self.cwd / "work").mkdir()
        (self.cwd / "root/tmp").mkdir(parents=True)
        (self.cwd / "alive").mkdir()
        (self.cwd / "boot").write_text("")
        (self.cwd / "uuid").write_text("epoch-1\n")
        (self.cwd / "script").write_text(rewritten())
        (self.cwd / "trace").touch()
        self.stub("bin/logger", 'echo "log $*" >> trace\n')
        self.stub("bin/sleep", 'echo "sleep $1" >> trace\n[ -x ./advance ] && ./advance\nexit 0\n')
        self.stub("bin/pidof", 'f=alive/$1; [ -s "$f" ] && { cat "$f"; exit 0; }; exit 1\n')
        self.stub("bin/mount", 'echo mount >> trace\n: >work/mounted\necho 1 >root/tmp/nvram_init\n')
        for name in VENDOR:
            self.stub("bin/" + name, 'echo "{0} $*" >> trace\nexit 0\n'.format(name))

    def stub(self, name, body):
        path = self.cwd / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def advance(self, body):
        path = self.cwd / "advance"
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def alive(self, *names):
        for name in names:
            (self.cwd / "alive" / name).write_text("100\n")

    def run_modem(self, *args):
        env = {"PATH": "{0}:{1}".format(self.bin, os.environ["PATH"]),
               "TMPDIR": str(self.cwd)}
        return subprocess.run(["/bin/sh", "script", *args], cwd=self.cwd, env=env,
                              capture_output=True, text=True, timeout=10)

    def trace(self):
        return (self.cwd / "trace").read_text().splitlines()

    def state(self):
        return (self.cwd / "work/modem").read_text().strip()

    def generation(self):
        return (self.cwd / "work/modem.generation").read_text().strip()

    def test_init_starts_one_named_instance_per_step(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            root = Path(tmp)
            (root / "vendor").mkdir()
            exe = root / "vendor/ql_datacall"
            exe.write_text("")
            exe.chmod(0o755)
            (root / "ccci_monitor").touch()
            (root / "work").mkdir()
            for name in ("modem", "radio", "mobile"):
                stub = root / name
                stub.write_text("#!/bin/sh\necho \"{0} $*\" >> trace\n".format(name))
                stub.chmod(0o755)
            (root / "trace").touch()
            source = INIT.read_text()
            self.assertIn("[ -x /opt/rg500l/vendor/usr/bin/ql_datacall ] || return 0", source)
            self.assertIn("[ -c /dev/ccci_monitor ] || return 0", source)
            source = source.replace("#!/bin/sh /etc/rc.common", "")
            source = source.replace("[ -c /dev/ccci_monitor ]", "true")
            source = source.replace("/opt/rg500l/vendor/usr/bin/ql_datacall", "./vendor/ql_datacall")
            source = source.replace("/tmp/rg500l", "work")
            source = source.replace("/usr/libexec/rg500l/modem", "./modem")
            source = source.replace("/usr/libexec/rg500l/radio", "./radio")
            source = source.replace("/usr/libexec/rpcd/rg500l.mobile", "./mobile")
            (root / "init").write_text(source)
            (root / "run").write_text("""
procd_open_instance() { echo "instance $1" >> trace; }
procd_set_param() { echo "param $*" >> trace; }
procd_close_instance() { :; }
. ./init
start_service
stop_service
""")
            proc = subprocess.run(["/bin/sh", "run"], cwd=root, capture_output=True,
                                  text=True, timeout=5)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = (root / "trace").read_text().splitlines()
            names = [line.split(" ", 1)[1] for line in lines if line.startswith("instance ")]
            self.assertEqual(names, ["nvram", "fsd", "mdinit", "mtk_netagent", "ql_netd",
                                     "ql_ril_service", "atci_service", "atcid",
                                     "mipc_submonitor", "watch", "radio", "sms"])
            commands = [line[len("param command "):] for line in lines
                        if line.startswith("param command ")]
            expected = (["./modem nvram", "./modem fsd", "./modem mdinit"] +
                        ["./modem service " + name for name in names[3:9]] +
                        ["./modem watch", "./radio", "./mobile watch"])
            self.assertEqual(commands, expected)
            respawn = {}
            current = None
            for line in lines:
                if line.startswith("instance "):
                    current = line.split(" ", 1)[1]
                    respawn[current] = False
                elif line == "param respawn 3600 15 0":
                    respawn[current] = True
            self.assertFalse(respawn["nvram"])
            self.assertTrue(all(respawn[name] for name in names[1:]))
            self.assertIn("modem stop", lines)

    def test_nvram_mounts_before_daemon_and_fails_without_wake_lock(self):
        (self.cwd / "power").mkdir()
        for name in ("wake_lock", "wake_unlock"):
            (self.cwd / "power" / name).touch()
        self.assertEqual(self.run_modem("nvram").returncode, 0)
        self.assertEqual(self.trace(), ["log -t rg500l mounting", "mount",
                                        "log -t rg500l nvram", "nvram_daemon "])
        self.assertEqual(self.state(), "nvram")
        (self.cwd / "power/wake_lock").unlink()
        (self.cwd / "work/modem").unlink()
        (self.cwd / "trace").write_text("")
        self.assertEqual(self.run_modem("nvram").returncode, 1)
        self.assertEqual(self.trace(), ["log -t rg500l mounting", "mount",
                                        "log -t rg500l no wake lock"])

    def test_fsd_waits_for_nvram_and_keeps_vendor_argv(self):
        (self.cwd / "work/mounted").touch()
        self.advance("echo 1 >root/tmp/nvram_init\necho nvram-up >>trace\n")
        self.assertEqual(self.run_modem("fsd").returncode, 0)
        self.assertEqual(self.trace(), ["sleep 1", "nvram-up",
                                        "log -t rg500l handshake", "ccci_fsd 0 1 100"])
        self.assertEqual(self.state(), "handshake")

    def test_mdinit_starts_after_fsd_with_vendor_argv(self):
        (self.cwd / "work/mounted").touch()
        self.advance("""
n=$(cat step 2>/dev/null || echo 0); n=$((n+1)); echo $n >step
if [ "$n" = 1 ]; then
    echo 100 >alive/ccci_fsd
    echo fsd-up >>trace
fi
""")
        self.assertEqual(self.run_modem("mdinit").returncode, 0)
        self.assertEqual(self.trace(), ["sleep 1", "fsd-up", "sleep 1",
                                        "log -t rg500l handshake", "ccci_mdinit 0"])

    def test_service_waits_for_modem_then_netagent(self):
        (self.cwd / "work/mounted").touch()
        self.advance("""
n=$(cat step 2>/dev/null || echo 0); n=$((n+1)); echo $n >step
if [ "$n" = 1 ]; then printf md1:4 >boot; echo md-up >>trace; fi
if [ "$n" = 2 ]; then echo 100 >alive/mtk_netagent; echo agent-up >>trace; fi
""")
        self.assertEqual(self.run_modem("service", "ql_netd").returncode, 0)
        self.assertEqual(self.trace(), ["sleep 2", "md-up", "sleep 1", "agent-up", "sleep 2",
                                        "log -t rg500l services", "ql_netd "])
        (self.cwd / "trace").write_text("")
        self.assertEqual(self.run_modem("service", "not_a_service").returncode, 2)
        self.assertEqual(self.trace(), [])
        (self.cwd / "work/modem").write_text("ready\n")
        self.assertEqual(self.run_modem("service", "mipc_submonitor").returncode, 0)
        self.assertEqual(self.state(), "ready")
        self.assertEqual(self.trace(), ["sleep 2", "mipc_submonitor "])

    def test_watch_withholds_ready_without_every_core_process(self):
        (self.cwd / "boot").write_text("md1:4")
        self.alive(*(CORE[:-1] + ("ccci_mdinit",)))
        self.advance(": >work/stop\n")
        self.assertEqual(self.run_modem("watch").returncode, 0)
        self.assertEqual(self.state(), "services")
        self.assertFalse((self.cwd / "work/modem.generation").exists())

    def test_watch_publishes_ready_with_a_new_generation(self):
        (self.cwd / "boot").write_text("md1:4")
        self.alive(*ALL)
        self.advance(": >work/stop\n")
        self.assertEqual(self.run_modem("watch").returncode, 0)
        self.assertEqual(self.state(), "ready")
        self.assertEqual(self.generation(), "epoch-1")

    def test_watch_detects_recovery_inside_a_poll_interval(self):
        (self.cwd / "boot").write_text("md1:4")
        self.alive(*ALL)
        (self.cwd / "work/modem").write_text("ready\n")
        (self.cwd / "work/modem.generation").write_text("old\n")
        self.advance("""
n=$(cat step 2>/dev/null || echo 0); n=$((n+1)); echo $n >step
if [ "$n" = 1 ]; then
    cat work/modem >state.during
    echo 999 >alive/ql_netd
    echo epoch-2 >uuid
fi
if [ "$n" = 2 ]; then : >work/stop; fi
""")
        self.assertEqual(self.run_modem("watch").returncode, 0)
        self.assertEqual((self.cwd / "state.during").read_text().strip(), "ready")
        self.assertEqual(self.state(), "ready")
        self.assertEqual(self.generation(), "epoch-2")

    def test_watch_pauses_access_when_modem_boots_late(self):
        (self.cwd / "work/modem").write_text("ready\n")
        (self.cwd / "work/modem.generation").write_text("old\n")
        self.alive(*ALL)
        self.advance("""
n=$(cat step 2>/dev/null || echo 0); n=$((n+1)); echo $n >step
if [ "$n" = 1 ]; then
    cat work/modem.generation >gen.during
    printf md1:4 >boot
fi
if [ "$n" = 2 ]; then : >work/stop; fi
""")
        self.assertEqual(self.run_modem("watch").returncode, 0)
        self.assertEqual((self.cwd / "gen.during").read_text().strip(), "old")
        self.assertEqual(self.state(), "ready")
        self.assertEqual(self.generation(), "epoch-1")
        self.assertEqual(self.trace().count("log -t rg500l handshake"), 1)
        self.assertEqual(self.trace().count("log -t rg500l ready"), 1)

    def test_stop_publishes_stopped_and_prevents_ready(self):
        self.assertEqual(self.run_modem("stop").returncode, 0)
        self.assertEqual(self.state(), "stopped")
        self.assertTrue((self.cwd / "work/stop").exists())
        (self.cwd / "boot").write_text("md1:4")
        self.alive(*ALL)
        self.assertEqual(self.run_modem("watch").returncode, 0)
        self.assertEqual(self.state(), "stopped")
        self.assertFalse((self.cwd / "work/modem.generation").exists())


if __name__ == "__main__":
    unittest.main()
