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

function radio_available() {
	if (fs.lstat(dir + 'sms-admission')) return false;
	let paid = fs.open('/etc/rg500l/sms-ops.json.lock', 'r');
	let available = !paid || paid.lock('sn');
	if (paid) paid.close();
	return available;
}

function radio(bus) {
	if (!radio_available()) return null;
	let detail = bus.call('rg500l.mobile', 'detail', {part:'live'});
	if (!detail?.ok || type(detail.cells) != 'array') return null;
	let data = { cells:detail.cells, carriers:detail.carriers };
	if (type(detail.nr_neighbors) == 'array') data.nr_neighbors = detail.nr_neighbors;
	if (type(detail.serving_rat) == 'int') data.serving_rat = detail.serving_rat;
	if (detail.carriers_complete === false) data.carriers_complete = false;
	// The legacy signal fallback is RAT-wide, without a PCI or channel.
	// Keep its existing detail reply, and identify the signal's scope here.
	let first = detail.cells[0];
	if (length(detail.cells) == 1 && first.rsrp != null &&
	    first.pci == null && first.arfcn == null && first.role == null) {
		data.signal = { rat:first.rat, rsrp:first.rsrp };
		data.cells = [];
	}
	return data;
}

const slow = {
	network: { access:'network', method:'plmn', args:{part:'registration'}, period:20000, ttl:40000 },
	rrc: { access:'network', method:'plmn', args:{part:'rrc'}, period:5000, fresh:7000, ttl:26000 },
	throughput: { access:'physical', method:'detail', args:{part:'throughput'}, period:4000, fresh:10000, ttl:26000, events:true },
	signal: { access:'physical', method:'detail', args:{part:'signal'}, period:4000, fresh:5000, ttl:26000 },
	measurements: { access:'physical', method:'detail', args:{part:'measurements'}, period:4000, fresh:5000, ttl:26000 },
	band: { access:'physical', method:'detail', args:{part:'band'}, period:12000, fresh:20000, ttl:32000 },
	context: { access:'context', method:'query', args:{name:'qos'}, period:40000, ttl:60000 },
	ambr: { access:'context', method:'query', args:{name:'ambr'}, period:45000, ttl:60000 },
	endc: { access:'endc', method:'endc', args:{quick:true}, period:45000, ttl:60000 },
	rejection: { access:'network', method:'plmn', args:{part:'rejection'}, period:25000, ttl:30000, events:true }
};
const extras_path = dir + 'webui-extras';

function wanted(key, allow, data) {
	if (allow.overview) {
		if (key == 'network' || key == 'context') return true;
		if (key == 'band') {
			for (let c in data.carriers ?? []) if (c.band != null) return false;
			for (let c in data.cells ?? []) if (c.role == 'serving' && c.band != null) return false;
			return true;
		}
		if (key == 'signal') {
			for (let c in data.cells ?? [])
				if (c.role == 'serving' && c.rsrp != null && c.rsrq != null && c.sinr != null && c.rssi != null)
					return false;
			return true;
		}
		return false;
	}
	let sections = allow.sections;
	if (sections == null || key == 'network' || key == 'rrc') return true;
	switch (key) {
	case 'signal': return index(sections,'rx') >= 0 || index(sections,'signals') >= 0;
	case 'band': return index(sections,'signals') >= 0 || index(sections,'carriers') >= 0;
	case 'throughput': return index(sections,'mac') >= 0;
	case 'measurements':
		for (let c in data.carriers ?? []) if (c.role == 'SCC' && c.active == true) return true;
		return index(sections,'measurements') >= 0;
	case 'rejection': return index(sections,'counters') >= 0;
	default: return index(sections,'protocol') >= 0;
	}
}

// Measurements identify a RAT and a native CC slot. Bind that slot to a
// physical carrier only across uninterrupted fast observations bracketing
// the entire slow read, including its completion.
function carrier_tracks(data, previous, stamp) {
	let tracks = {};
	if (data.carriers_complete === false) return tracks;
	for (let c in data.carriers ?? []) {
		if (type(c.rat_index) != 'int' || type(c.rat) != 'string') continue;
		let slot = lc(c.rat) + ':' + c.rat_index;
		if (exists(tracks,slot) || !c.carrier_key || (c.role == 'SCC' && c.active !== true)) {
			tracks[slot] = null;
			continue;
		}
		let old = previous?.carrier_tracks?.[slot];
		let same = old?.key == c.carrier_key && stamp > previous.observed_at_ms &&
			stamp - previous.observed_at_ms <= 1600;
		tracks[slot] = { key:c.carrier_key, since:same ? old.since : stamp };
	}
	return tracks;
}

function slow_data(key, value) {
	if (!value?.ok) return null;
	if (key == 'context') return type(value.qos) == 'array' ? { qos:value.qos } : null;
	if (key == 'ambr') return type(value.rates) == 'object' ? { 'data.ambr':value.rates } : null;
	if (key == 'endc') return { 'network.endc': {
		endc_available:value.endc_available, dcnr_restricted:value.dcnr_restricted
	} };
	return type(value.topics) == 'object' ? value.topics : null;
}

