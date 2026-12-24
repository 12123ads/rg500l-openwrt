"""Quota policy with the target ucode/UCI, real history arithmetic and a private bus."""
import concurrent.futures
import datetime
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "firmware/packages/rg500l-modem/files"
QUOTA = FILES / "usr/libexec/rg500l/quota"
AWK = FILES / "usr/libexec/rg500l/history.awk"
TARGET = ROOT / "work/firmware/openwrt/build_dir/target-aarch64_cortex-a53_musl/root-mediatek"
BOOT = "12345678-1234-1234-1234-000000000001"

# No connection to the host bus. The WAN models admin intent and async teardown.
# The SMS transport accepts the mobile object's public operation contract only.
BUS = """
import * as fs from 'fs';
function load(path) { return json(fs.readfile(path)); }
function record(s) { let f=fs.open('events','a'); f.write(s+'\\n'); f.close(); }
export function connect() { return { error:() => null, call:(object, method, args) => {
    if (type(object) == 'int') {
        if (object != int(trim(fs.readfile('object-id')),16)) return null;
        let w=load('wan');
        if (method=='status') return fs.access('no-bus') ? null : w;
        if (method!='notify_proto') die('unexpected WAN method');
        record('net ' + args.action + ' ' + args.available);
        if (fs.access('fail-net')) return null;
        if (args.action!=5) die('unexpected netifd action');
        w.available=args.available;
        w.up=args.available ? w.autostart : !!fs.access('keep-up');
        w.pending=false;
        if (!fs.access('stuck-link')) fs.writefile('sys/ccmni1/flags',w.up ? '0x81' : '0x80');
        fs.writefile('wan', sprintf('%J', w));
        return {};
    }
    if (object!='rg500l.mobile') die('unexpected object');
    if (fs.access('actual-mobile')) {
        let path='sms-request';
        fs.writefile(path, sprintf('%J\\n',args));
        let f=fs.popen('./actual-mobile call '+method+' < '+path, 'r');
        let r=f.read('all'); if (f.close()!==0) return null;
        record(method); return json(r);
    }
    if (method=='send_generation') {
        record('generation');
        return fs.access('no-generation') ? null : { ok:true, generation:37, boot:'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', records:0, active:0, full:false };
    }
    let ops=load('ops'), id=args.operation;
    if (!match(id ?? '', /^g37-a{32}-[0-9a-f]{16}$/)) die('invalid SMS operation');
    if (method=='send') {
        record('send '+id);
        if (!args.confirm || !match(args.number, /^\\+[0-9]{3,15}$/) || !length(args.text)) die('invalid SMS');
        if (fs.access('reject-send')) return { ok:false, error:trim(fs.readfile('reject-send')) || 'busy' };
        ops[id]=fs.access('sms-unknown') ? 'unknown' : 'queued';
        fs.writefile('ops',sprintf('%J',ops));
        if (fs.access('lose-response')) return null;
    } else if (method=='send_status') record('query '+id);
    else die('unexpected SMS method');
    return ops[id] ? {ok:true,operation:id,status:ops[id],parts:1,results:ops[id]=='done' ? ['accepted'] : []} : {ok:false,error:'not_found'};
} }; }
"""


