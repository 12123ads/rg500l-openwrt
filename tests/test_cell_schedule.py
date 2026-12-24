"""Target ucode, libuci and fs with private clock, modem and radio transports."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import select
import shlex
import signal
import subprocess
import unittest

from tests import test_mobile

BOOT = "00000000-0000-4000-8000-000000000010"
GEN = "00000000-0000-4000-8000-000000000011"
BASE = [{"rat":"LTE","arfcn":1200,"pci":0},{"rat":"NR","arfcn":630000,"pci":19}]
TARGET = {"rat":"NR","arfcn":620640,"pci":677}
RULE = {"id":"r1",**TARGET,"days":[7],"all_day":False,"start":"23:50","end":"00:12"}


class Schedule(unittest.TestCase):
    def setUp(self):
        self.m = test_mobile.Mobile()
        self.m.setUp()
        self.addCleanup(self.m.doCleanups)
        self.cwd = self.m.cwd
        self.m.env["TZ"] = "UTC"
        self.m.script_radio_fixture()
        self.boot = BOOT
        self.floor = self.cwd/"image-floor"
        self.floor.touch()
        os.utime(self.floor,(1700000000,1700000000))
        self.radio()
        self.clock("2030-01-06T23:55",100)

    def radio(self, baseline=BASE, *, flight=0, rf=1):
        cfg = f"config mobile 'mobile'\n option rf '{rf}'\nconfig radio 'radio'\n option flight_mode '{flight}'\n"
        if baseline is not None:
            cfg += f" option accepted_cells '{json.dumps(baseline,separators=(',',':'))}'\n"
        (self.cwd/"rg500l").write_text(cfg)

    def clock(self, date, uptime, trusted=True):
        epoch=int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp())
        (self.cwd/"schedule-wall").write_text(str(epoch))
        (self.cwd/"schedule-uptime").write_text(str(uptime)+".00")
        (self.cwd/"schedule-boot").write_text(self.boot)
        trust=self.cwd/"clock-trust.json"
        if trusted:
            trust.write_text(json.dumps({"boot":self.boot,"source":"ntp"}))
        else:
            trust.unlink(missing_ok=True)

    def status(self):
        return self.m.call("cell_schedule")

    def put(self, rules=None, enabled=True, revision=None, confirm=True):
        if revision is None:
            revision=self.status()["revision"]
        return self.m.call("cell_schedule_set",revision=revision,enabled=enabled,
                           rules=[RULE] if rules is None else rules,confirm=confirm)

    def tick(self):
        return self.m.invoke("schedule")

    def lines(self, name):
        p=self.cwd/name
        return p.read_text().splitlines() if p.exists() else []

    def log(self):
        return self.lines("writes")

    def test_component_disabled_save_reaches_target(self):
        resources = test_mobile.ROOT / "firmware/packages/luci-app-rg500l/files/www/luci-static/resources"
        emitter = Path(__file__).with_name("cell_schedule_view.mjs")
        emitted = subprocess.check_output(["node", emitter, resources, "--emit-save"], text=True, timeout=5)
        prefix = "CELL_SCHEDULE_SET_ARGS "
        line, = [s for s in emitted.splitlines() if s.startswith(prefix)]
        revision, enabled, rules, confirm = json.loads(line[len(prefix):])
        (self.cwd / "rg_cell_schedule").write_text("config schedule 'main'\n option enabled '0'\n option revision '5'\n")
        result = self.m.call("cell_schedule_set", revision=revision, enabled=enabled, rules=rules, confirm=confirm)
        self.assertEqual((result["accepted"], result["revision"], result["phase"]), (True, 6, "disabled"))
        stored = self.status()
        self.assertEqual((stored["revision"], stored["enabled"], stored["rules"]), (6, False, rules))
        self.assertEqual((self.log(), self.lines("queries"), self.lines("rf-trace")), ([], [], []))

    def test_same_revision_admin_commit_survives_cell_save(self):
        self.assertTrue(self.put(enabled=False)["accepted"])
        cfg = self.cwd / "rg_cell_schedule"
        ledger = self.cwd / "etc/cell-schedule.json"
        before, events = ledger.read_bytes(), self.lines("config-events")
        sync = self.cwd / "bin/fsync"
        real = sync.read_text()
        uci = shlex.join(map(str, [*self.m.cmd[:5], test_mobile.TARGET / "sbin/uci",
                                  "-c", self.cwd, "-C", "", "-t", self.cwd / "delta"]))
        # Commit through the target CLI after the setter captured its input,
        # while its configuration checkpoint is being made durable.
        sync.write_text(f"""#!/bin/sh
