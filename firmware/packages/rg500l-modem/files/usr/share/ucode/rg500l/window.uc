// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';

const hhmm = /^([01][0-9]|2[0-3]):[0-5][0-9]$/;
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;

export function clock() {
	let wall = time(), boot = trim(fs.readfile('/proc/sys/kernel/random/boot_id') ?? '');
	let uptime = int(split(trim(fs.readfile('/proc/uptime') ?? ''), '.')[0]);
	let floor = fs.stat('/rom/etc/openwrt_release')?.mtime, stamp = null;
	try { stamp = json(fs.readfile('/tmp/rg500l/clock-trust.json') ?? 'null'); } catch {}
	let trusted = !!(type(uptime) == 'int' && uptime >= 0 && match(boot, uuid) && stamp?.boot === boot &&
		(stamp.source == 'rtc' || stamp.source == 'ntp') && type(floor) == 'int' && floor > 0 && wall >= floor);
	return { trusted, source:trusted ? stamp.source : null, boot, wall, uptime };
}

export function validWindow(w) {
	if (type(w) != 'object' || type(w.days) != 'array' || !length(w.days) || length(w.days) > 7 ||
	    type(w.all_day) != 'bool') return false;
	let seen = {};
	for (let d in w.days) {
		if (type(d) != 'int' || d < 1 || d > 7 || seen[d]) return false;
		seen[d] = true;
	}
	if (w.all_day) return w.start === '' && w.end === '';
	return type(w.start) == 'string' && type(w.end) == 'string' && length(w.start)==5 && length(w.end)==5 &&
		!!match(w.start, hhmm) && !!match(w.end, hhmm) && w.start != w.end;
}

function minutes(s) { return int(substr(s,0,2)) * 60 + int(substr(s,3,2)); }
function span(w) {
	if (w.all_day) return [0,1440];
	let start = minutes(w.start), end = minutes(w.end);
	return [start, end > start ? end : end + 1440];
}

export function overlap(a, b) {
	if (!validWindow(a) || !validWindow(b)) return false;
	let x = span(a), y = span(b);
	for (let i in a.days) for (let j in b.days) {
		let base = (j-i)*1440;
		for (let shift in [-10080,0,10080])
			if (x[0] < base + shift + y[1] && base + shift + y[0] < x[1]) return true;
	}
	return false;
}

export function nonOverlapping(rules) {
	let intervals=[];
	for (let w in rules) {
		if (!validWindow(w)) return false;
		let b=span(w);
		for (let day in w.days) {
			let base=(day-1)*1440, a=base+b[0], end=base+b[1];
			push(intervals,[a,end>10080?10080:end]);
			if (end>10080) push(intervals,[0,end-10080]);
		}
	}
	sort(intervals,(a,b)=>a[0]-b[0]);
	for (let i=1;i<length(intervals);i++) if (intervals[i][0]<intervals[i-1][1]) return false;
	return true;
}

function civil(day, offset) {
	return gmtime(timegm({year:day.year,mon:day.mon,mday:day.mday+offset,hour:12}));
}
function boundary(day, minute) {
	let d=civil(day,int(minute/1440)), spec={year:d.year,mon:d.mon,mday:d.mday,
		hour:int((minute%1440)/60),min:minute%60,sec:0};
	let target=timegm(spec), exact=null, before=null, after=null;
	for (let dst in [0,1]) {
		let epoch=timelocal({...spec,isdst:dst});
		if (type(epoch)!='int') continue;
		let wall=timegm(localtime(epoch));
		if (wall==target && (exact==null || epoch<exact)) exact=epoch;
		if (wall<target) before=epoch;
		if (wall>target) after=epoch;
	}
	// Use the first occurrence of an ambiguous boundary. A skipped wall
	// minute lands at the spring-forward transition, not an hour later.
	if (exact!=null) return exact;
	if (before!=null && after!=null && before<after) {
		while (after-before>1) {
			let mid=before+int((after-before)/2);
			if (timegm(localtime(mid))<target) before=mid; else after=mid;
		}
		return after;
	}
	return timelocal({...spec,isdst:-1});
}

function occurrence(w, c, today, offset) {
	let day=civil(today,offset), bounds=span(w);
	let start=boundary(day,bounds[0]), end=boundary(day,bounds[1]);
	if (type(start)!='int' || type(end)!='int') return null;
	return {start_epoch:start,start_day:sprintf('%04d-%02d-%02d',day.year,day.mon,day.mday),
		end_epoch:end,end_uptime:c.uptime+(end-c.wall)};
}
export function windowAt(w, c) {
	if (!validWindow(w)) return null;
	if (!c?.trusted) return w.all_day && length(w.days)==7 ?
		{start_day:null,end_epoch:null,end_uptime:null} : null;
	let today=localtime(c.wall);
	for (let offset in [0,-1]) {
		let weekday=((today.wday-1+offset+7)%7)+1;
		if (index(w.days,weekday)<0) continue;
		let win=occurrence(w,c,today,offset);
		if (win && win.start_epoch<=c.wall && c.wall<win.end_epoch)
			return {start_day:win.start_day,end_epoch:win.end_epoch,end_uptime:win.end_uptime};
	}
	return null;
}

export function lastEnded(w, c) {
	if (!c?.trusted || !validWindow(w)) return null;
	let t = localtime(c.wall);
	for (let back = 0; back <= 8; back++) {
		let wd = ((t.wday - 1 - back + 14) % 7) + 1;
		if (index(w.days,wd) < 0) continue;
		let win = occurrence(w,c,t,-back);
		if (win && win.end_epoch <= c.wall) return win.start_day;
	}
	return null;
}
