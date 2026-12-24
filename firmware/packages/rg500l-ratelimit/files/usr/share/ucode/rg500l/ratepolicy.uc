'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
import { clock, validWindow, overlap, windowAt } from 'rg500l.window';
import { configPath, runtime, fail, digest } from 'rg500l.rateio';

const pkg = 'rg_ratelimit';
const daysOfWeek = [1, 2, 3, 4, 5, 6, 7];

function window(r) {
	return length(r.days) ? { all_day:false, days:r.days, start:r.start, end:r.end } :
		{ all_day:true, days:daysOfWeek, start:'', end:'' };
}

export function normalize(enabled, rows) {
	if (type(enabled) != 'bool' || type(rows) != 'array' || length(rows) > 64) fail('invalid');
	let rules = [];
	for (let row in rows) {
		if (type(row) != 'object' || length(keys(row)) != 7 ||
		    (row.network !== 'lan' && row.network !== 'usb') || type(row.mac) != 'string' ||
		    length(row.mac) != 17 || !match(row.mac, /^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$/) ||
		    (int(substr(row.mac, 0, 2), 16) & 1) || row.mac == '00:00:00:00:00:00' ||
		    type(row.days) != 'array' || type(row.start) != 'string' || type(row.end) != 'string') fail('invalid');
		for (let rate in [row.up_kbit, row.down_kbit])
			if (type(rate) != 'int' || rate < 0 || rate > 10000000) fail('invalid');
		if (!row.up_kbit && !row.down_kbit) fail('invalid');
		let days = [];
		for (let day in row.days) {
			if (type(day) != 'int' || day < 1 || day > 7 || index(days, day) >= 0) fail('invalid');
			push(days, day);
		}
		sort(days);
		let r = { network:row.network, mac:lc(row.mac), up_kbit:row.up_kbit, down_kbit:row.down_kbit,
			days, start:row.start, end:row.end };
		if ((!length(days) && (r.start != '' || r.end != '')) || !validWindow(window(r))) fail('invalid');
		for (let old in rules)
			if (old.network == r.network && old.mac == r.mac &&
			    ((old.up_kbit && r.up_kbit) || (old.down_kbit && r.down_kbit)) && overlap(window(old), window(r)))
				fail('invalid');
		push(rules, r);
	}
	return { enabled, rules };
}

function number(s) {
	return type(s) == 'string' && match(s, /^(0|[1-9][0-9]{0,7})$/) ? int(s) : null;
}

export function readPolicy() {
	let revision = digest(configPath), u = cursor();
	if (!u || !u.load(configPath) || u.get(pkg, 'main') != 'policy') fail('storage');
	let enabled = u.get(pkg, 'main', 'enabled') ?? '0', rows = [];
	if (enabled !== '1' && enabled !== '0') fail('invalid');
	u.foreach(pkg, 'rule', s => {
		let days = s.day ?? [];
		if (type(days) != 'array') days = [days];
		push(rows, { network:s.network, mac:s.mac, up_kbit:number(s.up_kbit), down_kbit:number(s.down_kbit),
			days:map(days, d => number(d)), start:s.start ?? '', end:s.end ?? '' });
	});
	if (digest(configPath) !== revision) fail('stale');
	return { ...normalize(enabled === '1', rows), revision };
}

// Work on a private copy of the absolute committed file. Native UCI preserves
// unrelated sections. No default savedir or pending CLI/LuCI delta is committed.
export function renderPolicy(policy, raw) {
	let tmp = fs.mkdtemp(runtime + '/uci-XXXXXX');
	if (!tmp) fail('storage');
	let path = tmp + '/' + pkg, result = null;
	try {
		if (fs.writefile(path, raw) != length(raw)) fail('storage');
		let base = digest(path);
		let u = cursor(tmp, tmp, '');
		if (!u || !u.load(path) || !u.set(pkg, 'main', 'enabled', policy.enabled ? '1' : '0')) fail('storage');
		let old = [];
		u.foreach(pkg, 'rule', s => push(old, s['.name']));
		for (let name in old) if (!u.delete(pkg, name)) fail('storage');
		for (let r in policy.rules) {
			let s = u.add(pkg, 'rule');
			if (!s) fail('storage');
			for (let k in ['network','mac','up_kbit','down_kbit'])
				if (!u.set(pkg, s, k, '' + r[k])) fail('storage');
			if (length(r.days) && (!u.set(pkg, s, 'day', map(r.days, d => '' + d)) ||
			    !u.set(pkg, s, 'start', r.start) || !u.set(pkg, s, 'end', r.end))) fail('storage');
		}
		if (!u.commit(pkg)) fail('storage');
		let data = fs.readfile(path, 131073);
		if (data != null && length(data) <= 131072) result = { base, data, revision:digest(path) };
	} catch {}
	fs.unlink(path);
	fs.rmdir(tmp);
	if (!result) fail('storage');
	return result;
}

export function currentRules(policy) {
	let moment = length(policy.rules) ? clock() : null, waiting = false, clients = {};
	for (let i = 0; i < length(policy.rules); i++) {
		let r = policy.rules[i], id = r.network + '/' + r.mac;
		clients[id] ??= { network:r.network, mac:r.mac, minor:i+1, up:0, down:0, rows:0 };
		if (!windowAt(window(r), moment)) {
			if (!moment?.trusted && length(r.days)) waiting = true;
			continue;
		}
		if (r.up_kbit) clients[id].up = r.up_kbit;
		if (r.down_kbit) clients[id].down = r.down_kbit;
		clients[id].rows++;
	}
	return { clients:filter(values(clients), c => c.up || c.down), waiting };
}