set -e
case "$1" in
  */cell-schedule.json.new)
    if [ ! -f admin-committed ]; then
      {uci} set rg_cell_schedule.r1.pci=321
      {uci} commit rg_cell_schedule
      cp rg_cell_schedule admin-committed
    fi ;;
esac
""" + real)
        result = self.put(enabled=False, rules=[])
        self.assertEqual(result["error"], "stale")
        self.assertFalse(result.get("accepted"))
        self.assertEqual(cfg.read_bytes(), (self.cwd / "admin-committed").read_bytes())
        stored = self.status()
        self.assertEqual((stored["revision"], stored["rules"][0]["pci"], stored["phase"]), (1, 321, "disabled"))
        self.assertEqual(ledger.read_bytes(), before)
        self.assertEqual(self.lines("config-events"), events)
        self.assertEqual((self.log(), self.lines("queries"), self.lines("rf-trace")), ([], [], []))

    def test_cell_commit_failure_before_and_after_publication(self):
        self.assertTrue(self.put(enabled=False)["accepted"])
        cfg = self.cwd / "rg_cell_schedule"
        ledger = self.cwd / "etc/cell-schedule.json"
        old_cfg, old_state, events = cfg.read_bytes(), ledger.read_bytes(), self.lines("config-events")
        sync = self.cwd / "bin/fsync"
        real = sync.read_text()
        # Only fail fsync for the configuration candidate or its containing
        # directory. The separate ownership ledger continues to use real fsync.
        faults = {"candidate": '[ -f "$1" ] && grep -q "^config schedule " "$1"',
                  "directory": '[ "$1" -ef . ]'}
        for stage, condition in faults.items():
            with self.subTest(stage=stage):
                sync.write_text('#!/bin/sh\nif ' + condition + '; then exit 1; fi\n' + real)
                result = self.put(enabled=False, rules=[])
                self.assertEqual(result["error"], "save_failed")
                self.assertFalse(result.get("accepted"))
                stored = self.status()
                if stage == "candidate":
                    self.assertEqual((cfg.read_bytes(), ledger.read_bytes()), (old_cfg, old_state))
                    self.assertEqual((stored["revision"], stored["phase"]), (1, "disabled"))
                else:
                    self.assertEqual((stored["revision"], stored["rules"], stored["reason"]), (2, [], "config_unconfirmed"))
                self.assertEqual(self.lines("config-events"), events)
                self.assertEqual((self.log(), self.lines("queries"), self.lines("rf-trace")), ([], [], []))

    def test_default_trust_schema_overlap_and_cas(self):
        self.assertEqual(self.status()["phase"],"disabled")
        self.assertFalse(self.tick()["needs_tick"])
        self.assertFalse((self.cwd/"etc/cell-schedule.json").exists())
        (self.cwd/"etc").rmdir()  # First opt-in must durably create the ledger directory too.
        self.assertFalse(self.lines("queries"))
        self.clock("2030-01-06T23:55",100,False)
        self.assertEqual(self.put(confirm=False)["error"],"invalid")
        for change in ({"pci":1008},{"arfcn":0},{"days":[0]},{"days":[1,1]},
                       {"start":"7:00"},{"start":"00:12"},{"id":"main"}):
            self.assertEqual(self.put([RULE|change])["error"],"invalid")
        overlap=RULE|{"id":"r2","days":[1],"start":"00:00","end":"00:13"}
        self.assertEqual(self.put([RULE,overlap])["error"],"overlap")
        self.assertEqual(self.put([RULE,overlap|{"start":"00:12"}])["phase"],"waiting_time")
        self.assertEqual(self.put(revision=0)["error"],"stale")
        self.assertEqual(self.log(),[])
        self.assertEqual(self.status()["max_rules"],64)
        (self.cwd/"clock-trust.json").write_text(json.dumps({"boot":"wrong","source":"rtc"}))
        self.assertNotEqual(self.tick()["phase"],"active")
        self.assertFalse(self.lines("queries"))
        with (self.cwd/"at.lock").open("a") as l:
            fcntl.flock(l,fcntl.LOCK_EX)
            self.assertEqual(self.put()["error"],"busy")
        (self.cwd/"effective-uid").write_text("Uid:\t1000\t1000\t1000\t1000\n")
        r=subprocess.run(self.m.cmd+["schedule"],cwd=self.cwd,env=self.m.env,capture_output=True)
        self.assertEqual(r.returncode,2)

    def test_contiguous_windows_keep_the_accepted_list(self):
        def cross(at, uptime, rule, start_day, end):
            writes, controls, rf = self.log(), self.lines("queries"), self.lines("rf-trace")
            self.clock(at, uptime)
            result = self.tick()
            with self.subTest(rule=rule):
                self.assertEqual(result["phase"], "active")
                stored = self.status()
                end_epoch = int(datetime.fromisoformat(end).replace(tzinfo=timezone.utc).timestamp())
                self.assertEqual(stored["owned_window"], {"rule_id": rule, "start_day": start_day,
                                                          "end_epoch": end_epoch})
                self.assertEqual(stored["baseline"], BASE)
                self.assertEqual((self.log(), self.lines("queries"), self.lines("rf-trace")),
                                 (writes, controls, rf))

        daily = RULE | {"id": "daily", "days": list(range(1, 8)), "all_day": True, "start": "", "end": ""}
        self.assertEqual(self.put([daily])["phase"], "active")
        cross("2030-01-07T00:01", 460, "daily", "2030-01-07", "2030-01-08T00:00")
        writes, rf = self.log(), self.lines("rf-trace")
        self.clock("2029-09-01T00:00", 86799, False)
        self.assertEqual(self.tick()["phase"], "waiting_time")
        self.assertEqual((self.log(), self.lines("rf-trace")), (writes, rf))
        self.clock("2029-09-01T00:00", 86800, False)
        self.assertIsNone(self.tick()["owned_window"])
        self.assertEqual(self.log()[len(writes):], ["set_cells 2 0 1200 0 1 630000 19"])
        self.put([], enabled=False)

        following = RULE | {"id": "monday", "days": [1], "start": "00:12", "end": "00:20"}
        different = following | {"id": "later", "pci": 678, "start": "00:20", "end": "00:30"}
        self.clock("2030-01-13T23:55", 604900)
        self.assertEqual(self.put([RULE, following, different])["phase"], "active")
        # A trusted 15-second clock correction reaches the same adjacent window.
        cross("2030-01-14T00:12", 605905, "monday", "2030-01-14", "2030-01-14T00:20")
        self.clock("2030-01-14T00:20", 606385)
        self.assertEqual(self.tick()["phase"], "active")
        self.assertEqual(self.log()[-2:], ["set_cells 2 0 1200 0 1 630000 19", "set_cells 1 1 620640 678"])
        self.clock("2030-01-14T00:30", 606985)
        self.assertEqual(self.tick()["phase"], "idle")
        count = len(self.log())
        self.clock("2030-01-14T00:15", 607045)
        self.assertEqual(self.tick()["reason"], "window_already_ended")
        self.assertEqual(len(self.log()), count)

    def test_cross_midnight_restore_rollback_and_no_idle_at(self):
        self.assertEqual(self.put()["phase"],"active")
        self.assertEqual(self.log(),["set_cells 1 1 620640 677"])
        self.assertEqual(self.status()["baseline"],BASE)
        self.clock("2030-01-07T00:05",700)
        self.assertEqual(self.tick()["window"]["start_day"],"2030-01-06")
        reads=(self.lines("queries"),self.lines("rf-trace"))
        self.tick(); self.status()
        self.assertEqual((self.lines("queries"),self.lines("rf-trace")),reads)
        self.clock("2030-01-07T00:12",1120)
        self.tick()
        self.assertEqual(self.log(),["set_cells 1 1 620640 677","set_cells 2 0 1200 0 1 630000 19"])
        self.clock("2030-01-06T23:58",1200)
        self.assertEqual(self.tick()["reason"],"window_already_ended")
        self.assertEqual(len(self.log()),2)

    def test_unknown_baseline_and_independent_single_lock(self):
        self.radio(None)
        self.assertEqual(self.put()["phase"],"waiting_baseline")
        self.assertEqual(self.log(),[])
        self.assertFalse(self.lines("queries"))
        self.assertTrue(self.m.call("set_cells",cells=[],confirm=True)["ok"])
        self.assertTrue(self.status()["manual_override"])
        (self.cwd/"hw-controls").write_text(json.dumps({"single":{"enabled":True}}))
        self.assertEqual(self.put()["phase"],"single_lock")
        count=len(self.lines("queries"))
        self.tick()
        self.assertEqual(len(self.lines("queries")),count)
        self.assertTrue(self.m.call("lock",rat="NR",band=0,arfcn=0,pci=0,confirm=True)["ok"])
        (self.cwd/"hw-controls").write_text(json.dumps({"single":{"enabled":False}}))
        self.assertEqual(self.tick()["phase"],"active")
        self.assertEqual(self.status()["baseline"],[])
        r=self.m.call("lock",rat="NR",band=78,arfcn=630000,pci=42,confirm=True)
        self.assertTrue(r["ok"])
        self.assertEqual(self.log()[-2:], ["set_cells 0","lock 1 78 630000 42"])
        self.assertEqual(self.tick()["phase"],"manual")

    def test_manual_takeover_rearm_and_external_receipt(self):
        self.put()
        manual=[{"rat":"LTE","arfcn":1400,"pci":20}]
        self.assertTrue(self.m.call("set_cells",cells=manual,confirm=True)["ok"])
        self.assertEqual(self.log(),["set_cells 1 1 620640 677","set_cells 1 0 1400 20"])
        self.assertEqual(self.tick()["phase"],"manual")
        self.assertEqual(self.put()["phase"],"active")
        self.assertEqual(self.status()["baseline"],manual)
        self.radio([])
        self.assertEqual(self.status()["phase"],"needs_review")
        self.assertEqual(self.tick()["reason"],"ownership")
        self.assertEqual(len(self.log()),3)

    def test_flight_disable_then_owned_restore_without_dialing(self):
        self.put()
        self.radio([TARGET],flight=1)
        r=self.put(enabled=False)
        self.assertEqual(r["phase"],"restore_pending")
        self.assertTrue(self.status()["needs_tick"])
        before=(self.log(),self.lines("rf-trace"))
        self.tick()
        self.assertEqual((self.log(),self.lines("rf-trace")),before)
        self.radio([TARGET])
        (self.cwd/"deny-wan").touch()
        self.tick()
        self.assertEqual(self.log()[-1],"set_cells 2 0 1200 0 1 630000 19")
        self.assertFalse(self.status()["needs_tick"])
        self.assertEqual(self.lines("rf-trace").count("redial"),1)

    def test_reboot_rebuild_once_and_monotonic_return(self):
        self.put()
        self.boot=BOOT[:-1]+"2"
        (self.cwd/"modem.generation").write_text(GEN)
        self.clock("2030-01-06T23:57",20,False)
        self.assertEqual(self.tick()["phase"],"waiting_time")
        self.assertEqual(len(self.log()),1)
        self.clock("2030-01-06T23:57",25)
        self.assertEqual(self.tick()["phase"],"active")
        self.tick()
        self.assertEqual(len(self.log()),2)
        self.clock("2029-09-01T00:00",924,False)
        self.tick()
        self.assertEqual(len(self.log()),2)
        self.clock("2029-09-01T00:00",925,False)
        self.tick()
        self.assertEqual(self.log()[-1],"set_cells 2 0 1200 0 1 630000 19")
        self.assertEqual(len(self.log()),3)

    def test_unconfirmed_reselect_retains_baseline_until_manual_confirmation(self):
        (self.cwd/"off-error").touch()
        result=self.put()
        self.assertTrue(result["accepted"])
        self.assertEqual(result["phase"],"needs_review")
        self.assertEqual(self.status()["baseline"],BASE)
        (self.cwd/"off-error").unlink()
        (self.cwd/"modem.generation").write_text(GEN)
        self.clock("2030-01-07T01:00",4000)
        self.tick(); self.tick()
        self.assertEqual(len(self.log()),1)
        self.assertEqual(self.put()["error"],"needs_review")
        self.assertTrue(self.m.call("set_cells",cells=[],confirm=True)["ok"])
        self.assertEqual(self.status()["phase"],"manual")

    def test_draft_arriving_after_submission_preserves_baseline_and_blocks_replay(self):
        hook=self.cwd/"on-radio-write"
        tool=test_mobile.TARGET
        hook.write_text(f'''#!/bin/sh
exec qemu-aarch64 -L "{tool}" -E "LD_LIBRARY_PATH={tool}/usr/lib:{tool}/lib" "{tool}/sbin/uci" -c "$PWD" -C '' -t "$PWD/delta" set rg500l.mobile.send=0
''')
        hook.chmod(0o700)
        r=self.put()
        self.assertEqual((r["accepted"], r["phase"], r["reason"]),(True,"needs_review","config_pending"))
        self.assertEqual(self.status()["baseline"],BASE)
        self.assertNotIn("option send", (self.cwd/"rg500l").read_text())
        self.assertEqual(self.m.uci("get","rg500l.mobile.send"),"0")
        self.m.uci("revert","rg500l")
        hook.unlink()
        self.tick()
        self.assertEqual(len(self.log()),1)

    def test_interrupted_native_dispatch_never_replays(self):
        self.clock("2030-01-06T23:54",80,False)
        self.put()
        self.clock("2030-01-06T23:55",100)
        started=self.cwd/"dispatch-start"; finish=self.cwd/"dispatch-finish"
        os.mkfifo(started); os.mkfifo(finish)
        fd=os.open(started,os.O_RDWR|os.O_NONBLOCK)
        proc=subprocess.Popen(self.m.cmd+["schedule"],cwd=self.cwd,env=self.m.env,start_new_session=True,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            self.assertTrue(select.select([fd],[],[],4)[0])
            ledger=json.loads((self.cwd/"etc/cell-schedule.json").read_text())
            self.assertEqual((ledger["owner"]["stage"],ledger["owner"]["baseline"]),("dispatching",BASE))
        finally:
            os.killpg(proc.pid,signal.SIGKILL); proc.wait(timeout=4); os.close(fd)
            started.unlink(); finish.unlink()
        self.assertEqual(self.tick()["phase"],"needs_review")
        self.assertEqual(len(self.log()),1)

    def test_disable_during_new_boot_waits_for_trusted_original_window(self):
        self.put()
        self.boot=BOOT[:-1]+"3"
        (self.cwd/"modem.generation").write_text(GEN)
        self.clock("2030-01-07T01:00",10,False)
        r=self.put(enabled=False)
        self.assertEqual((r["phase"],r["reason"]),("restore_pending","time_untrusted"))
        self.assertEqual(len(self.log()),1)
        self.clock("2030-01-07T01:00",20)
        self.tick()
        self.assertEqual(self.log()[-1],"set_cells 2 0 1200 0 1 630000 19")
        self.assertEqual(self.tick()["phase"],"disabled")

    def test_expired_reboot_restores_only_the_authorized_receipt(self):
        self.put()
        self.boot=BOOT[:-1]+"3"
        (self.cwd/"modem.generation").write_text(GEN)
        self.clock("2030-01-07T01:00",10,False)
        self.tick()
        self.assertEqual(len(self.log()),1)
        self.clock("2030-01-07T01:00",20)
        self.tick()
        self.assertEqual(self.log()[-1],"set_cells 2 0 1200 0 1 630000 19")
        self.tick()
        self.assertEqual(len(self.log()),2)

    def test_external_revision_and_save_failure_never_authorize_writes(self):
        self.put()
        p=self.cwd/"rg_cell_schedule"
        p.write_text(p.read_text().replace("option revision '1'","option revision '8'"))
        self.clock("2030-01-07T01:00",4000)
        self.assertEqual(self.tick()["phase"],"needs_review")
        self.assertEqual(len(self.log()),1)
        self.assertFalse(self.m.call("lock",rat="NR",band=78,arfcn=630000,pci=42,confirm=True)["ok"])
        self.assertEqual(len(self.log()),1)

    def test_state_write_failure_before_first_dispatch(self):
        self.clock("2030-01-06T23:55",100,False)
        self.put()
        self.clock("2030-01-06T23:55",110)
        sync=self.cwd/"bin/fsync"
        real=sync.read_text()
        sync.write_text("#!/bin/sh\nexit 1\n")
        try:
            r=subprocess.run(self.m.cmd+["schedule"],cwd=self.cwd,env=self.m.env,
                             capture_output=True,text=True,timeout=3)
            self.assertNotEqual(r.returncode,0)
            self.assertEqual(json.loads(r.stdout)["error"],"save_failed")
            self.assertEqual(self.log(),[])
        finally:
            sync.write_text(real)
        self.assertEqual(self.status()["phase"],"needs_review")
        self.tick()
        self.assertEqual(self.log(),[])

    def test_dst_fold_once_and_missing_minute_at_transition(self):
        self.m.env["TZ"]="EST5EDT,M3.2.0/2,M11.1.0/2"
        stamp=lambda s:int(datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp())
        a,b,c=map(stamp,["2024-11-03T05:40","2024-11-03T06:40","2024-03-10T06:55"])
        script=f"""import {{windowAt}} from 'rg500l.window';
