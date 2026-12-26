#!/usr/bin/ucode
// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
import { commitFile } from 'rg500l.configwrite';

const action = ARGV[0];
if (action != 'install' && action != 'remove') die('Expected install or remove');
const path = '/etc/config/uhttpd';
const entry = 'rg500l-webui/index.html';
const rules = '/usr/share/rg500l-webui/uhttpd.json';
const raw = fs.readfile(path);
if (raw == null) die('Could not read uhttpd configuration');

// Both index_page and json_script accept a UCI list or a space-separated option.
function setItem(u, option, item, first) {
	let current = u.get('uhttpd', 'main', option);
	let old = type(current) == 'array' ? current : map(match(current ?? '', /\S+/g) ?? [], word => word[0]);
	let next = filter(old, value => value != item);
	if (action == 'install') {
		if (first) unshift(next, item);
		else push(next, item);
	}
	if (join('\n', old) == join('\n', next)) return false;
	let ok = length(next)
		? u.set('uhttpd', 'main', option, type(current) == 'array' ? next : join(' ', next))
		: u.delete('uhttpd', 'main', option);
	if (!ok) die('Could not set uhttpd ' + option);
	return true;
}

// As in the board configuration writer, work on the committed file without
// importing another user's pending changes. Commit only if it is still current.
function update(tmp) {
	const copy = tmp + '/uhttpd';
	if (fs.writefile(copy, raw) != length(raw)) die('Could not stage uhttpd configuration');
	let u = cursor(tmp, tmp, '');
	if (!u.load(copy) || u.get('uhttpd', 'main') != 'uhttpd') die('Missing uhttpd.main');
	let indexChanged = setItem(u, 'index_page', entry, true);
	let rulesChanged = setItem(u, 'json_script', rules, false);
	if (!indexChanged && !rulesChanged) return;
	if (!u.commit('uhttpd')) die('Could not commit uhttpd configuration');
	let next = fs.readfile(copy);
	if (next == null) die('Could not read updated uhttpd configuration');
	let result = commitFile(path, raw, next);
	if (!result.ok) die('uhttpd configuration: ' + result.error);
}

let tmp = fs.mkdtemp('/tmp/rg500l-webui-XXXXXX');
if (!tmp) die('Could not create private staging directory');
let failure;
try { update(tmp); } catch (e) { failure = e; }
fs.unlink(tmp + '/uhttpd');
fs.rmdir(tmp);
if (failure) die(failure);
