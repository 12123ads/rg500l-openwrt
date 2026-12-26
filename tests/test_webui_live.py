"""Exercise the actual read-only WebUI sampler against isolated kernel and radio inputs."""
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time
import unittest

from firmware.image import TARGET, TREE, toolchain


ROOT = Path(__file__).resolve().parents[1]
HOST = ROOT / "work/firmware/openwrt/staging_dir/hostpkg"
MODULES = ROOT / "firmware/packages/rg500l-webui/files/usr/share/ucode"

FIXTURE = r"""
'use strict';
import * as fs from 'fs';
const live = require('rg500l.live');
const allow = { system: true, resources: true, link: true, registration: true };
let t = 100000, rx = 100000, tx = 50000, calls = 0, busy = false, slow = false;
let user_ticks = 40, idle_ticks = 60, uptime = 100;
function check(value, label) { if (!value) die(label); }
function clock(stamp) {
	t = stamp;
	fs.writefile('/proc/uptime', sprintf('%.2f 0\n', stamp / 1000.0));
	fs.writefile('/proc/stat', sprintf('cpu %d 0 0 %d 0 0 0 0 0 0\n', user_ticks, idle_ticks));
}
let bus;
function probe(kind) { return live.render(kind, bus, allow); }
bus = {
	call: function(object, method) {
		switch (object) {
		case 'system': return {uptime, memory:{total:400,available:100}};
		case 'network.interface.wan': return {up:true,uptime,l3_device:'ccmni2','ipv4-address':[{address:'192.0.2.3'}]};
		case 'rg500l': return {device:'ccmni2',rx:''+rx,tx:''+tx,ipv6:['2001:db8::1']};
		case 'rg500l.mobile':
			calls++;
			if (busy) return {ok:false,error:'busy'};
			if (slow) {
				let other = probe('radio');
				check(other.sample == null, 'old RF expired for competing subscriber');
				check(probe('host').sample != null, 'host blocked during pending RF call');
				clock(t+800);
			}
			return {ok:true, cells:[{role:'serving',rat:'NR',rsrp:-80-calls}],carriers:[]};
		}
	}
};
clock(t);
let a = probe('host'), r = probe('radio');
check(a.sample.data.resources.cpu_percent == null && a.sample.data.link.down == null, 'first read invents a delta');
check(a.sample.data.resources.temperature_c == 42.123, 'not sensor soc_max');
check(a.sample.data.system.memory_percent == 75, 'available memory');
check(r.sample.observed_at_ms == 100000 && r.registration.observed_at_ms == 99000, 'source timestamps');
for (let i=1; i<=71; i++) {
	rx += 1250; tx += 500; user_ticks += 15; idle_ticks += 85; uptime++;
	clock(t+1000);
	a = probe('host'); r = probe('radio');
	check(a.sample.data.resources.cpu_percent == 15, 'CPU is not the delta between ticks');
	check(a.sample.data.link.down == 10000 && a.sample.data.link.up == 4000, 'wrong WAN delta');
	check(r.sample.observed_at_ms == t && probe('radio').sample.observed_at_ms == t, 'new observation missing');
	check(calls == i+1, 'two tabs doubled RF collection');
}
check(r.registration == null, 'old registration survived source TTL');
let last = r.sample.observed_at_ms;
busy = true;
for (let i=1; i<=5; i++) {
	clock(t+1000); r = probe('radio');
	if (i<5) check(r.sample.observed_at_ms == last, 'busy republished stale RF with a new timestamp');
	else check(r.sample == null, 'busy RF survived its TTL');
}
busy = false; slow = true;
clock(t+1000);
r = probe('radio');
let at = r.sample.observed_at_ms, count = calls;
check(r.now_ms - at == 800 && r.retry_ms >= 7200, 'slow acquisition did not cool down');
clock(t+1000);
check(probe('radio').sample.observed_at_ms == at && calls == count, 'RF queued during cooldown');
slow = false;
fs.writefile('/tmp/rg500l/modem.generation', 'new-generation');
busy = true;
check(probe('radio').sample == null, 'new modem inherited old sample');
busy = false; clock(t+1000);
check(probe('radio').sample.observed_at_ms == t, 'RF did not recover');
rx=12; tx=0;
clock(t+1000);
check(probe('host').sample.data.link.down == null, 'cross-generation traffic delta');
clock(t+1000); rx=12000; tx=2000;
check(probe('host').sample.data.link.down > 0, 'lost new baseline');
clock(t+1000); rx=100; tx=20;
check(probe('host').sample.data.link.down == null, 'counter rollback produced a rate');
clock(t+1000); rx+=100; tx+=20;
fs.writefile('/sys/class/net/ccmni2/ifindex', '14\n');
check(probe('host').sample.data.link.down == null, 'replacement interface inherited counters');
clock(t+1000); rx+=100; tx+=20; uptime=2;
check(probe('host').sample.data.link.down == null, 'new WAN session inherited counters');
fs.writefile('/proc/sys/kernel/random/boot_id', 'new-boot\n');
clock(t+1000); user_ticks+=50; rx+=100; tx+=20;
a=probe('host');
check(a.boot_id=='new-boot' && a.sample.data.resources.cpu_percent==null && a.sample.data.link.down==null, 'cross-boot delta');
clock(600000);
fs.writefile('/tmp/rg500l/modem.generation','scoped-generation');
let launched=[], query_count=0, flows_busy=false, link_age=200;
function start(key,ticket) { push(launched,[key,ticket]); }
let scoped = {
	call:function(obj,method,args) {
		if (obj=='network.interface.wan') return {up:true,l3_device:'ccmni2',uptime:link_age,data:{cid:2}};
		if (obj!='rg500l.mobile') return null;
		if (method=='detail') return {ok:true,cells:[{rat:'NR',rsrp:-100}],carriers:[]};
		if (method=='query' && args.name=='qos') {
			query_count++;
			return flows_busy ? {ok:false,error:'busy'} : {ok:true,qos:[{cid:2,five_qi:6},{cid:2,five_qi:9}]};
		}
		return {ok:false,error:'unavailable'};
	}
};
function scoped_frame(rights) { return live.render('radio',scoped,rights,start); }
let authorized={context:true,wan:true}, q=scoped_frame(authorized);
check(launched[0][0]=='context' && !q.context && query_count==0, 'HTTP waited for slow inspection');
check(!length(q.sample.data.cells) && q.sample.data.signal.rsrp==-100, 'anonymous signal became a physical cell');
scoped_frame({});
check(length(launched)==1, 'reader without query started context');
live.collect(scoped,launched[0][0],launched[0][1]);
q=scoped_frame(authorized);
check(q.context.data.wan.cid==2 && length(q.context.data.qos)==2,'confirmed connection or extra flow lost');
check(scoped_frame({context:true}).context.data.wan==null,'WAN metadata escaped link ACL');
check(scoped_frame({}).context==null && query_count==1,'query response escaped ACL');
link_age=4;
check(scoped_frame(authorized).context==null,'prior WAN connection inherited CID');
flows_busy=true; clock(630100);
scoped_frame(authorized);
let waiting=launched[length(launched)-1];
live.collect(scoped,waiting[0],waiting[1]);
q=scoped_frame({context:true});
check(q.context.observed_at_ms==600000,'busy relabelled old QoS flows');
clock(661000);
check(scoped_frame({context:true}).context==null,'QoS survived its original TTL');
fs.writefile('/tmp/rg500l/modem.generation','dispatch-fairness');
clock(670000);
scoped_frame({context:true,physical:true});
let failed=launched[length(launched)-1][0];
clock(675100); scoped_frame({context:true,physical:true});
check(launched[length(launched)-1][0]!=failed,'killed worker starved other sources');
fs.writefile('/tmp/rg500l/modem.generation','before-inflight-recovery');
clock(700000);
scoped_frame({context:true});
let slot=launched[length(launched)-1];
let recovered={call:function(obj,method,args) {
	if (method=='query') {
		fs.writefile('/tmp/rg500l/modem.generation','after-inflight-recovery');
		return {ok:true,qos:[{cid:5,qci:9}]};
	}
	return scoped.call(obj,method,args);
}};
live.collect(recovered,slot[0],slot[1]);
check(scoped_frame({context:true}).context==null,'late reply crossed readiness generation');

print(sprintf('%J\n',{two_tab_seconds:71,rf_captures_first_window:72,slow_capture_ms:800,rf_ttl_ms:5000,passed:true}));
"""


