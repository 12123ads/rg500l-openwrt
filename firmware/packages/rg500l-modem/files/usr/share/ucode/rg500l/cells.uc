// SPDX-License-Identifier: GPL-2.0-only
'use strict';
import * as fs from 'fs';
import { cursor } from 'uci';
import { commitFile } from 'rg500l.configwrite';
import { clock, validWindow, windowAt, lastEnded, nonOverlapping } from 'rg500l.window';

const pkg = 'rg_cell_schedule', configFile = '/etc/config/rg_cell_schedule';
const ledger = '/etc/rg500l/cell-schedule.json', runtimeFault = '/tmp/rg500l/cell-schedule-fault';
const dateRE = /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/;
let problem, lastState;
function fail(code) { problem = code; die(code); }
function answer(fn) {
	problem = null;
	try { return fn(); } catch {
		return {ok:false,phase:'needs_review',error:problem ?? 'state',reason:problem ?? 'state',needs_tick:!!fs.lstat(ledger)};
	}
}
function same(a,b) { return sprintf('%J',a) == sprintf('%J',b); }

function listInput(cells) {
	if (type(cells) != 'array' || length(cells)>64) return null;
	let counts = { LTE:0, NR:0 }, seen = {}, encoded = [length(cells)];
	for (let cell in cells) {
		if (type(cell) != 'object' || length(keys(cell)) != 3 || (cell.rat != 'LTE' && cell.rat != 'NR') ||
		    type(cell.arfcn) != 'int' || type(cell.pci) != 'int') return null;
		let nr = cell.rat == 'NR';
		if (cell.arfcn<1 || cell.arfcn>(nr ? 3279165 : 262143) || cell.pci<0 || cell.pci>(nr ? 1007 : 503) ||
		    ++counts[cell.rat]>32) return null;
		let tuple = sprintf('%d %d %d',nr ? 1 : 0,cell.arfcn,cell.pci);
		if (seen[tuple]) return null;
		seen[tuple] = true; push(encoded,tuple);
	}
	return join(' ',encoded);
}
function sameList(a,b) {
	return a != null && b != null && listInput(a) === listInput(b);
}
function cell(r) { return {rat:r.rat,arfcn:r.arfcn,pci:r.pci}; }
function normalize(rules) {
	if (type(rules) != 'array' || length(rules)>64) fail('invalid');
	let out = [], ids = {};
	for (let r in rules) {
		if (type(r) != 'object' || length(keys(r)) != 8 || type(r.id) != 'string' ||
		    !match(r.id,/^[A-Za-z][A-Za-z0-9_]{0,31}$/) || r.id == 'main' || ids[r.id] ||
		    listInput([cell(r)]) == null || !validWindow(r)) fail('invalid');
		ids[r.id] = true;
		push(out,{ id:r.id, ...cell(r), days:sort(slice(r.days), (a,b)=>a-b),
			all_day:r.all_day, start:r.start, end:r.end });
	}
	if (!nonOverlapping(out)) fail('overlap');
	return out;
}
function integer(s) {
	return type(s)=='string' && match(s,/^(0|[1-9][0-9]{0,9})$/) ? int(s) : null;
}
function knownOptions(section,allowed) {
	for (let key in keys(section))
		if (substr(key,0,1)!='.' && index(allowed,key)<0) return false;
	return true;
}
// libuci parses a pathname. For a save, give it the exact captured bytes
// through an unlinked tmpfs file, even if the committed path changes meanwhile.
function capturedSections(raw) {
	let f = fs.mkstemp('/tmp/rg500l/cell-config-XXXXXX');
	if (!f) fail('save_failed');
	let u = cursor(), name = '' + f.fileno();
	let copied = f.write(raw) === length(raw) && f.flush() === true;
	let loaded = copied && u.load('/proc/self/fd/' + name);
	f.close();
	if (!copied) fail('save_failed');
	if (!loaded) fail('config');
	return u.get_all(name);
}
function config(snapshot) {
	let all;
	if (snapshot != null) {
		snapshot.raw = fs.readfile(configFile);
		if (snapshot.raw !== null) all = capturedSections(snapshot.raw);
	} else {
		let u = cursor();
		if (u.load(configFile)) all = u.get_all(pkg);
	}
	if (!all) {
		if (fs.lstat(configFile)) fail('config');
		return {enabled:false,revision:0,rules:[]};
	}
	let main = all.main, revision = integer(main?.revision ?? '0');
	if (main?.['.type'] != 'schedule' || !knownOptions(main,['revision','enabled']) || revision == null || revision>2147483647 ||
	    (main.enabled !== '0' && main.enabled !== '1')) fail('config');
	let rules = [];
	for (let id, s in all) {
		if (id == 'main') continue;
		if (s['.type'] != 'rule' || s['.anonymous'] ||
		    !knownOptions(s,['rat','pci','arfcn','all_day','start','end','day']) ||
		    (s.all_day !== '0' && s.all_day !== '1')) fail('config');
		let ds = type(s.day)=='array' ? s.day : [s.day], days = [];
		for (let d in ds) push(days,integer(d));
		push(rules,{id,rat:s.rat,arfcn:integer(s.arfcn),pci:integer(s.pci),days,
			all_day:s.all_day=='1',start:s.start ?? '',end:s.end ?? ''});
	}
	return {enabled:main.enabled=='1',revision,rules:normalize(rules)};
}
function sync(path) {
	let p = fs.popen('fsync ' + path + ' 2>/dev/null','r');
	return p && p.close() === 0;
}
function replaceFile(path, data, parent) {
	let tmp = path+'.new', f = fs.open(tmp,'w',0600);
	if (!f) return false;
	let n = f.write(data), closed = f.close();
	if (n != length(data) || closed !== true || !sync(tmp) || !fs.rename(tmp,path)) {
		fs.unlink(tmp); return false;
	}
	return sync(parent);
}
function writeConfig(c, expectedRaw) {
	let rows = ["config schedule 'main'",sprintf("\toption enabled '%d'",c.enabled?1:0),
		sprintf("\toption revision '%d'",c.revision)];
	for (let r in c.rules) {
		push(rows,'',sprintf("config rule '%s'",r.id),sprintf("\toption rat '%s'",r.rat),
			sprintf("\toption arfcn '%d'",r.arfcn),sprintf("\toption pci '%d'",r.pci),
			sprintf("\toption all_day '%d'",r.all_day?1:0));
		for (let d in r.days) push(rows,sprintf("\tlist day '%d'",d));
		if (!r.all_day) push(rows,sprintf("\toption start '%s'",r.start),sprintf("\toption end '%s'",r.end));
	}
	return commitFile(configFile,expectedRaw,join('\n',rows)+'\n');
}
function state() {
	lastState = null;
	if (!fs.lstat(ledger)) return {version:1,manual:-1,manual_inflight:false,closed_rev:-1,closed:{},blocked:null,owner:null};
	lastState = fs.readfile(ledger);
	let s;
	try { s=json(lastState); } catch { fail('state'); }
	if (type(s)!='object' || s.version!==1 || type(s.manual)!='int' || type(s.manual_inflight)!='bool' ||
	    type(s.closed_rev)!='int' || type(s.closed)!='object' || !exists(s,'owner')) fail('state');
	let o=s.owner;
	if (o && (listInput(o.baseline)==null || listInput([cell(o.rule)])==null ||
	    !validWindow(o.rule) || type(o.rev)!='int' || type(o.gen)!='string' ||
	    !match(o.day ?? '',dateRE) || type(o.deadline)!='int' || type(o.boot)!='string' ||
	    type(o.allowed)!='array' || index(['active','dispatching','uncertain'],o.stage)<0)) fail('state');
	return s;
}
function persistState(data) {
	if (data===lastState) return;
	let parent=fs.dirname(ledger), ready=!!fs.stat(parent);
	if (!ready) {
		fs.mkdir(parent,0700);
		ready=!!fs.stat(parent) && sync(fs.dirname(parent));
	}
	let saved=ready && (data===null ? fs.unlink(ledger) && sync(parent) : replaceFile(ledger,data,parent));
	if (!saved) {
		fs.writefile(runtimeFault,'1'); fail('save_failed');
	}
	lastState=data;
}
function save(s) { persistState(sprintf('%J\n',s)); }
function findWindow(c,t) {
	if (!c.enabled || !t.trusted) return null;
	for (let r in c.rules) {
		let w=windowAt(r,t);
		if (w) return {rule:r,...w};
	}
	return null;
}
function closed(s,rev,id,day) {
	if (s.closed_rev!=rev) { s.closed_rev=rev; s.closed={}; }
	if (day && (!s.closed[id] || s.closed[id]<day)) s.closed[id]=day;
}
function recordEnds(s,c,t) {
	if (!t.trusted || !c.enabled) return;
	for (let r in c.rules) closed(s,c.revision,r.id,lastEnded(r,t));
	save(s);
}
function current(o,c,w) {
	return o && w && c.enabled && c.revision==o.rev && same(w.rule,o.rule) && w.start_day==o.day;
}
function alreadyClosed(s,c,w) {
	return s.closed_rev==c.revision && s.closed[w.rule.id] && w.start_day<=s.closed[w.rule.id];
}
function canContinue(io,c,s,t,o,w) {
	let end=o.end_epoch;
	if (!w || o.rev!=c.revision || o.boot!=t.boot || s.manual==c.revision || s.blocked ||
	    type(end)!='int' || t.wall<end || current(o,c,w) ||
	    alreadyClosed(s,c,w) || !same(cell(o.rule),cell(w.rule))) return false;

	// Both occurrences must meet at the recorded end. A clock step into a
	// later match, or a gap between equal targets, still requires restoration.
	let boundary={...t,wall:end-1}, previous=windowAt(o.rule,boundary);
	if (previous?.start_day!==o.day || previous.end_epoch!==end) return false;
	boundary.wall=end;
	if (windowAt(w.rule,boundary)?.start_day!==w.start_day || io.generation()!==o.gen) return false;
	let policy=io.radio();
	return policy.rf && !policy.flight_mode;
}
function authorized(o,c) {
	if (o.rev != c.revision) return index(o.allowed,c.revision)>=0;
	for (let r in c.rules) if (same(r,o.rule)) return true;
	return false;
}
function due(o,c,t,w) {
	if (!o) return false;
	if (!c.enabled || c.revision!=o.rev) return true;
	return t.trusted ? !current(o,c,w) : t.boot==o.boot && t.uptime>=o.deadline;
}
function activeKey(c,t,g,w,action) { return join('|',[c.revision,t.boot,g,w.rule.id,w.start_day,action]); }
function snapshot(io,c,s,t,phase,reason) {
	let o=s.owner, w=findWindow(c,t), manual=s.manual==c.revision;
	let pending=due(o,c,t,w), baseline=io.accepted(), policy=io.radio();
	if (!phase) {
		if (s.configuring || s.manual_inflight || (o && o.stage!='active') || fs.lstat(runtimeFault)) {
			phase='needs_review'; reason=s.configuring?'config_unconfirmed':o?.error ?? 'unconfirmed';
		} else if (o && (!authorized(o,c) || !sameList(baseline,[cell(o.rule)]))) {
			phase='needs_review'; reason='ownership';
		} else if (manual) phase='manual';
		else if (o && pending) { phase='restore_pending'; reason=policy.flight_mode?'flight_mode':'end'; }
		else if (!c.enabled) phase='disabled';
		else if (!t.trusted) phase='waiting_time';
		else if (o && current(o,c,w) && o.gen==io.generation()) phase='active';
		else if (!w) phase='idle';
		else if (!policy.rf) phase='waiting_rf';
		else if (policy.flight_mode) phase='waiting_flight';
		else if (!io.generation()) phase='waiting_modem';
		else if (baseline==null) phase='waiting_baseline';
		else if (s.blocked?.key==activeKey(c,t,io.generation(),w,'apply')) {
			phase=s.blocked.phase; reason=s.blocked.reason;
		} else { phase='idle'; reason='pending_evaluation'; }
	}
	return {ok:true,enabled:c.enabled,revision:c.revision,max_rules:64,rules:c.rules,phase,reason:reason ?? '',
		clock:{trusted:t.trusted,source:t.source},window:w ? {rule_id:w.rule.id,start_day:w.start_day,end_epoch:w.end_epoch}:null,
		baseline_known:baseline!=null,baseline:o?.baseline ?? null,restore_pending:!!pending,manual_override:manual,
		owned_window:o?{rule_id:o.rule.id,start_day:o.day,end_epoch:o.end_epoch ?? null}:null,
		needs_tick:!!o || (c.enabled && length(c.rules)>0 && !manual), owned_generation:o?.gen ?? null};
}
function uncertain(s,reason) {
	if (s.owner) { s.owner.stage='uncertain'; s.owner.error=reason; }
	save(s);
}
function attempt(io,c,s,t,o,action,w,forceRestore) {
	let g=io.generation(), policy=io.radio();
	if (!policy.rf || policy.flight_mode || !g) {
		if (s.blocked) { s.blocked=null; save(s); }
		return snapshot(io,c,s,t,action=='restore'?'restore_pending':
			policy.flight_mode?'waiting_flight':!policy.rf?'waiting_rf':'waiting_modem',
			policy.flight_mode?'flight_mode':!policy.rf?'rf_disabled':'not_ready');
	}
	if (action=='restore' && !t.trusted && o &&
	    (o.boot!=t.boot || (o.gen!=g && t.uptime<o.deadline)))
		return snapshot(io,c,s,t,'restore_pending','time_untrusted');
	let key=activeKey(c,t,g,w,action);
	if (s.blocked?.key==key) return snapshot(io,c,s,t,s.blocked.phase,s.blocked.reason);
	let baseline=o?.baseline ?? io.accepted();
	if (baseline==null) return snapshot(io,c,s,t,'waiting_baseline','no_accepted_list');
	let expected=o ? [cell(o.rule)] : baseline, target=action=='restore' ? baseline : [cell(w.rule)];
	if (o && (!authorized(o,c) || !sameList(io.accepted(),expected))) {
		uncertain(s,'ownership'); return snapshot(io,c,s,t);
	}
	let started=false;
	let r=io.write(target,g,expected,true,() => {
		// Revalidate at the native write boundary, after modem reads.
		let latest=config(), now=clock();
		if (!same(c,latest)) return {ok:false,error:'stale'};
		if (action=='apply') {
			let hit=findWindow(latest,now);
			if (!hit || !same(hit.rule,w.rule) || hit.start_day!=w.start_day) return {ok:false,error:'window_changed'};
		} else if (!forceRestore && !due(o,latest,now,findWindow(latest,now))) {
			return {ok:false,error:'window_changed'};
		}
		if (!sameList(io.accepted(),expected)) return {ok:false,error:'ownership'};
		s.owner={stage:'dispatching',action,rev:o ? o.rev : c.revision,rule:o ? o.rule : w.rule,
			day:o ? o.day : w.start_day,baseline,gen:g,boot:t.boot,
			deadline:action=='apply'?w.end_uptime:o.deadline,end_epoch:action=='apply'?w.end_epoch:o.end_epoch,
			allowed:o?.allowed ?? []};
		s.blocked=null; save(s); started=true;
		return {ok:true};
	});
	if (!r.ok) {
		if (started && r.dispatched===false) { s.owner=o; save(s); started=false; }
		if (started || r.error=='ownership') { uncertain(s,r.error ?? 'unconfirmed'); return snapshot(io,c,s,t,'needs_review',r.error); }
		let phase=action=='restore'?'restore_pending':index(['single_lock','single_unknown'],r.error)>=0?'single_lock':
			r.error=='flight_mode'?'waiting_flight':r.error=='not_ready'?'waiting_modem':'waiting_rf';
		if (index(['single_lock','single_unknown','cfun','unavailable'],r.error)>=0) {
			s.blocked={key,phase,reason:r.error}; save(s);
		}
		return snapshot(io,c,s,t,phase,r.error);
	}
	if (action=='restore') {
		if (c.revision==o.rev) closed(s,o.rev,o.rule.id,o.day);
		s.owner=null;
	}
	else s.owner.stage='active';
	s.blocked=null; save(s);
	return snapshot(io,c,s,t,action=='restore'?'idle':'active','');
}
function run(io,c,s,t) {
	if (s.configuring || s.manual_inflight || (s.owner && s.owner.stage!='active') || fs.lstat(runtimeFault)) return snapshot(io,c,s,t);
	if (s.manual==c.revision && !s.owner) return snapshot(io,c,s,t);
	let w=findWindow(c,t), o=s.owner;
	let owned=o && authorized(o,c) && sameList(io.accepted(),[cell(o.rule)]);
	if (owned && canContinue(io,c,s,t,o,w)) {
		closed(s,c.revision,o.rule.id,o.day);
		o.rule=w.rule; o.day=w.start_day; o.deadline=w.end_uptime; o.end_epoch=w.end_epoch;
	}
	// A handoff and its closed occurrences share this one durable checkpoint.
	if (c.enabled) recordEnds(s,c,t);
	if (o) {
		if (!owned) {
			uncertain(s,'ownership'); return snapshot(io,c,s,t);
		}
		if (due(o,c,t,w)) {
			let result=attempt(io,c,s,t,o,'restore',{rule:o.rule,start_day:o.day});
			if (s.owner || !result.ok) return result;
			t=clock(); c=config(); w=findWindow(c,t);
		} else if (current(o,c,w)) {
			if (o.gen!=io.generation() || o.boot!=t.boot) return attempt(io,c,s,t,o,'apply',w);
			if (w.end_epoch!=o.end_epoch || w.end_uptime<o.deadline-1 || w.end_uptime>o.deadline+1) {
				o.deadline=w.end_uptime; o.end_epoch=w.end_epoch; save(s);
			}
			return snapshot(io,c,s,t);
		} else return snapshot(io,c,s,t);
	}
	if (!c.enabled || !t.trusted || !w || s.manual==c.revision) return snapshot(io,c,s,t);
	if (alreadyClosed(s,c,w)) return snapshot(io,c,s,t,'idle','window_already_ended');
	return attempt(io,c,s,t,null,'apply',w);
}
function configure(io,args) {
	if (args.confirm!==true || type(args.enabled)!='bool' || type(args.revision)!='int') fail('invalid');
	let base={}, c=config(base), s=state(), before=lastState;
	if (c.revision!==args.revision) fail('stale');
	let rules=normalize(args.rules);
	let retryConfig=s.configuring && !s.manual_inflight && (!s.owner || s.owner.stage=='active');
	if (args.enabled && (s.manual_inflight || (s.owner && s.owner.stage!='active') ||
	    (fs.lstat(runtimeFault) && !retryConfig))) fail('needs_review');
	let next={enabled:args.enabled,revision:c.revision+1,rules};
	if (next.revision>2147483647) fail('revision');
	let u=cursor(), changes;
	if (fs.lstat(configFile) && (!u.load(pkg) || !(changes=u.changes(pkg)) || length(changes[pkg]))) fail('config_pending');
	if (s.owner && s.owner.stage=='active') {
		if (authorized(s.owner,c)) s.owner.allowed=[c.revision,next.revision];
		else {
			if (args.enabled) fail('needs_review');
			s.owner.stage='uncertain'; s.owner.error='ownership';
		}
	}
	s.configuring=true; save(s);
	let written=writeConfig(next,base.raw);
	if (!written.ok) {
		// A rejected image owns no new revision. If the rename did happen,
		// retain the durable checkpoint until an explicit save confirms it.
		if (written.published) fs.writefile(runtimeFault,'1');
		else persistState(before);
		fail(written.error=='stale' ? 'stale' : 'save_failed');
	}
	try {
		s.configuring=false; save(s);
		if (retryConfig && fs.lstat(runtimeFault) && !fs.unlink(runtimeFault)) fail('save_failed');
		let actual=run(io,next,s,clock());
		return {ok:true,accepted:true,revision:next.revision,phase:actual.phase,reason:actual.reason};
	} catch {
		// The config commit was acknowledged even if the subsequent policy
		// checkpoint or native action could not be confirmed.
		return {ok:true,accepted:true,revision:next.revision,phase:'needs_review',reason:problem ?? 'unconfirmed'};
	}
}
function manual(io,cells) {
	let c=config(), s=state(), started=false;
	let priorManual=s.manual, priorInflight=s.manual_inflight, priorBlock=s.blocked;
	let manage=c.enabled || !!s.owner || s.configuring || s.manual_inflight || !!fs.lstat(runtimeFault);
	let r=io.write(cells,io.generation(),null,false,() => {
		if (manage) {
			s.manual=c.revision; s.manual_inflight=true; s.blocked=null; save(s);
		}
		started=true; return {ok:true};
	});
	if (manage && started && r.dispatched===false) {
		s.manual=priorManual; s.manual_inflight=priorInflight; s.blocked=priorBlock; save(s);
	}
	if (manage && started && r.ok) {
		s.owner=null; s.configuring=false; s.manual_inflight=false; save(s);
		if (fs.lstat(runtimeFault) && !fs.unlink(runtimeFault)) fail('save_failed');
	}
	return r;
}
function beforeSingle(io) {
	let c=config(), s=state(), o=s.owner, t=clock();
	if (s.configuring || s.manual_inflight || (o && o.stage!='active') || fs.lstat(runtimeFault)) fail('needs_review');
	if (o) {
		let restored=attempt(io,c,s,t,o,'restore',{rule:o.rule,start_day:o.day},true);
		if (s.owner) return {ok:false,error:restored.phase=='needs_review'?'needs_review':'restore_pending',reason:restored.reason};
	}
	if (c.enabled) { s.manual=c.revision; s.blocked=null; save(s); }
	return {ok:true};
}
function unlock() {
	let s=state();
	if (s.blocked) { s.blocked=null; save(s); }
	return {ok:true};
}

return {
	listInput,
	status:(io)=>answer(()=>snapshot(io,config(),state(),clock())),
	configure:(io,args)=>answer(()=>configure(io,args)),
	run:(io)=>answer(()=>run(io,config(),state(),clock())),
	manual:(io,cells)=>answer(()=>manual(io,cells)),
	beforeSingle:(io)=>answer(()=>beforeSingle(io)),
	unlock:()=>answer(unlock)
};
