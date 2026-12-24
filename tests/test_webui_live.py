"""Exercise the actual read-only WebUI sampler against isolated kernel and radio inputs."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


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
print(sprintf('%J\n',{two_tab_seconds:71,rf_captures_first_window:72,slow_capture_ms:800,rf_ttl_ms:5000,passed:true}));
"""


class LiveSampler(unittest.TestCase):
    def test_observations(self):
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
                "class/net/ccmni2/ifindex": "12\n", "fixture.uc": FIXTURE,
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