class Quota(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="quota-", dir=ROOT / "work")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ("etc", "config", "run", "delta", "bin"):
            (self.root / name).mkdir(mode=0o700)
        source = QUOTA.read_text().replace("from 'ubus'", "from './bus.uc'")
        for old, new in (("cursor()", "cursor('config','delta','')"),
                         ("/etc/rgquota", "etc/rgquota"), ("/etc/config/rg500l", str(self.root/"config/rg500l")),
                         ("/etc/config/network", str(self.root/"config/network")),
                         ("parent = '/etc'", "parent = 'etc'"),
                         ("/etc/rgstats", "etc/rgstats"), ("/tmp/rg-history", "run"),
                         ("/usr/libexec/rg500l/history.awk", str(AWK)),
                         ("/proc/uptime", "uptime"), ("/proc/sys/kernel/random/boot_id", "boot"),
                         ("/sys/class/net/", "sys/"), ("/tmp/rg500l/wan", "wan-stage"),
                         ("localtime()", "localtime(int(fs.readfile('epoch')))")):
            source = source.replace(old, new)
        (self.root / "quota").write_text(source)
        (self.root / "bus.uc").write_text(BUS)
        # Run the firmware's actual awk and fsync applets, with fault injection
        # on the private test filesystem before fsync is dispatched.
        self.script("bin/fsync", f'''#!/bin/sh
[ ! -e fail-sync ] && {{ [ "$1" != etc ] || [ ! -e fail-dir-sync ]; }} || exit 1
exec qemu-aarch64 -L "{TARGET}" "{TARGET}/bin/busybox" fsync "$@"
''')
        self.script("bin/awk", f'''#!/bin/sh
exec qemu-aarch64 -L "{TARGET}" "{TARGET}/bin/busybox" awk "$@"
''')
        self.script("bin/uci", f'''#!/bin/sh
exec qemu-aarch64 -L "{TARGET}" -E "LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib" "{TARGET}/sbin/uci" -c config -C '' -t delta "$@"
''')
        self.script("bin/ubus", """#!/bin/sh
[ "$*" = '-t 3 -v list network.interface.wan' ] || exit 99
printf "'network.interface.wan' @%s\\n" "$(cat object-id)"
""")
        self.put("object-id", "fe12ab45")
        self.env = dict(os.environ, PATH=f"{self.root}/bin:{os.environ['PATH']}", TZ="UTC")
        self.cmd = ["qemu-aarch64", "-L", str(TARGET), "-E",
                    f"LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib",
                    str(TARGET / "usr/bin/ucode"), "-L", str(TARGET / "usr/lib/ucode/*.so"), "quota"]
        self.options = {"enabled":"1", "mode":"monthly", "bytes":"100", "warn_bytes":"80",
                        "pause":"0", "alert":"0", "alert_number":"+12025550123", "alert_lang":"zh"}
        self.billing = 1
        self.mobile_send = True
        self.flight = None
        self.configure()
        (self.root/"sys/ccmni1").mkdir(parents=True)
        self.put("sys/ccmni1/ifindex","8")
        self.network()
        self.put("boot", BOOT)
        self.put("events", "")
        self.put("ops", "{}")
        self.day = "2028-02-27"
        self.now = 120
        self.meter(0)

    def put(self, name, value):
        (self.root / name).write_text(value)

    def script(self, name, source):
        self.put(name, source)
        (self.root / name).chmod(0o700)

    def configure(self, **options):
        self.options.update(options)
        cfg = ("config mobile 'mobile'\n\toption send '%s'\nconfig stats 'stats'\n\toption billing_day '%s'\n"
               % (int(self.mobile_send), self.billing))
        cfg += "config quota 'quota'\n" + "".join(
            f"\toption {key} '{value}'\n" for key, value in self.options.items())
        if self.flight is not None:
            cfg += f"config radio 'radio'\n\toption flight_mode '{int(self.flight)}'\n"
        self.put("config/rg500l", cfg)

    def network(self, *, auto=True, **runtime):
        self.put("config/network",
                 f"config interface 'wan'\n option proto 'rg500l'\n option auto '{int(auto)}'\n")
        w = {"proto":"rg500l", "available":True, "up":True, "pending":False, "autostart":auto,
             "l3_device":"ccmni1"} | runtime
        self.put("wan", json.dumps(w))
        self.put("sys/ccmni1/flags","0x81" if w["up"] else "0x80")

    def meter(self, total, *, today=None, day=None, now=None, days=None):
        self.now = now if now is not None else self.now + 30
        self.day = day or self.day
        if days is None:
            days = {self.day: today if today is not None else total}
        measured = max(days)
        today = days[measured]
        entries = " ".join(f"{d}:{n}:0" for d,n in days.items())
        self.put("run/state", f"{total} 0 {self.now} - - - - - 1 {measured} {today} 0 "
                 f"{measured[:7]} {today} 0 {entries}\n{{}}\n")
        self.put("uptime", f"{self.now}.00")
        midnight = datetime.datetime.fromisoformat(self.day).replace(tzinfo=datetime.timezone.utc)
        self.put("epoch", str(int(midnight.timestamp())))

    def invoke(self, *args, body=None, check=True):
        return subprocess.run(self.cmd + list(args), cwd=self.root, env=self.env,
                              input=json.dumps(body or {}) + "\n", text=True, capture_output=True,
                              check=check, timeout=5)

    def result(self, *args, body=None):
        p = self.invoke(*args, body=body)
        self.assertFalse(p.stderr, p.stderr)
        return json.loads(p.stdout)

    def sample(self, stop=False):
        return self.result("sample", self.day, str(self.now), str(int(stop)))

    def api(self, action, snapshot, **kwargs):
        revision = self.result("quota").get("revision", snapshot.get("revision",0))
        return self.result("quota_" + action, body=dict(mode=snapshot["mode"],
                           period=snapshot["period"], revision=revision, confirm=True) | kwargs)

    def events(self, prefix):
        return [line for line in (self.root / "events").read_text().splitlines() if line.startswith(prefix)]

    def test_disabled_and_migration(self):
        self.configure(enabled="0")
        self.assertFalse(self.sample()["enabled"])
        self.assertEqual(self.result("quota")["network"], "open")
        self.assertEqual(self.events(""), [])
        self.assertEqual(list((self.root / "etc").iterdir()), [])
        self.assertEqual([f.name for f in (self.root / "run").iterdir()], ["state"])
        migrate = FILES / "etc/uci-defaults/99-rg500l-quota"
        self.configure(enabled="1", bytes="34567")
        config = self.root / "config/rg500l"
        original = config.read_bytes()
        subprocess.run([migrate], env=self.env, cwd=self.root, check=True)
        self.assertEqual(config.read_bytes(), original)
        config.write_text("config mobile 'mobile'\n option send '0'\n")
        self.assertFalse(self.sample()["enabled"])
        subprocess.run([migrate], env=self.env, cwd=self.root, check=True)
        for item, expected in (("mobile.send","0"), ("quota","quota"), ("quota.enabled","0")):
            p = subprocess.check_output(["uci","-q","get","rg500l."+item], cwd=self.root, env=self.env)
            self.assertEqual(p.strip().decode(), expected)

    def test_quota_and_wan_gates_ignore_saved_uci_drafts(self):
        def uci(*args):
            return subprocess.check_output(["uci", "-q", *args], cwd=self.root, env=self.env, text=True).strip()

        self.configure(enabled="0", pause="0")
        uci("set", "rg500l.quota.enabled=1")
        uci("set", "rg500l.quota.pause=1")
        self.assertEqual(uci("get", "rg500l.quota.pause"), "1")
        self.assertEqual(self.invoke("dial").returncode, 0)
        self.assertFalse(self.sample()["enabled"])
        self.assertEqual(self.events("net"), [])
        uci("commit", "rg500l")
        self.assertIn("option enabled '1'", (self.root/"config/rg500l").read_text())
        self.assertEqual(self.invoke("dial",check=False).stdout.strip(),"RG_QUOTA_WAIT")
        self.flight = True
        self.configure(enabled="1", pause="1")
        uci("set", "rg500l.radio.flight_mode=0")
        uci("set", "network.wan.proto=dhcp")
        self.assertEqual(uci("get", "network.wan.proto"), "dhcp")
        self.assertEqual(self.invoke("dial",check=False).stdout.strip(),"RG_FLIGHT_HOLD")
        self.assertEqual(self.result("reconcile")["network"],"paused")
        uci("commit", "rg500l")
        self.meter(5)
        self.assertEqual(self.sample()["network"],"open")
        self.assertTrue(json.loads((self.root/"wan").read_text())["available"])
        self.assertEqual(uci("get","network.wan.proto"),"dhcp")
        uci("commit", "network")
        self.meter(120)
        self.assertEqual(self.sample()["network"],"other_proto")
        self.assertEqual(len(self.events("net")),2)

    def test_cutoff_waits_for_first_matching_meter_without_dial_side_effects(self):
        self.configure(enabled="0", pause="1")
        self.assertEqual(self.invoke("dial").returncode, 0)
        self.configure(enabled="1", pause="0")
        self.assertEqual(self.invoke("dial").returncode, 0)
        self.configure(pause="1")
        (self.root/"run/state").unlink()
        d = self.invoke("dial", check=False)
        self.assertEqual((d.returncode, d.stdout.strip()), (1, "RG_QUOTA_WAIT"))
        self.assertEqual(self.result("quota")["gate"], "hold")
        self.assertEqual(self.events(""), [])
        self.assertFalse((self.root/"etc/rgquota").exists())
        self.assertEqual(self.sample()["network"], "pending_meter")
        self.assertEqual(self.invoke("dial", check=False).stdout.strip(), "RG_QUOTA_WAIT")
        self.meter(60)
        r = self.sample()
        self.assertEqual((r["gate"], r["used"], r["remaining"]), ("open", "60", "40"))
        self.assertEqual(self.invoke("dial").returncode, 0)
        # A retained open decision for a different allowance cannot authorize dialing.
        self.configure(bytes="50", warn_bytes="0")
        self.assertEqual(self.invoke("dial", check=False).stdout.strip(), "RG_QUOTA_WAIT")
        self.assertEqual(self.sample()["network"], "paused")
        self.assertEqual(self.invoke("dial", check=False).stdout.strip(), "RG_QUOTA_HOLD")

    def test_rpc_dispatch_reload_and_disabled_reboot(self):
        import shlex
        self.script("entry", "#!/bin/sh\nexec " + shlex.join(self.cmd) + ' "$@"\n')
        rpc = FILES / "usr/libexec/rpcd/rgstats"
        self.script("rpc", rpc.read_text().replace("/usr/libexec/rg500l/quota", "./entry"))
        init = (FILES/"etc/init.d/rg-history").read_text().replace("/usr/libexec/rg500l/quota","./entry")
        self.configure(mode="once",pause="1")
        subprocess.run(["sh","-c",init+"\nreload_service\n"],cwd=self.root,env=self.env,check=True)
        def public(method, args):
            p = subprocess.run(["./rpc","call",method],cwd=self.root,env=self.env,check=True,
                               input=json.dumps(args)+"\n",text=True,capture_output=True)
            self.assertFalse(p.stderr,p.stderr)
            return json.loads(p.stdout)
        r = public("quota",{})
        self.assertEqual((r["used"],r["network"]),("0","open"))
        r = public("quota_calibrate",{"mode":r["mode"],"period":r["period"],"revision":r["revision"],
                                       "used":"102","confirm":True})
        self.assertEqual(r["network"],"paused")
        self.configure(enabled="0")
        self.assertEqual(self.sample()["network"],"open")
        before = (self.root/"etc/rgquota").read_bytes()
        self.put("boot", BOOT[:-1]+"2")
        self.meter(400,now=60)
        self.assertFalse(self.sample()["enabled"])
        self.assertEqual(before,(self.root/"etc/rgquota").read_bytes())

    def test_decimal_calibration_and_stale_confirmation(self):
        base = 2**60 + 7
        self.configure(bytes=str(base+23), warn_bytes=str(base+5))
        self.meter(base+4)
        r = self.sample()
        self.assertEqual((r["used"],r["remaining"],r["warning"]), (str(base+4),"19",False))
        self.meter(base+5)
        self.assertTrue(self.sample()["warning"])
        raw = (self.root / "run/state").read_bytes()
        self.assertEqual(self.api("calibrate",r,used=str(base+22))["remaining"], "1")
        self.assertEqual((self.root / "run/state").read_bytes(), raw)
        self.meter(base+6)
        over = self.sample()
        self.assertEqual((over["used"],over["over"],over["network"]), (str(base+23),True,"open"))
        self.assertEqual(self.api("calibrate",r,used="1",period="2027-01-01")["error"], "stale")
        self.assertEqual(self.api("calibrate",r,used="1",revision=r["revision"])["error"], "stale")
        self.assertEqual(self.api("resume",r,confirm=False)["error"], "confirm")
        self.assertEqual(self.api("calibrate",r,used="1e4")["error"], "invalid")

    def test_month_end_clock_reversal_and_once(self):
        self.billing = 31
        self.configure(pause="1")
        self.meter(101, day="2028-02-28")
        r = self.sample()
        self.assertEqual((r["period"],r["network"]), ("2028-01-31","paused"))
        self.meter(104, day="2028-02-29", days={"2028-02-28":101, "2028-02-29":3})
        r = self.sample()
        self.assertEqual((r["period"],r["used"],r["network"]), ("2028-02-29","3","open"))
        self.meter(205, day="2028-02-27", days={"2028-02-29":104})
        r = self.sample()
        self.assertEqual((r["period"],r["clock"],r["network"]), ("2028-02-29","backward","paused"))
        self.meter(205, day="1970-01-01")
        self.assertEqual(self.sample()["gate"], "hold")
        self.configure(mode="once")
        self.meter(210, day="2028-03-31")
        once = self.sample()
        self.assertEqual((once["period"],once["used"],once["network"]), ("once","0","open"))
        self.meter(317, day="2028-04-30", today=2)
        self.assertEqual(self.sample()["used"], "107")
        self.assertEqual(self.api("resume",once)["network"], "open")
        self.assertTrue(self.sample()["exempt"])
        self.assertFalse(self.api("calibrate",once,used="1")["exempt"])

    def test_independent_checkpoint_and_rebase(self):
        self.configure(mode="once", bytes="2000", warn_bytes="1000")
        self.meter(5000, now=100)
        self.assertEqual(self.sample()["used"], "0")
        ledger = self.root / "etc/rgquota"
        first = ledger.read_bytes()
        self.meter(5200, now=900)
        self.assertEqual(self.sample()["used"], "200")
        self.assertEqual(ledger.read_bytes(), first)
        self.meter(5300, now=1001)
        self.assertEqual(self.sample()["used"], "300")
        self.assertEqual(json.loads(ledger.read_text())["once"]["used"], "300")
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        # Abrupt boot: older six-hour history restored to 4000, plus 19
        # bytes already seen in this boot before the first quota evaluation.
        self.put("etc/rgstats", "4000 0\n")
        self.put("boot", BOOT[:-1]+"2")
        self.meter(4019, now=60)
        r = self.sample()
        self.assertEqual((r["used"], r["gap"]), ("319","counter"))
        self.assertEqual((r["gate"], r["remaining"], r["over"]), ("open", None, None))
        self.assertEqual(self.events("net"), [])
        self.meter(4020, now=90)
        self.assertEqual(self.sample()["used"], "320")
        self.assertEqual(self.api("calibrate",r,used="320")["gap"], "none")
        self.meter(4025, now=120)
        self.sample(stop=True)
        self.put("etc/rgstats","4025 0\n")
        self.put("boot",BOOT[:-1]+"3")
        self.meter(4028, now=40)
        r = self.sample()
        self.assertEqual((r["used"],r["gap"]), ("328","none"))
        # An unclean boot may lose a sampling/checkpoint interval even when
        # the two saved counters happen to be equal.
        self.put("etc/rgstats", "4028 0\n")
        self.put("boot",BOOT[:-1]+"4")
        self.meter(4028, now=30)
        self.assertEqual(self.sample()["gap"], "reboot")

    def test_unclean_reboot_holds_until_calibration_without_quota_sms(self):
        self.configure(pause="1", alert="1")
        self.meter(15)
        self.sample()
        self.put("etc/rgstats", "15 0\n")
        self.put("boot", BOOT[:-1]+"2")
        self.meter(17, now=60)
        self.assertEqual(self.invoke("dial", check=False).stdout.strip(), "RG_QUOTA_WAIT")
        r = self.sample()
        self.assertEqual((r["gap"], r["used"], r["remaining"], r["over"], r["network"]),
                         ("reboot", "17", None, None, "paused"))
        self.assertEqual(self.invoke("dial", check=False).stdout.strip(), "RG_QUOTA_GAP")
        self.meter(120)
        self.assertEqual(self.sample()["gate"], "hold")
        self.assertEqual(self.events("send"), [])
        r = self.api("calibrate", r, used="40")
        self.assertEqual((r["gap"], r["remaining"], r["network"]), ("none", "60", "open"))
        self.assertEqual(self.events("send"), [])

    def test_counter_gap_exemption_and_month_rollover(self):
        self.configure(pause="1", alert="1")
        self.meter(30)
        self.sample()
        self.meter(4)
        r = self.sample()
        self.assertEqual((r["gap"], r["gate"], r["network"], r["over"]), ("counter", "hold", "paused", None))
        self.assertEqual(self.events("send"), [])
        r = self.api("resume", r)
        self.assertEqual((r["exempt"], r["gap"], r["gate"], r["remaining"]), (True, "counter", "open", None))
        self.assertEqual(self.invoke("dial").returncode, 0)
        self.meter(150)
        self.assertEqual(self.sample()["limit_notice"], "")
        self.assertEqual(self.events("send"), [])
        # A second gap after calibration is held independently of the old exemption.
        self.api("calibrate", r, used="10")
        self.meter(2)
        self.assertEqual(self.sample()["network"], "paused")
        self.put("boot", BOOT[:-1]+"2")
        self.meter(19, today=3, day="2028-03-01", now=45)
        r = self.sample()
        self.assertEqual((r["period"], r["gap"], r["remaining"], r["gate"]),
                         ("2028-03-01", "none", "97", "open"))
        self.assertEqual(self.invoke("dial").returncode, 0)

    def test_resume_restores_manual_ifup_with_boot_auto_off(self):
        self.configure(pause="1")
        self.network(auto=False, autostart=True)
        config = (self.root / "config/network").read_bytes()
        self.meter(100)
        r = self.sample()
        self.assertEqual((r["gate"], r["network"]), ("hold", "paused"))
        self.sample()
        self.assertEqual(self.invoke("dial", check=False).returncode, 1)
        self.assertEqual(self.api("resume", r)["network"], "open")
        w = json.loads((self.root / "wan").read_text())
        self.assertEqual((w["available"], w["up"], w["autostart"]), (True, True, True))
        self.assertEqual(self.invoke("dial").returncode, 0)
        self.assertEqual(self.sample()["network"], "open")
        self.assertEqual(self.events("net"), ["net 5 false", "net 5 true"])
        self.assertEqual((self.root / "config/network").read_bytes(), config)

    def test_resume_keeps_prior_ifdown_when_boot_auto_off(self):
        self.configure(pause="1")
        self.network(auto=False, autostart=False, up=False)
        config = (self.root / "config/network").read_bytes()
        self.meter(100)
        r = self.sample()
        self.assertEqual((r["gate"], r["network"]), ("hold", "armed"))
        self.assertEqual(self.api("resume", r)["network"], "open")
        w = json.loads((self.root / "wan").read_text())
        self.assertEqual((w["available"], w["up"], w["autostart"]), (True, False, False))
        self.assertEqual(self.events("net"), [])
        self.assertEqual((self.root / "config/network").read_bytes(), config)

    def test_foreign_and_reconfigured_interfaces(self):
        self.configure(pause="1")
        self.network(available=False,up=False)
        self.meter(120)
        r = self.sample()
        self.assertEqual(r["network"], "external")
        self.api("resume",r)
        self.assertEqual(self.events("net"), [])
        self.network()
        self.api("calibrate",r,used="121")
        self.assertEqual(len(self.events("net")), 1)
        self.network(proto="dhcp",up=False,available=False)
        self.configure(enabled="0")
        self.sample()
        self.assertEqual(len(self.events("net")), 1)
        self.assertFalse(json.loads((self.root/"wan").read_text())["available"])

    def test_net_and_storage_failures(self):
        self.configure(pause="1",alert="1")
        self.meter(120)
        self.put("fail-sync","")
        self.assertEqual(self.sample()["error"], "storage")
        self.assertEqual(self.events(""), [])
        self.assertFalse((self.root/"etc/rgquota").exists())
        (self.root/"fail-sync").unlink()
        self.put("fail-net","")
        r = self.sample()
        self.assertEqual((r["network"],r["ok"]), ("pause_failed",False))
        self.sample()
        self.assertEqual(len(self.events("net")), 1)
        (self.root/"fail-net").unlink()
        self.assertEqual(self.api("retry",r)["network"], "paused")
        self.put("fail-net","")
        self.assertEqual(self.api("resume",r)["network"], "release_failed")
        self.sample()
        self.assertEqual(len(self.events("net")), 3)
        (self.root/"fail-net").unlink()
        self.assertEqual(self.api("retry",r)["network"], "open")
        self.assertEqual(len(self.events("net")), 4)
        self.put("etc/rgquota", '{"gate":"open"}\n')
        self.assertEqual(self.invoke("dial",check=False).returncode, 1)
        self.assertEqual(self.sample()["error"], "state")
        self.assertEqual(len(self.events("net")), 4)

    def test_flight_and_quota_never_release_each_other(self):
        self.configure(enabled="0")
        (self.root/"run/state").unlink()
        self.assertEqual(self.result("reconcile")["network"], "open")
        self.assertEqual(self.events("net"),[])
        self.flight = True
        self.configure()
        d = self.invoke("dial",check=False)
        self.assertEqual((d.returncode,d.stdout.strip()), (2,"RG_FLIGHT_HOLD"))
        r = self.result("reconcile")
        self.assertEqual((r["quota_gate"],r["flight_mode"],r["gate"],r["network"]),
                         ("open",1,"hold","paused"))
        self.assertEqual(len(self.events("net")),1)
        self.configure(enabled="1",pause="1")
        self.meter(110)
        r = self.sample()
        self.assertEqual((r["quota_gate"],r["gate"],r["network"]), ("hold","hold","paused"))
        self.flight = False
        self.configure()
        self.assertEqual(self.result("reconcile")["network"],"paused")
        self.assertEqual(self.invoke("dial",check=False).stdout.strip(),"RG_QUOTA_HOLD")
        self.flight = True
        self.configure()
        r = self.api("resume",r)
        self.assertEqual((r["quota_gate"],r["gate"],r["network"]), ("open","hold","paused"))
        self.assertEqual(len(self.events("net")),1)
        self.flight = False
        self.configure()
        self.assertEqual(self.result("reconcile")["network"],"open")
        self.assertEqual(self.invoke("dial").returncode,0)
        self.assertEqual(len(self.events("net")),2)

    def test_reconcile_checks_changed_cutoff_before_radio_release(self):
        self.flight = True
        self.configure(enabled="0")
        self.assertEqual(self.result("reconcile")["network"], "paused")
        self.flight = False
        self.configure(enabled="1", pause="1", alert="1")
        self.meter(130)
        r = self.result("reconcile")
        self.assertEqual((r["quota_gate"],r["network"]), ("hold","paused"))
        self.assertEqual(len(self.events("net")),1)
        self.assertEqual(self.events("send"),[])  # data admission never submits SMS
        self.sample()
        self.assertEqual(len(self.events("send")),2)

    def test_radio_checkpoint_keeps_unsaved_high_water(self):
        self.configure(mode="once")
        self.meter(100)
        self.sample()
        self.meter(190)
        self.assertEqual(self.sample()["used"],"90")
        self.flight = True
        self.configure()
        self.assertEqual(self.result("reconcile")["network"],"paused")
        self.meter(110)
        self.assertEqual(self.sample()["used"],"90")
        self.meter(113)
        self.assertEqual(self.sample()["used"],"93")

    def test_unverified_release_waits_for_meter_even_after_reboot(self):
        self.flight = True
        self.configure(enabled="0")
        self.assertEqual(self.result("reconcile")["network"],"paused")
        self.flight = False
        self.configure(enabled="1", pause="1")
        (self.root/"run/state").unlink()
        pending = self.invoke("reconcile",check=False)
        self.assertEqual((pending.returncode,json.loads(pending.stdout)["network"]), (1,"pending_meter"))
        self.put("boot", BOOT[:-1]+"2")
        self.assertEqual(self.invoke("dial",check=False).stdout.strip(),"RG_QUOTA_WAIT")
        self.network()
        self.meter(120,now=30)
        r = self.sample()
        self.assertEqual((r["quota_gate"],r["network"]),("hold","paused"))

    def test_invalid_quota_does_not_bypass_flight_and_stale_resume_is_explicit(self):
        self.flight = True
        self.configure(bytes="invalid")
        proc = self.invoke("reconcile",check=False)
        bad = json.loads(proc.stdout)
        self.assertEqual((proc.returncode,bad["error"],bad["network"]), (1,"config","paused"))
        self.assertEqual(self.invoke("dial",check=False).returncode,2)
        self.flight = False
        self.configure(bytes="100",pause="1")
        self.meter(105)
        r = self.sample()
        self.assertEqual(r["quota_gate"],"hold")
        self.put("uptime",str(self.now+100))
        self.assertEqual(self.result("quota")["error"], "meter")
        r = self.api("resume",r)
        self.assertEqual((r["ok"],r["meter_stale"],r["network"]), (True,True,"open"))
        self.assertFalse(self.result("quota")["ok"])
        self.meter(125,now=self.now+130)
        self.assertTrue(self.sample()["exempt"])

    def test_ifdown_during_owned_hold_prevents_redial(self):
        self.configure(pause="1")
        self.network(auto=True, autostart=True)
        config = (self.root / "config/network").read_bytes()
        self.meter(110)
        r = self.sample()
        self.assertEqual(r["network"], "paused")
        w = json.loads((self.root / "wan").read_text())
        self.assertEqual((w["available"], w["up"], w["autostart"]), (False, False, True))
        # netifd's administrative ifdown clears autostart even while unavailable.
        self.put("wan", json.dumps(w | {"autostart":False}))
        self.assertEqual(self.api("resume", r)["network"], "open")
        w = json.loads((self.root / "wan").read_text())
        self.assertEqual((w["available"], w["up"], w["autostart"]), (True, False, False))
        self.assertEqual(self.events("net"), ["net 5 false", "net 5 true"])
        self.assertEqual((self.root / "config/network").read_bytes(), config)

    def test_replaced_netifd_object_keeps_foreign_hold(self):
        self.configure(pause="1")
        self.meter(110)
        r = self.sample()
        self.assertEqual(r["network"], "paused")
        self.put("object-id", "fe12ab46")
        self.assertEqual(self.sample()["network"], "external")
        count = len(self.events("net"))
        self.api("resume",r)
        self.assertEqual(len(self.events("net")), count)
        self.assertFalse(json.loads((self.root/"wan").read_text())["available"])

    def test_same_boot_rollback_and_directory_fsync(self):
        self.configure(mode="once")
        self.meter(100)
        r = self.sample()
        self.meter(190)
        self.assertEqual(self.sample()["used"], "90")
        self.meter(110)
        r = self.sample()
        self.assertEqual((r["used"],r["gap"]), ("90","counter"))
        self.meter(111)
        self.assertEqual(self.sample()["used"], "91")
        self.put("fail-dir-sync","")
        r = self.api("calibrate",r,used="3")
        self.assertEqual(r["error"], "storage")
        self.assertEqual(self.result("quota")["error"], "storage")
        self.assertEqual(self.invoke("dial",check=False).returncode, 1)
        self.assertEqual(self.sample()["error"], "storage")
        (self.root/"fail-dir-sync").unlink()
        r = self.sample()
        self.assertEqual((r["used"],r["gap"]), ("3","none"))
        self.assertEqual(self.result("quota")["ok"], True)

    def test_real_mobile_operations_receive_single_stable_submission(self):
        # Run the actual mobile rpcd enqueue and readback against private
        # config and flash. The SMS watcher and modem are never started here.
        source = (FILES/"usr/libexec/rpcd/rg500l.mobile").read_text()
        for old, new in (("cursor()", "cursor('config','delta','')"),
                         ("/etc/config/rg500l", str(self.root/"config/rg500l")), ("/etc/rg500l/", "sms-state/"),
                         ("/tmp/rg500l/", "run/"), ("/proc/sys/kernel/random/boot_id", "boot"),
                         ("/modemroot", "unused-modemroot")):
            source = source.replace(old,new)
        (self.root/"sms-state").mkdir(mode=0o700)
        self.put("mobile",source)
        self.script("actual-mobile",f'''#!/bin/sh
exec qemu-aarch64 -L "{TARGET}" -E "LD_LIBRARY_PATH={TARGET}/usr/lib:{TARGET}/lib" "{TARGET}/usr/bin/ucode" -L "{TARGET}/usr/lib/ucode/*.so" mobile "$@"
''')
        self.configure(alert="1",warn_bytes="0",alert_lang="en")
        self.meter(100)
        r = self.sample()
        self.assertEqual(r["limit_notice"], "queued")
        op = r["limit_event"]
        ledger = self.root/"sms-state/sms-ops.json"
        entries = json.loads(ledger.read_text())["ops"]
        self.assertEqual([o["id"] for o in entries], [op["id"]])
        self.assertEqual(entries[0]["number"], self.options["alert_number"])
        self.assertEqual(entries[0]["text"], "RG500L: Cellular usage reached your data allowance.")
        self.assertEqual([s["stage"] for s in op["receipts"]], ["generation","send"])
        self.sample()
        self.assertEqual(len(self.events("send_generation")), 1)
        self.assertEqual(self.events("send"), ["send_generation","send","send_status"])
        self.assertEqual(len(json.loads(ledger.read_text())["ops"]),1)

    def test_restored_billing_period_keeps_both_unknown_operation_ids(self):
        self.configure(alert="1")
        self.put("lose-response", "")
        self.put("sms-unknown", "")
        self.meter(100, day="2028-02-27")
        self.sample()
        first = self.sample()
        keys = ("warn_event", "limit_event")
        ids = [first[k]["id"] for k in keys]
        self.assertEqual([first[k]["status"] for k in keys], ["unknown", "unknown"])
        # Upgrade an old ledger whose active decision pair is the only record.
        ledger = self.root/"etc/rgquota"
        legacy = json.loads(ledger.read_text())
        legacy.pop("monthly_history", None)
        self.put("etc/rgquota", json.dumps(legacy))
        self.billing = 28
        self.configure()
        self.meter(100, day="2028-02-28", days={"2028-02-27":100, "2028-02-28":0})
        self.assertEqual(self.sample()["period"], "2028-02-28")
        self.billing = 1
        self.configure()
        restored = self.sample()
        self.assertEqual((restored["period"], restored["used"]), ("2028-02-01", "100"))
        self.assertEqual([restored[k]["id"] for k in keys], ids)
        self.assertEqual([restored[k]["status"] for k in keys], ["unknown", "unknown"])
        self.assertEqual(len(self.events("generation")), 2)
        self.assertEqual(len(self.events("send ")), 2)
        self.meter(201, day="2028-03-01", today=101)
        self.sample()
        self.sample()
        self.assertEqual(len(set(self.events("send "))), 4)
        self.meter(201, day="2028-05-01", today=0)
        self.sample()
        self.meter(201, day="2028-02-27")
        self.assertEqual(self.sample()["period"], "2028-05-01")
        self.assertEqual(len(self.events("send ")), 4)
        self.assertNotIn("2028-02-01", json.loads(ledger.read_text())["monthly_history"])

    def test_legacy_unrecorded_past_period_is_not_recharged(self):
        self.configure(alert="1", warn_bytes="0")
        self.meter(100, day="2028-02-27")
        self.sample()
        self.billing = 28
        self.configure()
        self.meter(100, day="2028-02-28", days={"2028-02-27":100,"2028-02-28":0})
        self.sample()
        # This is the old on-disk state after it already lost the February 1 ID.
        legacy = json.loads((self.root/"etc/rgquota").read_text())
        del legacy["monthly_history"]
        self.put("etc/rgquota", json.dumps(legacy))
        self.billing = 1
        self.configure()
        restored = self.sample()["limit_event"]
        self.assertIsNone(restored["id"])
        self.assertEqual(restored["receipts"][restored["last"]]["reply"]["error"], "missing_history")
        self.assertEqual(len(self.events("send ")), 1)
        self.meter(200, day="2028-03-01", today=100)
        self.assertEqual(self.sample()["limit_notice"], "queued")
        self.assertEqual(len(self.events("send ")), 2)

    def test_contradictory_done_receipts_become_unknown_without_resubmission(self):
        self.configure(alert="1", warn_bytes="0")
        self.meter(100)
        first = self.sample()["limit_event"]
        # Override only the local readback, matching the independent review fixture.
        self.script("actual-mobile", '#!/bin/sh\n[ "$2" = send_status ] || exit 2\ncat inconsistent-reply\n')
        self.put("inconsistent-reply", json.dumps({"ok":True, "operation":first["id"], "status":"done",
                                                  "parts":1, "results":[]}))
        event = self.sample()["limit_event"]
        self.assertEqual((event["status"], event["id"]), ("unknown", first["id"]))
        self.assertEqual(event["receipts"][event["last"]]["reply"], {"error":"invalid_reply"})
        self.sample()
        self.assertEqual(len(self.events("send ")), 1)
        # A persisted done with the right count but a non-accepted component
        # must also be corrected when an old installation is opened.
        ledger = json.loads((self.root/"etc/rgquota").read_text())
        old = ledger["monthly"]["limit"]
        old["status"] = "done"
        old["receipts"][old["last"]]["reply"] = {"status":"done", "parts":2, "results":["accepted","unknown"]}
        self.put("etc/rgquota", json.dumps(ledger))
        self.assertEqual(self.sample()["limit_notice"], "unknown")
        self.assertEqual(len(self.events("send ")), 1)

    def test_error_receipts_never_replace_original_id(self):
        self.configure(alert="1",warn_bytes="0")
        self.put("reject-send","save_failed")
        self.meter(110)
        before = self.sample()["limit_event"]
        self.assertEqual(before["status"], "reserved")
        self.assertEqual(before["receipts"][-1]["reply"]["error"], "save_failed")
        (self.root/"reject-send").unlink()
        after = self.sample()["limit_event"]
        self.assertEqual((after["id"],after["status"]), (before["id"],"unknown"))
        self.assertEqual(after["receipts"][-1]["reply"]["error"],"not_found")
        self.assertTrue(all(x["at"]>0 for x in after["receipts"]))
        self.assertEqual(len(self.events("send ")),1)
        self.meter(120,day="2028-03-01",today=110)
        self.put("reject-send","stale_generation")
        error = self.sample()["limit_event"]
        self.assertEqual((error["status"], error["receipts"][-1]["reply"]["error"]),
                         ("rejected","stale_generation"))
        self.sample()
        self.assertEqual(len(self.events("send ")),2)

    def test_pending_and_thresholds(self):
        self.configure(alert="1",pause="1")
        self.put("keep-up","")
        self.meter(79)
        self.sample()
        self.assertEqual(self.events("send"), [])
        self.meter(80)
        r = self.sample()
        self.assertEqual((r["warn_notice"],r["limit_notice"]), ("queued",""))
        self.meter(100)
        r = self.sample()
        self.assertEqual((r["network"],r["limit_notice"]), ("pending","queued"))
        self.meter(101,now=self.now+61)
        self.assertEqual(self.sample()["network"], "drain_failed")
        self.assertEqual(len(self.events("net")), 1)
        self.assertEqual(len(self.events("send")), 2)
        w = json.loads((self.root/"wan").read_text())
        self.put("wan",json.dumps(w | {"up":False}))
        self.assertEqual(self.sample()["network"], "drain_failed", "netifd down alone is insufficient")
        self.put("sys/ccmni1/flags","0x80")
        self.put("wan-stage", "connecting")
        self.assertEqual(self.sample()["network"], "drain_failed")
        self.put("wan-stage", "offline")
        self.assertEqual(self.sample()["network"], "paused")

    def test_notification_uncertainty_rejection_and_disabled(self):
        self.configure(alert="1")
        self.mobile_send = False
        self.configure()
        self.meter(80)
        self.sample()
        self.assertEqual(self.events(""), [])
        self.mobile_send = True
        self.configure()
        self.put("lose-response","")
        self.put("sms-unknown","")
        self.assertEqual(self.sample()["warn_notice"], "reserved")
        self.assertEqual(self.sample()["warn_notice"], "unknown")
        self.put("reject-send","")
        self.meter(110)
        self.assertEqual(self.sample()["limit_notice"], "rejected")
        self.sample()
        self.assertEqual(len(self.events("send")), 2)
        self.meter(120,day="2028-03-01",today=114)
        self.put("no-generation","")
        r = self.sample()
        self.assertEqual((r["warn_notice"],r["limit_notice"]), ("rejected","rejected"))
        self.assertEqual(len(self.events("send")), 2)

    def test_status_records_modem_acceptance_and_never_calls_send_again(self):
        self.configure(alert="1",warn_bytes="0")
        self.meter(111)
        r = self.sample()
        operation = r["limit_event"]["id"]
        self.put("ops",json.dumps({operation:"done"}))
        r = self.sample()
        detail = r["limit_event"]
        self.assertEqual(detail["status"],"done")
        self.assertEqual(detail["receipts"][detail["last"]]["reply"],
                         {"status":"done","parts":1,"results":["accepted"]})
        self.configure(alert_number="+12025550124",alert_lang="en")
        self.sample()
        self.assertEqual(self.events("send "),["send "+operation])

    def test_concurrent_actions_and_locked_storage(self):
        self.configure(alert="1",pause="1")
        self.meter(120)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.sample(), range(4)))
        self.assertTrue(any(r.get("network")=="paused" for r in results))
        self.assertEqual(len(self.events("send")), 2)
        self.assertEqual(len(self.events("net")), 1)
        old = (self.root/"etc/rgquota").read_bytes()
        with (self.root/"run/quota.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.api("resume",self.result("quota"))["error"], "busy")
        self.assertEqual((self.root/"etc/rgquota").read_bytes(), old)
