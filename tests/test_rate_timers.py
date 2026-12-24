"""Exercise the shipped shell entrypoint, retaining real flock and atomic file updates."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[1]
OPENWRT = Path(os.environ.get("RG_RATE_OPENWRT", ROOT / "work/firmware/openwrt"))
TARGET = OPENWRT / "build_dir/target-aarch64_cortex-a53_musl/root-mediatek"

class ScheduleDispatch(unittest.TestCase):
    def setUp(self):
        parent = Path(os.environ.get("RG_RATE_TMP", ROOT / "work"))
        parent.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.runtime = self.path / "run"
        self.runtime.mkdir()
        self.tab = self.path / "root"
        self.job = "17 3 * * 1 /sbin/admin-maintenance\n"
        self.tab.write_text(self.job)
        self.events = self.path / "events"
        self.events.touch()
        self.clockfile = self.path / "image-time"
        self.clockfile.touch()
        os.utime(self.clockfile,(1700000000,1700000000))
        self.state = self.path / "cell.json"
        self.status(False)
        cell = self.path / "mobile"
        cell.write_text(f"""#!/bin/sh
case "$1" in
call) test "$2" = cell_schedule || exit 2; cat {self.state};;
schedule) echo schedule >> {self.events}; if test -e {self.path}/done; then cp {self.path}/off {self.state}; fi;;
*) exit 2;;
esac
""")
        cell.chmod(0o700)
        self.rate = self.path / "rate"
        self.rate.write_text(f'#!/bin/sh\necho "rate $*" >> {self.events}\n')
        self.rate.chmod(0o700)
        crond = self.path / "crond"
        crond.write_text(f'#!/bin/sh\necho "cron $*" >> {self.events}\n')
        crond.chmod(0o700)
        jsonfilter = self.path / "jsonfilter"
        jsonfilter.write_text("#!/bin/sh\nexec " + shlex.join(["qemu-aarch64","-L",str(TARGET),"-E",
            f"LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib",str(TARGET/"usr/bin/jsonfilter")])+' "$@"\n')
        jsonfilter.chmod(0o700)
        (self.path / "cellconfig").touch()
        self.helper = self.path / "schedule"
        data = (ROOT / "firmware/files/usr/libexec/rg-schedule").read_text()
        for old, new in {"/tmp/rg500l":self.runtime, "/etc/crontabs/root":self.tab, "/etc/init.d/cron":crond,
                         "/rom/etc/openwrt_release":self.clockfile, "/etc/config/rg_cell_schedule":self.path/"cellconfig",
                         "/usr/libexec/rpcd/rg500l.mobile":cell, "/usr/libexec/rg500l/ratelimit":self.rate}.items():
            data = data.replace(old,str(new))
        self.helper.write_text(data)
        self.helper.chmod(0o700)

    def status(self,enabled,manual=False,pending=False,needs=False):
        self.state.write_text(json.dumps(dict(ok=True,enabled=enabled,manual_override=manual,
                                               restore_pending=pending,needs_tick=needs)))

    def invoke(self,*args,**extra):
        env = dict(os.environ,PATH=str(self.path)+":"+os.environ["PATH"],**extra)
        return subprocess.run([self.helper,*args],env=env,check=True,capture_output=True,text=True,timeout=7)

    def test_concurrent_cron_preserves_admin_and_other_owners(self):
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(lambda key:self.invoke("cron",key,"1"), ["panel","cell","rate"]))
        keep=self.tab.read_text().splitlines()
        self.assertEqual(keep[0],self.job.strip())
        self.assertEqual(len(keep),4)
        self.invoke("cron","rate","1")
        self.assertEqual(self.tab.read_text().splitlines(),keep)
        self.invoke("cron","rate","0")
        self.assertEqual(self.tab.read_text().splitlines(),[line for line in keep if str(self.rate) not in line])

    def test_trust_revocation_and_cell_pending_dispatch(self):
        marker=self.runtime/"clock-trust.json"
        self.invoke("rtc")
        self.assertEqual(json.loads(marker.read_text()),{"boot":Path("/proc/sys/kernel/random/boot_id").read_text().strip(),"source":"rtc"})
        self.assertNotIn("schedule", self.events.read_text())
        self.status(True)
        self.invoke("ready")
        self.assertIn("/usr/libexec/rg-schedule cell",self.tab.read_text())
        self.assertEqual(self.events.read_text().splitlines().count("schedule"),1)
        self.status(True,manual=True)
        self.invoke("ntp",ACTION="stratum",stratum="4")
        self.assertEqual(json.loads(marker.read_text())["source"],"ntp")
        self.assertEqual(self.tab.read_text(),self.job)
        self.assertEqual(self.events.read_text().splitlines().count("schedule"),1)
        self.invoke("ntp",ACTION="unsync",stratum="16")
        self.assertFalse(marker.exists())
        self.status(False,pending=True,needs=True)
        (self.path/"off").write_text(json.dumps(dict(ok=True,enabled=False,manual_override=False,restore_pending=False,needs_tick=False)))
        (self.path/"done").touch()
        self.invoke("cell")
        self.assertEqual(self.events.read_text().splitlines().count("schedule"),2)
        self.assertEqual(self.tab.read_text(),self.job)
        self.invoke("ntp",ACTION="periodic",stratum="16")
        self.assertFalse(marker.exists())

    def test_rtc_hook_accepts_agreement_or_a_confirmed_forward_step(self):
        marker=self.runtime/"clock-trust.json"
        source=(ROOT/"firmware/pmif/clock.init").read_text().replace("/usr/libexec/rg-schedule",str(self.helper))
        source=source.replace("/tmp/rg500l-rtc-applied",str(self.path/"applied"))
        body=r'''
rg_clock_ready() { return 0; }
rg_clock_read() {
    if [ -e sampled ]; then echo 1800000001; else touch sampled; echo 1800000000; fi
}
sleep() { :; }
logger() { :; }
date() {
    case "$1:$2" in -u:+%s) echo "$SAMPLE_UTC";; -u:-s) echo "$3" > stepped;; *) return 1;; esac
}
rg_clock_compare "$CHECK_MODE"
'''
        for utc,mode,stamped,stepped in [(1800000000,"boot",True,False),(1800000020,"boot",False,False),
                                          (1799999980,"check",False,False),(1799999980,"boot",True,True)]:
            marker.unlink(missing_ok=True)
            (self.path/"sampled").unlink(missing_ok=True)
            (self.path/"stepped").unlink(missing_ok=True)
            subprocess.run(["sh","-ec",source+body],cwd=self.path,env=dict(os.environ,SAMPLE_UTC=str(utc),CHECK_MODE=mode),
                           capture_output=True,text=True,check=True,timeout=4)
            self.assertEqual(marker.exists(),stamped)
            self.assertEqual((self.path/"stepped").exists(),stepped)
            if stamped:
                self.assertEqual(json.loads(marker.read_text())["source"],"rtc")

    def test_cell_config_ntp_and_ready_use_frozen_rpc_entry(self):
        source_root = Path(os.environ.get("RG_RATE_CELL_ROOT", ROOT))
        sys.path.insert(0, str(source_root))
        try:
            from tests.test_cell_schedule import Schedule, TARGET as cell_target
        finally:
            sys.path.pop(0)
        cell = Schedule()
        cell.setUp()
        self.addCleanup(cell.doCleanups)
        cell.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        cell.clock("2030-01-06T23:55",100,trusted=False)
        self.assertEqual(cell.put()["phase"],"waiting_time")
        command = self.path / "mobile"
        command.write_text("#!/bin/sh\ncd " + shlex.quote(str(cell.cwd)) + "\nexport PATH=" +
                           shlex.quote(cell.m.env["PATH"]) + "\nexec " + shlex.join(map(str,cell.m.cmd)) + ' "$@"\n')
        source = self.helper.read_text().replace(str(self.runtime),str(cell.cwd))
        self.helper.write_text(source)
        self.invoke("cell")
        self.assertIn("rg-schedule cell",self.tab.read_text())
        self.assertEqual(cell.log(),[])
        self.invoke("ntp",ACTION="stratum",stratum="3",TZ="UTC")
        self.assertEqual(cell.status()["phase"],"active")
        self.assertEqual(cell.log(),["set_cells 1 1 620640 677"])
        self.invoke("ready",TZ="UTC")
        self.assertEqual(cell.log(),["set_cells 1 1 620640 677"])
        cell.radio([cell_target],flight=1)
        self.assertEqual(cell.put(enabled=False)["phase"],"restore_pending")
        self.invoke("cell",TZ="UTC")
        self.assertIn("rg-schedule cell",self.tab.read_text())
        cell.radio([cell_target])
        self.invoke("ready",TZ="UTC")
        self.assertEqual(cell.status()["phase"],"disabled")
        self.assertEqual(cell.log()[-1],"set_cells 2 0 1200 0 1 630000 19")
        self.assertEqual(self.tab.read_text(),self.job)

if __name__ == "__main__": unittest.main()