let w={{days:[7],all_day:false,start:'01:30',end:'01:45'}};
let clock={{trusted:true,uptime:10}};
print(sprintf('%J',[windowAt(w,{{...clock,wall:{a}}}),windowAt(w,{{...clock,wall:{b}}}),
windowAt({{...w,start:'01:00',end:'02:30'}},{{...clock,wall:{c}}})]));"""
        first, repeated, skipped=json.loads(self.m.ucode(script))
        self.assertEqual(first["end_uptime"],310)
        self.assertIsNone(repeated)
        self.assertEqual(skipped["end_uptime"],310)

    def test_shared_calendar_all_week_and_adjacent_boundaries(self):
        script="""import {validWindow,windowAt,overlap} from 'rg500l.window';
let a={days:[7],all_day:false,start:'23:50',end:'00:12'};
let b={days:[1],all_day:false,start:'00:12',end:'00:15'};
let every={days:[1,2,3,4,5,6,7],all_day:true,start:'',end:''};
print(sprintf('%J',[validWindow(every),windowAt(every,{trusted:false}),windowAt(a,{trusted:false}),
overlap(a,b),overlap(a,{...b,start:'00:11'}),validWindow({...a,start:'00:12'})]));"""
        self.assertEqual(json.loads(self.m.ucode(script)),[True,{"start_day":None,"end_epoch":None,"end_uptime":None},
                         None,False,True,False])
