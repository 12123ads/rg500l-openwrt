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
const raw = fs.readfile(path);
if (raw == null) die('Could not read uhttpd configuration');

// As in the board configuration writer, work on the committed file without
// importing another user's pending changes. Commit only if it is still current.
function update(tmp) {
	const copy = tmp + '/uhttpd';
	if (fs.writefile(copy, raw) != length(raw)) die('Could not stage uhttpd configuration');
	let u = cursor(tmp, tmp, '');
	if (!u.load(copy) || u.get('uhttpd', 'main') != 'uhttpd') die('Missing uhttpd.main');
	let current = u.get('uhttpd', 'main', 'index_page');
	let old = type(current) == 'array' ? current : map(match(current ?? '', /\S+/g) ?? [], word => word[0]);
	let pages = filter(old, page => page != entry);
	if (action == 'install') unshift(pages, entry);
	if (join('\n', old) == join('\n', pages)) return;

	let changed = length(pages)
		? u.set('uhttpd', 'main', 'index_page', type(current) == 'array' ? pages : join(' ', pages))
		: u.delete('uhttpd', 'main', 'index_page');
	if (!changed || !u.commit('uhttpd')) die('Could not set uhttpd index');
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
