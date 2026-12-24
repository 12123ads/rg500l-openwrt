'use strict';
import * as fs from 'fs';
import { command, checked, query, put, runtime, fail } from 'rg500l.rateio';

const table = 'rg500l_ratelimit';
function nft(args) {
	let value = query(['nft','-j','-s',...args]).nftables;
	if (type(value) != 'array') fail('apply');
	return filter(value, item => !item.metainfo);
}
export function flowCheck(devices, active) {
	let own = false, names = [...devices];
	for (let dev in fs.lsdir('/sys/class/net/br-lan/brif') ?? []) push(names, dev);
	for (let r in nft(['list','flowtables'])) {
		let f = r.flowtable;
		if (!f) continue;
		if (f.family == 'inet' && f.table == 'fw4' && f.name == 'ft') { own = true; continue; }
		if (!active) continue;
		let devs = f.dev ?? f.devices;
		if (type(devs) == 'string') devs = [devs];
		if (type(devs) != 'array' || !length(devs)) fail('conflict');
		for (let dev in devs)
			if (type(dev) != 'string' || index(names,dev) >= 0 || match(dev,/^ccmni[0-9]+$|[*?]/)) fail('conflict');
	}
	return own;
}

export function priorityConflicts(devices) {
	let relevant = [...devices];
	for (let n in fs.lsdir('/sys/class/net/br-lan/brif') ?? []) push(relevant,n);
	// A second writer of skb priority can select one of our classes or
	// replace the one just assigned. Unqualified and dynamic selectors
	// are ambiguous. Leave those administrators' policies untouched.
	let data = query(['nft','-j','-s','-t','list','ruleset']).nftables;
	if (type(data) != 'array') fail('apply');
	for (let row in data) {
		let r = row.rule;
		if (!r || (r.family == 'inet' && r.table == table)) continue;
		let sets = false, disjoint = false;
		for (let e in r.expr ?? []) {
			if (e.mangle?.key?.meta?.key == 'priority') sets = true;
			let m = e.match, key = m?.left?.meta?.key, name = m?.right;
			if (m?.op == '==' && (key == 'iifname' || key == 'oifname') && type(name) == 'string' &&
			    !match(name,/[*?]/) && index(relevant,name) < 0 && !match(name,/^ccmni[0-9]+$/)) disjoint = true;
		}
		if (sets && !disjoint) fail('conflict');
	}
}

export function requireFirewall() {
	if (trim(fs.readfile('/usr/share/firewall4/rg500l-ratelimit.abi') ?? '') !== '2') fail('conflict');
}

export function acceleration(s, enabled, devices, record) {
	if (!enabled) {
		// fw4 can suppress admission at boot before the limiter records any state.
		let verify = ['env','RG500L_RATE_COMMITTED=1','ucode','/usr/share/firewall4/rg500l-offload-check.uc'];
		let pending = runtime+'/reload-after-remove';
		if (command(verify).rc !== 0) {
			if (!fs.lstat(pending)) put(pending,'1\n');
			if (!s.masked) { s.masked=true; record(); }
			checked(['env','RG500L_RATE_COMMITTED=1','fw4','reload']);
			checked(verify);
		}
		if (s.masked) { s.masked=false; record(); }
		if (fs.lstat(pending) && !fs.unlink(pending)) fail('storage');
		return;
	}
	requireFirewall();
	if (flowCheck(devices,true) || !s.masked) {
		s.masked = true; record();
		checked(['env','RG500L_RATE_COMMITTED=1','fw4','reload']);
		if (flowCheck(devices,true)) fail('apply');
	}
}

function actualTable() {
	for (let row in nft(['list','tables']))
		if (row.table?.family == 'inet' && row.table?.name == table)
			return nft(['list','table','inet',table]);
	return null;
}

function canonical(v) {
	if (type(v) == 'array') return map(v, part => canonical(part));
	if (type(v) != 'object') return v;
	let result = {};
	for (let k in sort(keys(v))) result[k] = canonical(v[k]);
	return result;
}
function signature(rows, handles) {
	if (!rows) return null;
	let copy = [];
	for (let row in rows) for (let kind, attrs in row) {
		let value = { ...attrs }, item = {};
		if (!handles) delete value.handle;
		item[kind] = value;
		push(copy,item);
	}
	return sprintf('%J',canonical(copy));
}

export function verifyTable(s, record) {
	let actual = actualTable(), sig = signature(actual,true);
	if (sig === (s.table?.sig ?? null)) return;
	if (s.table?.next && signature(actual,false) === s.table.next.expected) {
		s.table = actual ? { sig, rules:s.table.next.rules } : null;
		record(); return;
	}
	fail('conflict');
}

function uploadRules(wan,clients) {
	let rules = [];
	for (let c in clients) {
		if (!c.up) continue;
		let expr = [];
		for (let pair in [['iifname',c.network == 'lan' ? 'br-lan' : 'usb0'],['oifname',wan]]) {
			push(expr,{match:{op:'==',left:{meta:{key:pair[0]}},right:pair[1]}});
		}
		push(expr,{match:{op:'==',left:{payload:{protocol:'ether',field:'saddr'}},right:c.mac}});
		// The inet forward hook carries both routed IP families.
		push(expr,{mangle:{key:{meta:{key:'priority'}},value:'7a01:'+sprintf('%x',c.minor)}});
		push(rules,{rule:{family:'inet',table,chain:'upload',expr}});
	}
	return rules;
}

export function replaceRules(s, rules, record) {
	verifyTable(s,record);
	let wanted = sprintf('%J',rules);
	if ((!length(rules) && !s.table) || (wanted == s.table?.rules && !s.table?.next)) return;
	let rows = [], ops = [];
	if (s.table?.sig) push(ops,{'delete':{table:{family:'inet',name:table}}});
	if (length(rules)) {
		let token = trim(fs.readfile('/proc/sys/kernel/random/uuid') ?? '');
		if (!match(token,/^[a-f0-9-]{36}$/)) fail('storage');
		push(rows,{table:{family:'inet',name:table,comment:'rg500l-'+token}});
		push(rows,{chain:{family:'inet',table,name:'upload',type:'filter',hook:'forward',prio:-149,policy:'accept'}});
		for (let rule in rules) push(rows,rule);
		for (let row in rows) push(ops,{add:row});
	}
	if (!length(ops)) { s.table = null; record(); return; }
	s.table ??= { sig:null, rules:'' };
	s.table.next = {expected:signature(length(rows) ? rows : null,false),rules:wanted}; record();
	let file = runtime + '/classify.nft';
	put(file,sprintf('%J\n',{nftables:ops}));
	let rc = command(['nft','-j','-f',file]).rc;
	fs.unlink(file);
	if (rc !== 0) fail('apply');
	verifyTable(s,record);
	if (s.table?.next) fail('apply');
}

export function classifier(s,wan,clients,record) { replaceRules(s,uploadRules(wan,clients),record); }

export function releaseTable(s, record) {
	if (!s.table) return;
	if (!actualTable()) { s.table = null; record(); return; }
	classifier(s,null,[],record);
}
