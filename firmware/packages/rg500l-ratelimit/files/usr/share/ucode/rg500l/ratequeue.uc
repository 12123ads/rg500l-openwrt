'use strict';
import * as fs from 'fs';
import { command, checked, query, put, runtime, fail, errorCode } from 'rg500l.rateio';
import { defaultsOf, identicalDefaults, replayable, restoreDefaults } from 'rg500l.ratedefault';

export function identity(dev) {
	let base = '/sys/class/net/' + dev;
	let idx = trim(fs.readfile(base + '/ifindex') ?? ''), qlen = trim(fs.readfile(base + '/tx_queue_len') ?? '');
	return match(idx, /^[1-9][0-9]*$/) && match(qlen, /^[0-9]+$/) ? { idx:int(idx), qlen:int(qlen) } : null;
}

function majorOf(p) { return p.up ? '7a01' : '7a02'; }
function cid(p, c) { return majorOf(p) + ':' + sprintf('%x', c.minor); }
function pref(c, ipv6) { return 100 + 2*c.minor + (ipv6 ? 1 : 0); }

function snapshot(p) {
	let q = query(['tc','-d','-j','qdisc','show','dev',p.dev]);
	if (type(q) != 'array') fail('apply');
	let root = false, rootKind = null, rootHandle = null;
	for (let row in q) {
		// Both values change as unrelated traffic uses the default lane.
		delete row.refcnt;
		if (row.options) delete row.options.direct_packets_stat;
		if (row.root) { rootKind = row.kind; rootHandle = row.handle; root = row.kind == 'htb' && row.handle == majorOf(p)+':'; }
	}
	let classes = root ? query(['tc','-d','-j','class','show','dev',p.dev]) : [];
	if (type(classes) != 'array') fail('apply');
	let rootBlock = root || rootKind == 'fq_codel', blocks = {};
	if (!match(p.dev,/^[a-zA-Z0-9_.-]{1,15}$/)) fail('conflict');
	for (let c in classes) {
		if (c.class != 'htb' || !match(c.handle ?? '',/^[0-9a-f]+:[0-9a-f]+$/)) fail('conflict');
		blocks[c.handle] = true;
	}
	for (let row in q) if (!row.root && row.kind == 'fq_codel' && row.handle != '0:') {
		if (!match(row.handle ?? '',/^[0-9a-f]+:$/)) fail('conflict');
		blocks[row.handle] = true;
	}
	let names=sort(keys(blocks)), filters=[], rootChains=[], children={};
	if (rootBlock || length(names)) {
		let lines=[];
		if (rootBlock) {
			if (!match(rootHandle ?? '',/^[0-9a-f]+:$/)) fail('conflict');
			// tc's "root" selector does not dump the block on handle X:.
			let selector=rootHandle=='0:' ? '' : ' parent '+rootHandle;
			for (let op in ['filter','chain']) push(lines,op+' show dev '+p.dev+selector);
		}
		for (let parent in names) for (let op in ['filter','chain'])
			push(lines,op+' show dev '+p.dev+' parent '+parent);
		let file=runtime+'/inspection.batch';
		put(file,join('\n',lines)+'\n');
		let res=command(['tc','-d','-j','-batch',file]);
		fs.unlink(file);
		if (res.rc !== 0) fail('conflict');
		let records=split(trim(res.data),'\n'), i=0;
		if (length(records) != length(lines)) fail('apply');
		if (rootBlock) { filters=json(records[i++]); rootChains=json(records[i++]); }
		for (let parent in names) {
			let f=json(records[i++]), chains=json(records[i++]);
			if (length(f) || length(chains)) children[parent]={ filters:f, chains };
		}
	}
	// flower owns an ifindex. A renamed ingress is printed under its new
	// name, and a vanished ingress is omitted by fl_dump(). Canonicalize
	// those two kernel representations to the original, recorded spelling.
	if (!p.up && p.wanIndex && identity(p.wan)?.idx !== p.wanIndex) {
		let present = false;
		for (let n in fs.lsdir('/sys/class/net') ?? [])
			if (identity(n)?.idx === p.wanIndex) { present = true; break; }
		for (let f in filters) if (f.options && (f.options.indev ?
		    identity(f.options.indev)?.idx === p.wanIndex : !present)) f.options.indev = p.wan;
	}
	return { q, classes, filters, rootChains, children };
}

