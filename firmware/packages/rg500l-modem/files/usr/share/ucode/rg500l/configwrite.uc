// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';

// The target fs module exposes musl's strerror(ENOENT) through fs.error().
const notFound = 'No such file or directory';

function sameInode(a,b) {
	return a.inode === b.inode && a.dev.major === b.dev.major && a.dev.minor === b.dev.minor;
}
function run(args) {
	let p=fs.popen(args,'r');
	return p && p.close() === 0;
}

// expected is the exact committed input that was parsed, or null for absence.
// Cooperates with libuci's revalidated target inode lock. Do not call UCI,
// fw4 or tc while holding this lock. An out-of-protocol raw rename is not a
// cooperating writer. A post-publication sync error is reported as such.
export function commitFile(path, expected, next) {
	let result={ok:false,error:'storage',published:false}, old, out, tmp, name, target, st;
	if (type(path)!='string' || substr(path,0,1)!='/' ||
	    (expected!==null && type(expected)!='string') || type(next)!='string') return result;
	try {
		if (expected !== null) {
			while (true) {
				old=fs.open(path,'r+');
				if (!old) {
					if (fs.error()===notFound && !fs.lstat(path) && fs.error()===notFound)
						result.error='stale';
					die('open');
				}
				if (!old.lock('x')) die('lock');
				st=fs.stat('/proc/self/fd/'+old.fileno());
				if (!st || st.type!='file') die('fd stat');
				target=fs.realpath(path);
				let current=target && fs.stat(target);
				if (!current || current.type!='file') die('target stat');
				if (sameInode(st,current)) break;
				old.close(); old=null;
			}
			let matched=st.size===length(expected);
			if (matched && st.size) {
				let raw=old.read(st.size);
				if (type(raw)!='string' || length(raw)!==st.size) die('read');
				matched=raw===expected;
			}
			if (!matched) { result.error='stale'; die('changed'); }
		} else {
			if (fs.lstat(path)) { result.error='stale'; die('present'); }
			if (fs.error()!==notFound) die('lookup');
			let parent=fs.realpath(fs.dirname(path));
			if (!parent) die('parent');
			target=parent+'/'+fs.basename(path);
		}
		let parent=fs.dirname(target);
		tmp=fs.mkdtemp(parent+'/.uci-write-XXXXXX');
		if (!tmp) die('temp');
		name=tmp+'/value';
		out=fs.open(name,'w+',0600);
		if (!out || !out.lock('x') || out.write(next)!==length(next) || out.flush()!==true ||
		    (st && !fs.chmod(name,st.mode)) || !run(['fsync',name])) die('sync');
		if (old) {
			if (!fs.rename(name,target)) die('rename');
		} else if (!run(['ln','-T',name,target])) {
			if (fs.lstat(target)) result.error='stale';
			die('create');
		}
		result.published=true;
		if (run(['fsync',parent])) result={ok:true,published:true};
	} catch {}
	if (name) fs.unlink(name);
	if (tmp) fs.rmdir(tmp);
	if (out) out.close();
	if (old) old.close();
	return result;
}
