'use strict';
import { checked, query, fail } from 'rg500l.rateio';
const helper = '/usr/libexec/rg500l/rate-qdisc';
const root = 4294967295;

export function defaultsOf(p) {
	let rows = query([helper,'capture',p.dev,''+p.idx]);
	if (type(rows) != 'array' || !length(rows)) fail('conflict');
	let positions = {};
	for (let q in rows) {
		let pos = q.parent == root ? 'root' : ''+(q.parent & 65535);
		if (positions[pos]) fail('conflict');
		positions[pos]=q;
	}
	if (!positions.root || (length(rows)>1 && positions.root.kind!='mq')) fail('conflict');
	return positions;
}
function sameConfig(a,b) {
	return a && b && a.kind===b.kind && a.type===b.type && a.options===b.options;
}
export function identicalDefaults(a,b) {
	if (!a || !b || length(keys(a))!=length(keys(b))) return false;
	for (let pos,q in a)
		if (!sameConfig(q,b[pos]) || q.handle!==b[pos].handle || q.parent!==b[pos].parent) return false;
	return true;
}
export function replayable(o, actual) {
	for (let pos,q in actual) {
		if (!q.handle) continue;
		let mine = o.replayed?.[pos];
		if (!sameConfig(q,mine) || q.handle!==mine.handle || q.parent!==mine.parent) return false;
	}
	return true;
}

export function restoreDefaults(o, record) {
	let p=o.plan, want=o.baseline;
	if (!want?.root) fail('conflict');
	let actual=defaultsOf(p);
	if (!replayable(o,actual)) fail('conflict');
	let positions=['root'], addressLeaves=false;
	for (let pos in keys(want)) if (pos!='root') {
		push(positions,pos);
		if (!sameConfig(want[pos],actual[pos])) addressLeaves=true;
	}
	for (let pos in positions) {
		let q=want[pos], curr=actual[pos];
		// rtnetlink cannot address a child of the implicit zero-handle mq.
		// Give the same root an explicit handle only when a leaf needs replay.
		if (sameConfig(curr,q) && !(pos=='root' && !curr.handle && addressLeaves)) continue;
		if (!curr || curr.handle) fail('conflict');
		let parent = pos=='root' ? root : actual.root.handle + int(pos);
		let handle = pos=='root' ? 0xfffe0000 : int(pos)*65536;
		o.replayed[pos]={...q,parent,handle}; record();
		checked([helper,'restore',p.dev,''+p.idx,''+parent,''+handle,q.kind,''+q.type,q.options]);
		actual=defaultsOf(p);
		if (!sameConfig(actual[pos],q) || actual[pos].handle !== handle || !replayable(o,actual)) fail('conflict');
	}
	if (length(keys(actual))!=length(positions)) fail('conflict');
	return actual;
}
