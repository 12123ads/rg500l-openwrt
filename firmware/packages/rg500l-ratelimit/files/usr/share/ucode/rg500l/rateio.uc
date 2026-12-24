'use strict';
import * as fs from 'fs';

export const runtime = '/tmp/rg500l/ratelimit';
export const configPath = '/etc/config/rg_ratelimit';

export function fail(code) { die('rg-rate-' + code); }
export function errorCode(e) {
	let m = match(e?.message ?? '', /rg-rate-(invalid|stale|busy|conflict|apply|storage)/);
	return m ? m[1] : 'apply';
}

export function command(args, limit) {
	let p = fs.popen(['timeout', '-s', 'KILL', '15', ...args], 'r');
	if (!p) return { rc:-1, data:'' };
	let n = limit ?? 524288, data = p.read(n + 1) ?? '', rc = p.close();
	return { data, rc:length(data) <= n ? rc : -1 };
}
export function checked(args) {
	let r = command(args);
	if (r.rc !== 0) {
		warn(sprintf('rg500l-ratelimit: %s %s exited %s\n', args[0], args[1], r.rc));
		fail('apply');
	}
	return r.data;
}
export function query(args) {
	let raw = checked(args);
	try { return json(raw); }
	catch { fail('apply'); }
}
export function mkdir(path) {
	if (fs.mkdir(path, 0700) || fs.lstat(path)?.type == 'directory') return;
	fail('storage');
}
// Ephemeral manager state only. UCI files go through configwrite.commitFile.
export function put(path, data) {
	if (index(path,runtime+'/') !== 0) fail('storage');
	let tmp = fs.mkdtemp(fs.dirname(path) + '/.rg-rate-XXXXXX');
	if (!tmp) fail('storage');
	let name = tmp + '/value', f = fs.open(name, 'w', 0600);
	let written = f ? f.write(data) : null, closed = f ? f.close() : false;
	let ok = written == length(data) && closed === true && fs.rename(name, path);
	if (!ok) fs.unlink(name);
	fs.rmdir(tmp);
	if (!ok) fail('storage');
}
export function loadJSON(path, fallback) {
	let raw = fs.readfile(path, 1048577);
	if (raw == null && !fs.lstat(path)) return fallback;
	if (raw == null || length(raw) > 1048576) fail('storage');
	try { return json(raw); }
	catch { fail('storage'); }
}
export function digest(path) {
	let r = command(['sha256sum', path], 4096);
	let m = match(r.data, /^([0-9a-f]{64})  /);
	if (r.rc !== 0 || !m) fail('storage');
	return m[1];
}