function nativeDefault(s) {
	if (!length(s.q) || length(s.filters) || length(s.rootChains) || length(keys(s.children))) return false;
	for (let r in s.q)
		if (r.handle != '0:' || index(['noqueue','mq','fq_codel','pfifo_fast','fq'], r.kind) < 0) return false;
	for (let r in s.classes) if (r.class != 'mq') return false;
	return true;
}

// An interrupted tc batch may have installed a strict subset of the plan.
// Only adopt that prefix when every visible class, classifier and queue is ours.
function matches(p, s, complete) {
	let root = majorOf(p) + ':', classes = {}, filters = {}, installed = 0;
	if (length(keys(s.children)) || length(filter(s.rootChains, chain => chain.chain !== 0))) return false;
	if (length(s.q) != 1 || s.q[0].kind != 'htb' || s.q[0].handle != root || !s.q[0].root ||
	    int(s.q[0].options?.default ?? -1) !== 0) return false;
	for (let c in p.clients) classes[cid(p,c)] = c;
	for (let r in s.classes) {
		let c = classes[r.handle];
		if (!c || r.class != 'htb' || !r.root || r.rate !== c.rate*125 || r.ceil !== c.rate*125 ||
		    r.quantum !== min(200000,max(1000,int(c.rate*125/10))) || (r.prio ?? 0) != 0) return false;
	}
	for (let c in p.clients) if (!p.up) for (let v6 in [false,true]) filters[pref(c,v6)] = c;
	for (let f in s.filters) {
		let c = filters[f.pref], v6 = f.protocol == 'ipv6';
		if (!c || f.kind != 'flower' || (f.protocol != 'ip' && !v6) ||
		    f.pref != pref(c,v6) || (f.chain ?? 0) != 0) return false;
		if (!f.options) continue; // tc emits one classifier header per preference.
		let o = f.options;
		if (o.indev != p.wan || o.classid != cid(p,c) || !o.skip_hw || o.actions ||
		    lc(o.keys?.dst_mac ?? '') != c.mac || o.keys?.eth_type != (v6 ? 'ipv6' : 'ipv4') ||
		    length(keys(o.keys)) != 2) return false;
		installed++;
	}
	return !complete || (length(s.classes) == length(p.clients) && installed == length(keys(filters)));
}

function sign(s) {
	// Kernel JSON lists are stable per device. Ignore ordering between independent
	// classes and filter heads, but retain their complete options and identifiers.
	let child = map(sort(keys(s.children)), parent => [parent,s.children[parent]]);
	return sprintf('%J', map([s.q,s.classes,s.filters,s.rootChains,child], a => sort(map(a, x => sprintf('%J', x)))));
}

function live(o) {
	let id = identity(o.plan.dev);
	return id && id.idx === o.idx ? id : null;
}

function samePlan(o,p) {
	return o && p && o.phase == 'owned' && live(o) && sprintf('%J',p) == sprintf('%J',o.plan);
}

function checkOwned(o, s) {
	if (o.sig != null && o.sig == sign(s)) return;
	if (o.phase == 'creating' && !length(s.classes) && !length(s.filters) && matches(o.plan,s,false)) return;
	if (o.phase == 'batch' && matches(o.plan,s,false)) return;
	fail('conflict');
}

function nameOf(idx) {
	for (let n in fs.lsdir('/sys/class/net') ?? [])
		if (identity(n)?.idx === idx) return n;
	return null;
}

