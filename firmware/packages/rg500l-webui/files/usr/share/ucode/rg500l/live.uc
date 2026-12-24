// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';

const dir = '/tmp/rg500l/';
const period = 1000;
const host_ttl = 3000, radio_ttl = 5000;

function line(path) {
	let f = fs.open(path);
	if (!f) return null;
	let text = f.read('line');
	f.close();
	return text != null ? trim(text) : null;
}

function now_ms() {
	return int(1000 * split(line('/proc/uptime'), ' ')[0] + 0.5);
}

function read_json(path) {
	let raw = fs.readfile(path);
	if (raw) try { return json(raw); } catch {}
	return null;
}

function store(path, value) {
	let f = fs.open(path + '.new', 'w', 0600);
	if (!f) return false;
	let data = sprintf('%J', value);
	let written = f.write(data);
	let closed = f.close();
	return written == length(data) && closed && fs.rename(path + '.new', path);
}

function generation() {
	return line(dir + 'modem') == 'ready' ? line(dir + 'modem.generation') : null;
}

function read_cpu(previous, stamp) {
	let ticks = match(line('/proc/stat') ?? '', /^cpu\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)/);
	if (!ticks) return null;
	let total = 0;
	for (let n = 1; n <= 8; n++) total += int(ticks[n]);
	let busy = total - int(ticks[4]) - int(ticks[5]);
	let cpu = { total, busy, percent: null, observed_at_ms: stamp };
	if (previous && stamp > previous.observed_at_ms && stamp - previous.observed_at_ms <= host_ttl) {
		let dt = total - previous.total, db = busy - previous.busy;
		if (dt > 0 && db >= 0 && db <= dt) cpu.percent = 100.0 * db / dt;
	}
	return cpu;
}

function temperature(previous) {
	let zone = previous?.zone;
	if (!zone || line(zone + '/type') != 'soc_max') {
		zone = null;
		for (let name in fs.lsdir('/sys/class/thermal') ?? []) {
			if (!match(name, /^thermal_zone\d+$/)) continue;
			let path = '/sys/class/thermal/' + name;
			if (line(path + '/type') == 'soc_max') { zone = path; break; }
		}
	}
	let value = zone ? line(zone + '/temp') : null;
	if (!value || !match(value, /^-?\d+$/)) return null;
	let mc = int(value);
	return mc >= -40000 && mc <= 150000 ? { zone, mc } : null;
}

function link(bus, previous) {
	let wan = bus.call('network.interface.wan', 'status');
	let device = wan?.l3_device;
	let result = { ipv4: wan?.['ipv4-address']?.[0]?.address, device: null, down: null, up: null };
	if (!wan?.up || !device || !match(device, /^ccmni([0-9]|1[0-9]|20)$/)) return result;
	let path = '/sys/class/net/' + device + '/ifindex';
	let idx = line(path);
	let status = bus.call('rg500l', 'status');
	let stamp = now_ms();
	if (!idx || idx != line(path) || status?.device != device) return result;
	result.device = device;
	result.ipv6 = status.ipv6?.[0];
	result.ifindex = idx;
	result.wan_uptime = wan.uptime;
	result.observed_at_ms = stamp;
	if (!match(status.rx ?? '', /^\d+$/) || !match(status.tx ?? '', /^\d+$/)) return result;
	result.rx = status.rx;
	result.tx = status.tx;
	let dt = stamp - previous?.observed_at_ms;
	if (previous?.device == device && previous.ifindex == idx &&
	    wan.uptime != null && wan.uptime >= previous.wan_uptime &&
	    previous.rx != null && previous.tx != null && dt > 0 && dt <= host_ttl) {
		let drx = int(result.rx) - int(previous.rx), dtx = int(result.tx) - int(previous.tx);
		if (drx >= 0 && dtx >= 0) {
			result.down = drx * 8000.0 / dt;
			result.up = dtx * 8000.0 / dt;
		}
	}
	return result;
}

