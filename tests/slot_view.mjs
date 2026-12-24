import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';

const source = readFileSync(process.argv[2], 'utf8');
const { regions, verifyFiles, expected, layout } = Function('window', 'rpc',
	source.split('return view.extend')[0] +
	'return {regions,verifyFiles,expected,layout};')({crypto:globalThis.crypto}, { declare: () => async () => ({}) });

const a = { action:'resident',automatic_confirm:false,fallback:'original-b',writable:[3,29] };
const b = { action:'peer-trial',confirmable:false,fallback:'a',timeout_s:300,
	attempt:'0e0001000f060000',expired:'0f0101000e060000',writable:[42] };
const pair = {board:'cyber,rg500l-eu-aa',target:'mediatek/mt6890',layout,model:7,online:false,
	format:'rg500l-offline-pair-v1',slots:{a:{policy:a},b:{policy:b}}};
const files = expected.map(([name], i) => new File([new Uint8Array(i===1?3680:16).fill(i)],name));
for (const slot of ['a','b']) {
	pair.slots[slot].regions = await Promise.all(expected.map(async ([name,label,capacity,first,second],i) => {
		const [mtd,offset] = slot==='a' ? first:second;
		const hash = await crypto.subtle.digest('SHA-256',await files[i].arrayBuffer());
		return {name,label:label+'_'+slot,capacity,offset,mtd,length:files[i].size,sha256:Buffer.from(hash).toString('hex')};
	}));
}
const data = {trust:'verified',pair};
const trusted = regions(data,'b');
assert.equal(trusted.length,3);
assert.equal(regions({...data,trust:'rejected'},'b'),null);
for (const edit of [m=>m.online=true,m=>m.slots.b.policy.confirmable=true,m=>m.slots.b.policy.writable=[3,42],
	m=>m.slots.b.regions[0].mtd=29,m=>m.slots.a.regions[0].offset++,m=>m.layout='bad']) {
	const invalid = structuredClone(data);
	edit(invalid.pair);
	assert.equal(regions(invalid,'b'),null);
}
const report=()=>{};
assert(await verifyFiles(files.slice().reverse(),trusted,report));
const wrong = new File([new Uint8Array(16).fill(11)],files[0].name);
assert.equal(await verifyFiles([wrong,...files.slice(1)],trusted,report),false);
await assert.rejects(verifyFiles([files[0],files[0],files[2]],trusted,report));
await assert.rejects(verifyFiles(files.slice(1),trusted,report));
await assert.rejects(verifyFiles([new File([],files[0].name),...files.slice(1)],trusted,report));

// Exercise the LuCI render and refresh callbacks with a minimal element tree.
function element(tag, attrs, children = []) {
	return {
		tag, attrs, children, dataset:{}, textContent:'',
		appendChild(child) { children.push(child); },
		replaceChildren(...next) { children.splice(0, children.length, ...next); },
		addEventListener(event, listener) { this[event] = listener; },
		toString() { return this.textContent || children.join(' '); }
	};
}
let current;
const queries = [];
const view = Function('view', 'rpc', 'E', 'L', source)({ extend: v => v }, {
	declare: spec => async () => {
		queries.push(spec.method);
		switch (spec.method) {
		case 'status': return current;
		case 'access': return true;
		case 'info': return {ok:true,model:'Module-EU',revision:'Candidate version'};
		case 'imei': return {ok:true,imei:'100000000000009'};
		default: throw Error(spec.method);
		}
	}
}, element, { url: (...segments) => '/'+segments.join('/') });
const release = { result:'ok', model:8, active:'a', state:'confirmed', control:'0f0101000e000100',
	serial:9, batch:'ab'.repeat(16), phase:'complete', reason:'', matched_pairs:null, evidence:'receipt',
	trust:'verified', pair:null, online_upgrade:false };
const page = view.render(release);
const refresh = page.children.find(child => child.tag === 'button');
await Promise.resolve();
const moduleSection = page.children.find(e => e.tag === 'section');
assert(moduleSection && !queries.includes('info') && !queries.includes('imei'));
const infoButton = moduleSection.children.find(e => e.tag === 'p' && e.children.some(x => x.tag === 'button')).children[0];
await infoButton.click();
assert.match(String(moduleSection), /Module-EU/);
assert(!queries.includes('imei'));
const idButton = moduleSection.children.find(e => e.tag === 'button');
await idButton.click();
assert.match(String(moduleSection), /100000000000009/);
await idButton.click();
assert.doesNotMatch(String(moduleSection), /100000000000009/);
assert.equal(queries.filter(q => q === 'imei').length,1);
assert.match(String(page), /清单签名已验证.*未回读.*双槽启动与同步事务已完成/);
assert.doesNotMatch(String(page), /原 B|候选文件|16 对|未完成/);
async function change(value, expected) {
	current = value;
	await refresh.click();
	assert.doesNotMatch(String(page), /16 对已同步|事务已完成/);
	assert.match(String(page), expected);
}
for (const field of Object.keys(release))
	await change({...release, [field]:undefined}, /无法核对/);
for (const phase of ['prepared','writing','pending','confirmed','await-return','syncing','failed'])
	await change({...release, phase}, phase === 'await-return' ? /下载返回/ : /未完成|失败/);
const legacy = {...release, matched_pairs:16};
delete legacy.evidence;
assert.match(String(view.render(legacy)), /16\/16 对.*事务已完成/);
await change({...legacy, matched_pairs:15}, /15\/16/);
await change({...legacy, matched_pairs:17}, /无法核对/);
await change({...release, evidence:'unknown'}, /无法核对/);
await change({...release, matched_pairs:16}, /无法核对/);
await change({...release, reason:'incomplete'}, /回执核验不完整/);
await change({...release, reason:'failed', phase:'failed'}, /维护失败/);
await change({...release, active:'b', state:'pending', control:'0e0001000f060000'}, /B 槽 · 当前系统 限时试启动/);
await change({...release, state:'recovery', control:'0f0101000e060000'}, /回退恢复/);
await change({...release, control:'0f0101000e040100'}, /待修复/);
for (const edit of [{trust:'absent'}, {pair}, {batch:'bad'}, {matched_pairs:17}, {control:'0f0100000e000100'}])
	await change({...release,...edit}, /无法核对/);
current = {...release, active:'b', control:'0e0001000f000100'};
await refresh.click();
assert.match(String(page), /未回读.*事务已完成.*B 槽 · 当前系统 已确认/);
assert.doesNotMatch(String(page), /16 对/);