// A rename keeps the netdev and its qdisc alive. Never discard the receipt
// just because the old name disappeared or now belongs to another ifindex.
export function renamed(owned, record, restored) {
	for (let idx,receipt in restored) {
		if (receipt.dev && identity(receipt.dev)?.idx === int(idx)) continue;
		let name=nameOf(int(idx));
		if (name && receipt.dev) receipt.dev=name;
		else delete restored[idx];
		record();
	}
	for (let dev in keys(owned)) {
		let o = owned[dev];
		if (live(o)) continue;
		let name=nameOf(o.idx);
		if (!name) continue;
		if (owned[name]) fail('conflict');
		delete owned[dev];
		o.plan.dev=name;
		owned[name]=o; record();
	}
}

function available(p, current, restored) {
	if (nativeDefault(current)) return true;
	let receipt=restored[p.idx];
	return receipt?.dev===p.dev && receipt.sig===sign(current) && identicalDefaults(receipt.raw,defaultsOf(p));
}

export function preflight(owned, plans, restored) {
	for (let dev, o in owned) {
		if (!live(o)) continue;
		let s = snapshot(o.plan);
		if ((o.phase == 'creating' || o.phase == 'removing') &&
		    !length(filter(s.q, q => q.root && q.kind=='htb' && q.handle==majorOf(o.plan)+':'))) {
			if (!length(s.filters) && !length(s.rootChains) && !length(keys(s.children)) &&
			    replayable(o,defaultsOf(o.plan))) continue;
			fail('conflict');
		}
		checkOwned(o,s);
	}
	for (let dev,p in plans) {
		if (owned[dev] && live(owned[dev])) continue;
		let id = identity(dev);
		if (!id || id.idx !== p.idx || !available(p,snapshot(p),restored)) fail('conflict');
	}
}

function removeQueue(owned, dev, record, restored) {
	let o=owned[dev], id=live(o);
	if (id) {
		let p=o.plan, current=snapshot(p);
		if (length(filter(current.q, q => q.root && q.kind=='htb' && q.handle==majorOf(p)+':'))) {
			checkOwned(o,current);
			o.phase='removing'; o.sig=sign(current); record();
			checked(['tc','qdisc','del','dev',dev,'root','handle',majorOf(p)+':']);
		}
		else if (o.phase!='removing' && o.phase!='creating') fail('conflict');
		id=live(o);
		if (id) {
			current=snapshot(p);
			if (length(current.filters) || length(current.rootChains) || length(keys(current.children))) fail('conflict');
			if (!nativeDefault(current) && !replayable(o,defaultsOf(p))) fail('conflict');
			if (o.qlenAfter!=null && o.qlenBefore!=o.qlenAfter && id.qlen==o.qlenAfter)
				checked(['ip','link','set','dev',dev,'txqueuelen',''+o.qlenBefore]);
			let actual=restoreDefaults(o,record), final=snapshot(p);
			if (length(final.filters) || length(final.rootChains) || length(keys(final.children))) fail('conflict');
			if (nativeDefault(final)) delete restored[o.idx];
			else restored[o.idx]={dev,raw:actual,sig:sign(final)};
		}
	}
	delete owned[dev]; record();
}

export function releaseQueues(owned, record, restored, keep) {
	let problem = null;
	for (let dev in keys(owned)) {
		let o = owned[dev];
		try {
			if (keep && samePlan(o,keep[dev])) { checkOwned(o,snapshot(o.plan)); continue; }
			// An administrator may already have replaced our root. The
			// replacement owns its own queue length and children.
			if (live(o) && o.phase != 'removing' && o.phase != 'creating') {
				let actual = snapshot(o.plan);
				if (!length(filter(actual.q, r => r.root && r.handle == majorOf(o.plan)+':'))) {
					delete owned[dev]; record(); continue;
				}
			}
			removeQueue(owned,dev,record,restored);
		} catch (e) {
			warn(sprintf('rg500l-ratelimit release %s: %s\n',dev,e.message));
			problem ??= errorCode(e);
		}
	}
	return problem;
}