# R12 field shapes and successful acquisition costs; device timestamps below
# are synthetic. This runs the real scheduler, cache, ticket and worker.
CADENCE = r"""
'use strict';
import * as fs from 'fs';
const live = require('rg500l.live');
let t = 900000, slot = 'NR:78:640000:17', silent = false;
let attempts = [], coverage = {}, prior = {}, intervals = {};
const topics = ['network.registration','network.rrc','radio.band','radio.signal',
                'radio.measurements','data.throughput.nr'];
function clock(n) { t=n; fs.writefile('/proc/uptime', sprintf('%.2f 0\n',n/1000.0)); }
function check(test,message) { if (!test) die(message); }
function slow(topic,data,cost) {
	clock(t+cost);
	return {ok:true,topics:{[topic]:data}};
}
let bus = {call:function(obj,method,args) {
	if (obj!='rg500l.mobile') return null;
	if (args.part=='live') {
		clock(t+50);
		return {ok:true,cells:[{role:'serving',rat:'NR',band:78,rsrp:-93,rsrq:-12,rssi:-83,sinr:25}],
			carriers:[{role:'SCC',rat:'NR',active:true,rat_index:1,band:78,carrier_key:slot}]};
	}
	if (args.name=='qos') { clock(t+100); return {ok:true,qos:[{cid:1,five_qi:6}]}; }
	if (args.name=='ambr') { clock(t+70); return {ok:true,rates:{net_ambr_dl_mbps:2048}}; }
	if (method=='endc') { clock(t+50); return {ok:true,endc_available:0,dcnr_restricted:0}; }
	switch(args.part) {
	case 'registration': return slow('network.registration',{reg_state:2,mcc:'460',mnc:'01',roaming:0},60);
	case 'rrc': return slow('network.rrc',{con_status:{mode:1,state:8}},50);
	case 'band': return slow('radio.band',{nr:{band:78,cqi:15,dl_bandwidth_raw:'100M'}},60);
	case 'signal': return silent ? {ok:false,error:'busy'} :
		slow('radio.signal',{nr:{rsrp:-93,carriers:[{carrier_slot:1,rssi_rx:[{rx:0,value:-90}]}]}},70);
	case 'measurements': return slow('radio.measurements',{carriers:[
		{rat:'nr',rat_index:1,serv_rssi:-90,ssb_rsrp_avg:-107}]},50);
	case 'throughput':
		clock(t+840);
		return {ok:true,events:silent ? {} : {'data.throughput.nr':{observed_at_ms:t-400,
			data:{downlink_bps:339912,dl_bler:0,ul_grant:398}}}};
	case 'rejection': clock(t+840); return {ok:true,events:{}};
	}
	die('unexpected radio method '+method);
}};
const rights={physical:true,network:true,context:true,endc:true};
function start(key,ticket) { push(attempts,{key,ticket}); live.collect(bus,key,ticket); }
function view(allow) { return live.render('radio',bus,allow,start); }
const home={...rights,overview:true}, all={...rights,sections:['protocol','mac','measurements','rx','signals','counters']};
const base=t;
for (let i=0;i<18;i++) {
	clock(base+i*1060);
	view(home);
}
for (let a in attempts) check(a.key=='network' || a.key=='context','homepage queried hidden diagnostics');
const start_count=length(attempts);
let frames=0, keyed=false;
for (let i=18;i<128;i++) {
	clock(base+i*1060);
	// This reader arrives first even while the expanded reader is visible.
	view(home);
	let frame=view(all);
	if (i<43) continue;
	frames++;
	for (let name in topics) {
		let s=frame.extras[name];
		let c=coverage[name] ?? (coverage[name]={fresh:0,recent:0,missing:0,updates:0});
		if (!s) { c.missing++; continue; }
		let age=frame.now_ms-s.observed_at_ms;
		check(age>=0 && age<s.ttl_ms,'out-of-bounds observation');
		if (age<s.fresh_ms) c.fresh++; else c.recent++;
		if (s.observed_at_ms!=prior[name]) {
			if (prior[name]!=null) push(intervals[name],s.observed_at_ms-prior[name]);
			else intervals[name]=[];
			prior[name]=s.observed_at_ms; c.updates++;
		}
	}
	let m=frame.extras['radio.measurements']?.data.carriers[0];
	if (m?.carrier_key) { check(m.carrier_key==slot,'wrong physical identity'); keyed=true; }
	let mac=frame.extras['data.throughput.nr'];
	if (mac) check(mac.data.dl_bler===0,'real zero lost');
}
for (let name in topics) {
	check(coverage[name].updates>=3,name+' did not renew');
	check(coverage[name].missing<=1,name+' repeatedly disappeared: '+sprintf('%J',coverage[name]));
}
check(keyed,'stable CA identity never bracketed measurements');
check(coverage['radio.signal'].recent>0 && coverage['radio.signal'].fresh>0,'missing recent/fresh distinction');
for (let i=1;i<length(attempts);i++)
	check(attempts[i].ticket-attempts[i-1].ticket>=2000,'second page doubled the dispatch rate');
let before=prior['radio.measurements'];
slot='NR:78:641000:18';
clock(base+128*1060);
let changed=view(all).extras['radio.measurements'];
check(!changed || changed.observed_at_ms!=before || !changed.data.carriers[0].carrier_key,'carrier inherited a reused slot');
let revoked=view({});
check(length(keys(revoked.extras))==0 && !revoked.context,'lease bypassed current caller ACL');
const edge=t;
silent=true;
let stamps={};
for (let i=129;i<164;i++) {
	clock(base+i*1060);
	let frame=view(all);
	for (let name in ['radio.signal','data.throughput.nr']) {
		let s=frame.extras[name];
		if (s) {
			check(stamps[name]==null || stamps[name]==s.observed_at_ms,'busy/quiet extended observation');
			stamps[name]=s.observed_at_ms;
		}
		if (t-edge>27000) check(!s,'failed/quiet source survived finite end-of-life');
	}
}
const end=t;
for (let i=164;i<184;i++) { clock(base+i*1060); view(home); }
for (let a in attempts) if (a.ticket>end+4500)
	check(a.key=='network' || a.key=='context','closed reader kept its old diagnostics alive');
fs.writefile('/tmp/rg500l/modem.generation','replacement');
clock(t+1060);
check(length(keys(view(all).extras))==0,'observations crossed modem generation');
print(sprintf('%J\n',{visible_frames:frames,initial_home_dispatches:start_count,coverage,intervals}));
"""