function host(bus, previous, stamp) {
	let cpu = read_cpu(previous?.cpu, stamp), soc = temperature(previous?.soc);
	let info = bus.call('system', 'info');
	let mem = info?.memory;
	return {
		cpu, soc, link: link(bus, previous?.link),
		system: { uptime_seconds: info?.uptime,
			memory_percent: mem?.total > 0 && mem.available != null
				? (mem.total - mem.available) * 100.0 / mem.total : null }
	};
}

function radio(bus) {
	// Yield during paid admission or queue updates without reading messages.
	// The native detail method and actual submissions share at.lock.
	if (fs.lstat(dir + 'sms-admission')) return null;
	let paid = fs.open('/etc/rg500l/sms-ops.json.lock', 'r');
	if (paid && !paid.lock('sn')) return null;
	if (paid) paid.close();
	let detail = bus.call('rg500l.mobile', 'detail');
	return detail?.ok && type(detail.cells) == 'array'
		? { cells: detail.cells, carriers: detail.carriers } : null;
}

function registration(epoch, stamp) {
	if (!epoch) return null;
	let gen_file = fs.stat(dir + 'modem.generation');
	let reg_file = fs.stat(dir + 'radio');
	if (!reg_file || !gen_file || reg_file.mtime <= gen_file.mtime) return null;
	let data = read_json(dir + 'radio');
	let observed = data?.time * 1000;
	if (type(data?.time) != 'int' || observed > stamp || stamp - observed >= 60000 || generation() != epoch)
		return null;
	return { observed_at_ms: observed, ttl_ms: 60000, rat: data.rat, operator: data.operator };
}

// No producer runs without a reader. All processes share one nonblocking
// owner per source; even a second reader arriving during acquisition just
// receives the previous observation with its original timestamp.
function latest(kind, bus) {
	let path = dir + 'webui-' + kind;
	let boot = line('/proc/sys/kernel/random/boot_id'), epoch = generation();
	let ttl = kind == 'host' ? host_ttl : radio_ttl;
	let guard = fs.open(path + '.lock', 'a', 0600);
	let acquired = guard && guard.lock('xn');
	let cached = read_json(path), now = now_ms();
	if (!cached || cached.boot_id != boot || cached.modem_generation != epoch)
		cached = { boot_id: boot, modem_generation: epoch, next_ms: 0 };
	if (acquired && boot && (kind == 'host' || epoch) && now >= cached.next_ms) {
		let start = now;
		let data = kind == 'host' ? host(bus, cached.sample?.data, start) : radio(bus);
		now = now_ms();
		if (epoch != generation()) {
			epoch = generation();
			cached = { boot_id: boot, modem_generation: epoch, next_ms: now };
		} else {
			if (data) cached.sample = { observed_at_ms: start, data };
			let cost = now - start;
			cached.next_ms = max(start + period, kind == 'radio' ? now + cost * 9 : now);
		}
		if (!store(path, cached)) cached.sample = null;
	}
	if (guard) guard.close();
	let sample = cached.sample;
	if (sample && (now < sample.observed_at_ms || now - sample.observed_at_ms >= ttl)) sample = null;
	return { boot_id: boot, modem_generation: epoch, now_ms: now, ttl_ms: ttl,
		retry_ms: acquired && cached.next_ms > now ? cached.next_ms - now : period,
		sample };
}

function render(kind, bus, allow) {
	let frame = latest(kind, bus);
	if (kind == 'host' && frame.sample) {
		let d = frame.sample.data;
		frame.sample.data = {
			system: allow.system ? d.system : null,
			resources: allow.resources ? { cpu_percent: d.cpu?.percent, temperature_c: d.soc ? d.soc.mc / 1000.0 : null } : null,
			link: allow.link ? d.link : null
		};
	}
	frame.registration = allow.registration ? registration(frame.modem_generation, frame.now_ms) : null;
	return frame;
}

return { render };