function addQueue(owned, p, record, restored) {
	let dev=p.dev, id=identity(dev), major=majorOf(p);
	if (!id || id.idx!=p.idx) fail('conflict');
	let current=snapshot(p);
	if (!available(p,current,restored)) fail('conflict');
	let baseline=defaultsOf(p), replayed={};
	for (let pos,q in baseline) if (q.handle) replayed[pos]=q;
	let o={plan:p,idx:id.idx,qlenBefore:id.qlen,qlenAfter:null,phase:'creating',sig:null,baseline,replayed};
	// qdisc_create may change a noqueue device's zero length even when
	// initialization subsequently fails. Acquire that change explicitly.
	if (id.qlen === 0) o.qlenAfter = 1000;
	owned[dev]=o; delete restored[o.idx]; record();
	if (baseline.root.handle) {
		if (sign(snapshot(p))!==sign(current)) fail('conflict');
		checked(['tc','qdisc','del','dev',dev,'root','handle',sprintf('%x:',baseline.root.handle>>16)]);
		if (!nativeDefault(snapshot(p))) fail('conflict');
	}
	if (id.qlen === 0) checked(['ip','link','set','dev',dev,'txqueuelen','1000']);
	let rc = command(['tc','qdisc','add','dev',dev,'root','handle',major+':','htb','default','0']).rc;
	if (rc !== 0) {
		if (live(o) && nativeDefault(snapshot(p))) removeQueue(owned,dev,record,restored);
		fail('conflict');
	}
	id = live(o);
	if (!id) fail('apply');
	o.qlenAfter=id.qlen;
	o.replayed={};
	let empty = snapshot(p);
	if (!matches(p,empty,false) || length(empty.classes) || length(empty.filters)) fail('conflict');
	o.phase = 'batch'; o.sig = sign(empty); record();
	let lines = [];
	for (let c in p.clients) {
		let leaf = cid(p,c), rate = c.rate + 'kbit';
		push(lines, 'class add dev ' + dev + ' parent ' + major + ': classid ' + leaf +
			' htb rate ' + rate + ' ceil ' + rate);
		if (!p.up) for (let v6 in [false,true])
			push(lines, 'filter add dev ' + dev + ' parent ' + major + ': protocol ' + (v6?'ipv6':'ip') +
				' pref ' + pref(c,v6) + ' flower skip_hw indev ' + p.wan + ' dst_mac ' + c.mac + ' classid ' + leaf);
	}
	let file = runtime + '/queue.batch';
	put(file, join('\n', lines) + '\n');
	rc = command(['tc','-batch',file]).rc;
	fs.unlink(file);
	if (!live(o)) fail('apply');
	let actual = snapshot(p);
	if (!matches(p,actual,false)) fail('conflict');
	o.sig = sign(actual); record();
	if (rc !== 0 || !matches(p,actual,true)) {
		warn(sprintf('rg500l-ratelimit incomplete tc batch on %s: rc=%d classes=%d filters=%d expected_clients=%d\n',
			dev,rc,length(actual.classes),length(actual.filters),length(p.clients)));
		fail('apply');
	}
	o.phase = 'owned'; record();
}

export function sameQueues(owned, plans) {
	if (length(keys(owned)) != length(keys(plans))) return false;
	for (let dev,p in plans) if (!samePlan(owned[dev],p)) return false;
	return true;
}

export function queues(owned, plans, record, restored) {
	for (let dev in keys(owned)) {
		let o = owned[dev], p = plans[dev];
		if (samePlan(o,p)) continue;
		removeQueue(owned,dev,record,restored);
	}
	for (let dev,p in plans)
		if (!owned[dev]) addQueue(owned,p,record,restored);
}

export function rewindQueues(owned, plans, record, restored) {
	let problem=releaseQueues(owned,record,restored,plans);
	for (let dev,p in plans) {
		if (identity(dev)?.idx !== p.idx) continue;
		if (owned[dev]) {
			if (!samePlan(owned[dev],p)) problem ??= 'conflict';
			continue;
		}
		try { addQueue(owned,p,record,restored); }
		catch (e) {
			problem ??= errorCode(e);
			if (owned[dev]) {
				try { removeQueue(owned,dev,record,restored); } catch {}
			}
		}
	}
	return problem;
}