class LiveSampler(unittest.TestCase):
    def test_vendor_notifications(self):
        root = TREE / "build_dir" / TARGET / "root-mediatek"
        sysroot = TREE / "staging_dir" / TARGET
        cc, env = toolchain()
        with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
            work = Path(scratch)
            socket = work / "bus"
            source = (ROOT / "firmware/packages/rg500l-modem/notices.c").read_text()
            (work / "notices.c").write_text(source.replace("ubus_connect(NULL)",
                                                           f"ubus_connect({json.dumps(str(socket))})"))
            for path, target in [(work / "notices.c", "reader"),
                                 (ROOT / "tests/rg_notice_fixture.c", "publisher")]:
                subprocess.run([cc, "-Wall", "-Wextra", "-Werror", "-I", sysroot/"usr/include",
                                path, "-L", sysroot/"usr/lib", "-lubus", "-lubox", "-o", work/target],
                               check=True, env=env)
            run = ["unshare", "--map-root-user", "qemu-aarch64", "-L", root, "-E",
                   f"LD_LIBRARY_PATH={root}/lib:{root}/usr/lib"]
            daemon = subprocess.Popen([*run, root/"sbin/ubusd", "-s", socket], stdout=subprocess.DEVNULL)
            publisher = None
            try:
                until = time.monotonic()+3
                while not socket.exists() and daemon.poll() is None and time.monotonic()<until:
                    time.sleep(.01)
                self.assertTrue(socket.exists(), "isolated ubusd did not publish its socket")
                publisher = subprocess.Popen([*run, work/"publisher",socket],stdout=subprocess.PIPE)
                self.assertTrue(select.select([publisher.stdout],[],[],3)[0], "notification source did not start")
                self.assertEqual(publisher.stdout.readline(),b"ready\n")
                def capture(mode):
                    return json.loads(subprocess.check_output([*run,work/"reader",mode],timeout=3))["events"]
                events=capture("throughput")
                self.assertEqual(set(events),{"data.throughput.nr"})
                self.assertEqual(events["data.throughput.nr"]["data"],{
                    "downlink_bps":123000,"uplink_bps":456000,"dl_bler":2,"ul_bler":0,"dl_grant":11,"ul_grant":3})
                rejected=capture("rejection")["network.rejection"]
                self.assertGreater(rejected["observed_at_ms"],0)
                self.assertEqual(rejected["data"]["attach_rej_cause"],7)
                self.assertNotIn("service_rej_cause", rejected["data"])
            finally:
                if publisher is not None:
                    publisher.terminate()
                    publisher.wait(timeout=3)
                    publisher.stdout.close()
                daemon.terminate()
                daemon.wait(timeout=3)

    def test_observations(self):
        self.run_fixture(FIXTURE)

    def test_visible_topics_and_revisit_budget(self):
        self.run_fixture(CADENCE)

    def run_fixture(self, fixture):
        with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
            root = Path(scratch)
            inputs = {
                "stat": "", "uptime": "", "boot_id": "boot\n", "run/modem": "ready\n",
                "run/modem.generation": "generation\n",
                "run/radio": '{"time":99,"operator":"00101","rat":"11"}',
                "class/thermal/thermal_zone0/type": "cpu_little0\n",
                "class/thermal/thermal_zone0/temp": "12300\n",
                "class/thermal/thermal_zone3/type": "soc_max\n",
                "class/thermal/thermal_zone3/temp": "42123\n",
                "class/net/ccmni2/ifindex": "12\n", "fixture.uc": fixture,
            }
            for name, value in inputs.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value)
            os.utime(root / "run/modem.generation", (1, 1))
            command = ["bwrap", "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev",
                       "--tmpfs", "/tmp", "--tmpfs", "/sys", "--bind", root / "run", "/tmp/rg500l",
                       "--bind", root / "class", "/sys/class"]
            for name, target in (("stat", "/proc/stat"), ("uptime", "/proc/uptime"),
                                 ("boot_id", "/proc/sys/kernel/random/boot_id")):
                command.extend(("--bind", root / name, target))
            subprocess.run([*command, HOST / "bin/ucode", "-L", HOST / "lib/ucode",
                            "-L", MODULES, root / "fixture.uc"], check=True)


if __name__ == "__main__":
    unittest.main()