function launch_worker(key, stamp) {
	// Both arguments are generated here; disconnect all CGI descriptors.
	let command = sprintf("timeout -s KILL 5 /usr/bin/ucode -e 'require(\"rg500l.live\").collect(require(\"ubus\").connect(), ARGV[0], int(ARGV[1]))' %s %d </dev/null >/dev/null 2>&1 &", key, stamp);
	let pipe = fs.popen(command, 'r');
	if (pipe) pipe.close();
}

function connection(bus) {
	let wan = bus.call('network.interface.wan','status'), dev = wan?.l3_device;
	if (!wan?.up || !match(dev ?? '',/^ccmni([0-9]|1[0-9]|20)$/) || type(wan.uptime) != 'int') return null;
	let ifindex = line('/sys/class/net/' + dev + '/ifindex');
	if (!ifindex || wan.uptime < 2) return null;
	let id = { device:dev, ifindex, wan_start_s:int(now_ms()/1000) - wan.uptime, uptime:wan.uptime };
	if (type(wan.data?.cid) == 'int' && wan.data.cid > 0 && wan.data.cid < 255) id.cid = wan.data.cid;
	return id;
}

function same_connection(a, b) {
	return a && b && a.device == b.device && a.ifindex == b.ifindex && b.uptime >= a.uptime &&
		b.wan_start_s >= a.wan_start_s-1 && b.wan_start_s <= a.wan_start_s+1 &&
		(b.cid == null || a.cid == null || b.cid == a.cid);
}

function pdn_hint() {
	let pipe = fs.popen('/usr/libexec/rpcd/rg500l.mobile live-pdn 2>/dev/null','r');
	if (!pipe) return null;
	let raw = pipe.read(256);
	if (pipe.close() != 0 || !raw || length(raw) >= 256) return null;
	try { return json(raw); } catch { return null; }
}

function collect(bus, key, ticket) {
	if (!bus || !exists(slow, key)) return;
	let guard = fs.open(extras_path + '.lock', 'a', 0600);
	if (!guard || !guard.lock('x')) return;
	let cache = read_json(extras_path), start = now_ms();
	if (cache?.schema != 2 || cache.pending != key || cache.ticket != ticket || start < ticket || start - ticket >= period ||
	    generation() != cache.epoch || line('/proc/sys/kernel/random/boot_id') != cache.boot) return;
	let begin = key == 'context' && cache.wan_allowed ? connection(bus) : null;
	let spec = slow[key], result = radio_available() ? bus.call('rg500l.mobile', spec.method, spec.args) : null;
	let data = slow_data(key, result);
	if (begin && length(data?.qos)) {
		// Prefer netifd's confirmed activation reply. Older live sessions
		// can be joined only if the native PDN independently names them.
		let hint = begin.cid != null ? begin : now_ms() - start < 750 ? pdn_hint() : null;
		if (hint?.device == begin.device && same_connection(begin,connection(bus))) {
			for (let flow in data.qos) if (flow.cid == hint.cid) {
				begin.cid = flow.cid;
				data.wan = begin;
				break;
			}
		}
	}
	let now = now_ms();
	if (generation() != cache.epoch || line('/proc/sys/kernel/random/boot_id') != cache.boot) return;
	let group = cache.groups[key] ?? {};
	if (spec.events && result?.ok && type(result.events) == 'object') {
		if (!group.events) group.events = {};
		for (let topic, event in result.events) {
			if (key == 'throughput' ? index(['data.throughput.nr','data.throughput.lte'],topic) < 0 :
			    topic != 'network.rejection') continue;
			if (type(event.observed_at_ms) == 'int' && event.observed_at_ms >= start-10 &&
			    event.observed_at_ms <= now && type(event.data) == 'object')
				group.events[topic] = {observed_at_ms:event.observed_at_ms, fresh_ms:spec.fresh ?? spec.ttl, ttl_ms:spec.ttl, data:event.data};
		}
	} else if (data != null) {
		group.sample = { observed_at_ms:start, ttl_ms:spec.ttl, data };
		if (key == 'measurements') group.sample.completed_at_ms = now;
	}
	group.next_ms = now + (!result || result.error == 'busy' ? 3000 : spec.period);
	cache.groups[key] = group;
	// R12 field dispatches were normally about 2.1 s apart. A second
	// reader must not use staggered polls to increase that shared budget.
	cache.next_ms = max(start + 2000, now + (spec.events ? period : max(period, 9 * (now - start))));
	delete cache.pending;
	store(extras_path, cache);
	guard.close();
}

