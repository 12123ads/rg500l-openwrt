// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';

// Old writers passed JSON arrays through awk -v, which unescaped quotes
// inside CC labels. Keep the independently valid counters, sensors and
// optional array on those rows. The RAM ring and its ledger stay intact.
function recovered(line) {
	let meter = match(line, /(,"boot_rx":"[0-9]{1,32}","boot_tx":"[0-9]{1,32}")}$/);
	if (meter) line = substr(line,0,length(line)-length(meter[0])) + '}';
	let cells = index(line, ',"cells":'), carriers = index(line, ',"carriers":');
	let first = cells >= 0 ? cells : carriers;
	if (first < 0) return null;
	let row;
	try { row = json(substr(line,0,first) + (meter ? meter[1] : '') + '}'); } catch { return null; }
	for (let item in [['cells',cells,carriers >= 0 ? carriers : length(line)-1],
	                  ['carriers',carriers,length(line)-1]]) {
		if (item[1] < 0) continue;
		let begin = item[1] + length(item[0]) + 4;
		try {
			let data = json(substr(line,begin,item[2]-begin));
			if (type(data) == 'array') row[item[0]] = data;
		} catch {}
	}
	return row;
}

let file = fs.open(ARGV[0]);
if (!file) exit(1);
let header = file.read('line');
if (header) print(header);
for (let line = file.read('line'); line; line = file.read('line')) {
	try { json(line); print(line); }
	catch {
		let row = recovered(trim(line));
		if (row) printf('%J\n',row);
	}
}
file.close();