// Launch at most one short-lived low-priority read after a fresh fast sample.
// A new subscriber can always read both caches without waiting for the modem.
function supplements(frame, bus, allow, launch) {
	let now = now_ms(), selected = null, earliest = null;
	frame.extras = {};
	frame.context = null;
	if (!frame.modem_generation) return;
	let guard = fs.open(extras_path + '.lock', 'a', 0600);
	let acquired = guard && guard.lock('xn');
	let cache = read_json(extras_path);
	if (cache?.schema != 2 || cache.boot != frame.boot_id || cache.epoch != frame.modem_generation)
		cache = { schema:2, boot:frame.boot_id, epoch:frame.modem_generation, next_ms:0, groups:{} };
	let renewed = false;
	if (acquired && frame.sample) {
		if (!cache.demand) cache.demand = {};
		for (let key, spec in slow) {
			if (allow[spec.access] && wanted(key,allow,frame.sample.data) && (cache.demand[key] ?? 0) <= now + 1500) {
				cache.demand[key] = now + 4500;
				renewed = true;
			}
		}
	}
	if (acquired && now >= cache.next_ms && frame.sample && now - frame.sample.observed_at_ms < period) {
		for (let key, spec in slow) {
			if (!allow[spec.access] || !(cache.demand[key] > now)) continue;
			let due = cache.groups[key]?.next_ms ?? 0;
			if (due <= now && (earliest == null || due < earliest)) { selected = key; earliest = due; }
		}
		if (selected != null) {
			// Advance the group's deadline before dispatch. Even a worker
			// killed before publishing cannot starve the remaining groups.
			if (!cache.groups[selected]) cache.groups[selected] = {};
			cache.groups[selected].next_ms = now + slow[selected].period;
			cache.pending = selected;
			cache.wan_allowed = selected == 'context' && allow.wan == true;
			cache.ticket = now;
			cache.next_ms = now + 5000;
		}
	}
	if ((renewed || selected != null) && !store(extras_path, cache)) selected = null;
	if (guard) guard.close();
	if (selected != null) launch(selected, now);
	for (let key, group in cache.groups) {
		if (!allow[slow[key]?.access]) continue;
		for (let topic, event in group.events ?? {})
			if (event.observed_at_ms <= now && now-event.observed_at_ms < event.ttl_ms)
				frame.extras[topic] = event;
		let s = group.sample;
		if (!s || s.observed_at_ms > now || now - s.observed_at_ms >= s.ttl_ms) continue;
		if (key == 'context') {
			if (s.data.wan && !allow.wan)
				frame.context = { observed_at_ms:s.observed_at_ms, ttl_ms:s.ttl_ms, data:{qos:s.data.qos} };
			else if (!s.data.wan || same_connection(s.data.wan,connection(bus))) frame.context = s;
		} else for (let topic, data in s.data) {
			if (topic == 'radio.measurements' && frame.sample && frame.sample.observed_at_ms >= s.completed_at_ms) {
				for (let c in data.carriers ?? []) {
					let track = frame.sample.carrier_tracks?.[c.rat + ':' + c.rat_index];
					if (track && track.since <= s.observed_at_ms) c.carrier_key = track.key;
				}
			}
			frame.extras[topic] = { observed_at_ms:s.observed_at_ms,
				fresh_ms:slow[key].fresh ?? s.ttl_ms, ttl_ms:s.ttl_ms, data };
		}
	}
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
	let result = { observed_at_ms:observed, ttl_ms:60000, rat:data.rat, operator:data.operator };
	if (data.format == '2' && match(data.operator ?? '', /^\d{5,6}$/)) {
		result.plmn = data.operator;
		result.mcc = substr(data.operator, 0, 3);
		result.mnc = substr(data.operator, 3);
	}
	return result;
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
			if (data) {
				let sample = { observed_at_ms:start, data };
				if (kind == 'radio') sample.carrier_tracks = carrier_tracks(data,cached.sample,start);
				cached.sample = sample;
			} else if (cached.sample) delete cached.sample.carrier_tracks;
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

function render(kind, bus, allow, launch) {
	let frame = latest(kind, bus);
	if (kind == 'host' && frame.sample) {
		let d = frame.sample.data;
		frame.sample.data = {
			system: allow.system ? d.system : null,
			resources: allow.resources ? { cpu_percent: d.cpu?.percent, temperature_c: d.soc ? d.soc.mc / 1000.0 : null } : null,
			link: allow.link ? d.link : null
		};
	}
	if (kind == 'radio') {
		supplements(frame, bus, allow, launch ?? launch_worker);
		if (frame.sample) delete frame.sample.carrier_tracks;
		frame.now_ms = now_ms();
		if (frame.boot_id != line('/proc/sys/kernel/random/boot_id') || frame.modem_generation != generation()) {
			frame.boot_id = line('/proc/sys/kernel/random/boot_id');
			frame.modem_generation = generation();
			frame.sample = frame.context = null;
			frame.extras = {};
		} else if (frame.sample && frame.now_ms - frame.sample.observed_at_ms >= frame.ttl_ms)
			frame.sample = null;
		let neighbors = frame.sample?.data?.nr_neighbors;
		if (type(neighbors) == 'array') {
			frame.extras['radio.nr_neighbors'] = { observed_at_ms:frame.sample.observed_at_ms,
				ttl_ms:frame.ttl_ms, data:{neighbors} };
			delete frame.sample.data.nr_neighbors;
		}
	}
	frame.registration = allow.registration ? registration(frame.modem_generation, frame.now_ms) : null;
	return frame;
}

return { render, collect };
