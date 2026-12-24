import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const [resources] = process.argv.slice(2);
const emitSend = process.argv.includes('--emit-send');
const stale = process.argv.includes('--stale');
const TEST_BOOT = process.env.TEST_BOOT || '1'.repeat(32);

let sendGenerationCalls = 0;
let writePermission = true;
const calls = [];
let lastModal = null;
let autoConfirm = true;
let pendingConfirm = null;

const acceptedOp = 'g1-' + 'a'.repeat(32) + '-' + 'b'.repeat(16);
const queuedOp = 'g1-' + 'c'.repeat(32) + '-' + 'd'.repeat(16);
const unknownOp = 'g1-' + 'e'.repeat(32) + '-' + 'f'.repeat(16);
const waitingOp = 'g1-' + '9'.repeat(32) + '-' + '8'.repeat(16);
const doneOp = 'g1-' + '7'.repeat(32) + '-' + '6'.repeat(16);

const archiveOptions = {
	sync: { ok:true, added:0, updated:0, full:false },
	warning: null,
	error: null,
	full: false,
	deleteError: null
};

let baseRows = [
	{ id:'in-1', number:'+12000', time:'2026-12-04 10:00:00 +00:00', epoch:1764842400,
		text:'hello in', parts:1, read:false, direction:'incoming' },
	{ id:'out:' + acceptedOp, operation:acceptedOp, direction:'outgoing', number:'+12000',
		time:'2026-12-04 11:00:00 +00:00', epoch:1764846000, text:'hello out', parts:2,
		read:true, source:'user', status:'accepted', results:['accepted', 'accepted'],
		updated:1764846000 },
	{ id:'out:' + queuedOp, operation:queuedOp, direction:'outgoing', number:'+12000',
		time:'2026-12-04 09:00:00 +00:00', epoch:1764838800, text:'queued out', parts:1,
		read:true, source:'user', status:'queued', results:['pending'], updated:1764838800 },
	{ id:'out:' + unknownOp, operation:unknownOp, direction:'outgoing', number:'+13000',
		time:'2026-12-04 12:00:00 +00:00', epoch:1764849600, text:'forward unknown', parts:1,
		read:true, source:'forward', status:'unknown', results:['unknown'], updated:1764849600 },
	{ id:'legacy-1', number:'+14000', time:'2026-12-03 10:00:00 +00:00', epoch:1764756000,
		text:'legacy no direction', parts:1, read:false }
];
for (let i = 0; i < 28; i++)
	baseRows.push({ id:'in-old-' + i, number:'+12000', time:'2026-11-20 10:00:00 +00:00',
		epoch:1764000000 + i, text:'old ' + i, parts:1, read:false, direction:'incoming' });

function descendants(node) {
	return [node, ...(node.children || []).flatMap(child =>
		typeof child === 'object' ? descendants(child) : [])];
}
function flattenText(nodes) {
	return (nodes || []).flatMap(node => {
		if (!node || typeof node !== 'object') return [String(node)];
		return [String(node.textContent ?? ''), ...flattenText(node.children)];
	});
}
function element(tag, attrs = {}, children = []) {
	const node = {
		tag, attrs, children: [], textContent: '', value: attrs.value == null ? '' : String(attrs.value),
		checked: attrs.checked === true, disabled: attrs.disabled === true, style: {},
		appendChild(child) {
			if (child && typeof child === 'object') child.parent = node;
			this.children.push(child);
		},
		replaceChildren(...next) {
			for (const child of next)
				if (child && typeof child === 'object') child.parent = node;
			this.children = next;
		},
		remove() { const p = this.parent; if (p) p.children = p.children.filter(c => c !== node); }
	};
	for (const child of children) {
		if (child && typeof child === 'object') child.parent = node;
		node.children.push(child);
	}
	return node;
}
const extend = value => value;

function archiveReply(args) {
	assert.equal(args.length, 4);
	if (archiveOptions.error) return { ok:false, error:archiveOptions.error };
	const [query, limit, offset, peer] = args;
	const matched = baseRows
		.filter(row => (!peer || row.number === peer) &&
			(!query || String(row.number).includes(query) || String(row.text).includes(query)))
		.sort((a, b) => (b.epoch ?? -1) - (a.epoch ?? -1) || String(b.id).localeCompare(String(a.id)));
	const messages = matched.slice(offset, offset + limit).map(row => ({ ...row }));
	const sync = { ...archiveOptions.sync };
	if (archiveOptions.warning) sync.last_retention_warning = archiveOptions.warning;
	return { ok:true, total:matched.length, messages, revision:7, full:archiveOptions.full,
		outgoing_sync: sync };
}
function archiveDelete(args) {
	assert.equal(args.length, 4);
	assert.equal(args[2], true);
	if (archiveOptions.deleteError) return { ok:false, error:archiveOptions.deleteError };
	const [ids, all, , peer] = args;
	let deleted = 0;
	baseRows = baseRows.filter(row => {
		const hit = (!peer || row.number === peer) && (all || ids.includes(row.id));
		if (hit) deleted++;
		return !hit;
	});
	return { ok:true, deleted, ...(all ? { all:true } : {}), ...(peer ? { peer } : {}) };
}
function archiveRead(args) {
	assert.equal(args.length, 2);
	for (const row of baseRows)
		if (args[0].includes(row.id)) row.read = args[1];
	return { ok:true };
}

const modules = {
	view: { extend }, baseclass: { extend }, poll: {},
	ui: {
		showModal(title, children) {
			lastModal = { title, texts: flattenText(children) };
			const buttons = (children || []).filter(node => node.tag === 'button');
			const confirm = buttons[buttons.length - 1];
			if (autoConfirm) {
				if (confirm) confirm.attrs.click();
			} else pendingConfirm = confirm;
		},
		hideModal() {}
	},
	rpc: { declare: spec => async (...args) => {
		calls.push({ method: spec.method, args });
		if (spec.method === 'capabilities') return { ril:true, send:true };
		if (spec.method === 'send_generation') {
			sendGenerationCalls++;
			return { ok:true, generation:1, boot:TEST_BOOT };
		}
		if (spec.method === 'send_list') return { ok:true, generation:1, boot:TEST_BOOT, operations:[
			{ operation:waitingOp, status:'queued', waiting:true, source:'user',
				number:'+19999', preview:'waiting' },
			{ operation:doneOp, status:'done', source:'user', number:'+19999', preview:'done' }
		] };
		if (spec.method === 'send_ack') return { ok:true, generation:2, boot:TEST_BOOT };
		if (spec.method === 'sms_store') return { ok:true, max:50, used:7 };
		if (spec.method === 'smsc') return { ok:true, address:'+8613800100500', type:145 };
		if (spec.method === 'archive') return archiveReply(args);
		if (spec.method === 'archive_delete') return archiveDelete(args);
		if (spec.method === 'archive_read') return archiveRead(args);
		if (spec.method === 'sms') return { ok:true, messages:[
			{ id:'b', number:'+12345', text:'B', time:'', parts:[
				{ id:4, fingerprint:'aa' }
			] }
		], pending:[{ number:'+12345', total:3, received:1, conflict:false, ambiguous:false }],
			skipped:1, truncated:true, total:900, archive:{ added:0, full:false } };
		if (spec.method === 'send') return stale ?
			{ ok:false, error:'stale_generation' } :
			{ ok:true, operation:args[2], parts:1, status:'queued', results:[] };
		if (spec.method === 'send_status') return { ok:true, operation:args[0], status:'done',
			parts:1, results:['accepted'] };
		return { ok:true, results:[] };
	} }
};
function load(path) {
	const code = readFileSync(join(resources, path), 'utf8');
	const imports = [...code.matchAll(/^'require (\S+?)(?: as (\w+))?';$/gm)];
	return Function('E', 'document', 'L', ...imports.map(m => m[2] || m[1]), code)(
		element, { addEventListener() {} },
		{ hasViewPermission: () => writePermission,
			resolveDefault: (promise, fallback) => promise.catch(() => fallback) },
		...imports.map(m => modules[m[1]]));
}
const settle = (ms = 30) => new Promise(resolve => setTimeout(resolve, ms));

globalThis.window = { addEventListener() {} };
const view = load('view/rg500l/sms.js');
const root = view.render(await view.load());
const values = () => flattenText([root]);
const buttonNamed = title => descendants(root).find(node =>
	node.tag === 'button' && node.children.includes(title));
const archiveCalls = () => calls.filter(call => call.method === 'archive');
const deleteCalls = () => calls.filter(call => call.method === 'archive_delete');
const readCalls = () => calls.filter(call => call.method === 'archive_read');
const sendCalls = () => calls.filter(call => ['send', 'send_ack', 'send_generation'].includes(call.method));
const mutationCount = () => sendCalls().length;
const last = list => list[list.length - 1];
function pWithText(value) {
	return descendants(root).find(node => node.tag === 'p' && node.textContent === value);
}
function itemButton(value, title) {
	const box = pWithText(value)?.parent;
	return box ? descendants(box).find(node =>
		node.tag === 'button' && node.children.includes(title)) : null;
}
function groupSection(number) {
	const heading = descendants(root).find(node =>
		node.tag === 'h3' && (node.children || []).includes(number));
	return heading?.parent?.parent || null;
}
function groupButton(number, title) {
	const section = groupSection(number);
	return section ? descendants(section).find(node =>
		node.tag === 'button' && node.children.includes(title)) : null;
}

// Existing page wiring and the initial outgoing archive fixture.
assert(values().includes('SIM 容量 7/50'));
assert(values().some(value => value.includes('短信中心：+8613800100500（类型 145')));
assert(values().includes('本地归档 33 条'));
assert(values().includes('SIM 卡短信与本地归档分开：删除本地归档不会删除卡上短信。'));
assert(values().includes('全部号码（收发合并）'));
assert.equal(buttonNamed('返回全部').disabled, true);
assert.equal(archiveCalls().length, 1);
assert.deepEqual(archiveCalls()[0].args, [ '', 25, 0, '' ]);
assert.equal(archiveCalls()[0].args.length, 4);
assert(values().includes('出站归档同步：新增 0 条，更新 0 条。'));
assert(values().some(value => value.includes('收到')));
assert(values().some(value => value.includes('发出') && value.includes('状态：基带已接受')));
assert(values().some(value => value.includes('自动转发') && value.includes('状态：未知')));
assert(values().some(value => value.includes('状态：已排队')));
assert(values().some(value => value.includes('操作：' + acceptedOp)));
assert(values().some(value => value.includes('分段：基带已接受、基带已接受')));
assert(values().some(value => value.includes('发送详情')));
assert(!values().some(value => value.includes('送达')));
assert(values().some(value => value.includes('等待射频恢复')));
assert(values().some(value => value.includes('状态：基带已接受')));
const headings = descendants(root).filter(node => [ 'h2', 'h3', 'summary' ].includes(node.tag))
	.flatMap(node => [ String(node.textContent ?? ''), ...(node.children || [])
		.filter(child => typeof child === 'string') ]);
assert(!headings.some(value => value.includes(acceptedOp)));

// Both directions share local read/unread.
itemButton('hello in', '标为已读').attrs.click();
await settle();
assert.deepEqual(last(readCalls()).args, [ [ 'in-1' ], true ]);
assert.equal(last(archiveCalls()).args.length, 4);
assert(flattenText([ pWithText('hello in').parent ]).some(value => value.includes('已读')));
itemButton('hello out', '标为未读').attrs.click();
await settle();
assert.deepEqual(last(readCalls()).args, [ [ 'out:' + acceptedOp ], false ]);
assert(flattenText([ pWithText('hello out').parent ])
	.some(value => value.includes('状态：基带已接受') && value.includes('未读')));

// Search then peer-scoped search, paging and return-to-all.
const search = descendants(root).find(node => node.tag === 'input' && node.attrs?.type === 'search');
search.value = 'hello';
buttonNamed('搜索').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ 'hello', 25, 0, '' ]);
assert(values().some(value => value.includes('本地归档 2 条')));
search.value = '';
buttonNamed('搜索').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '' ]);
const none = mutationCount();
groupButton('+12000', '只看此会话').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '+12000' ]);
assert(values().some(value => value.includes('仅显示此会话：+12000')));
assert(values().some(value => value.includes('本地归档 31 条 · 仅 +12000')));
assert.equal(buttonNamed('返回全部').disabled, false);
buttonNamed('下一页').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 25, '+12000' ]);
assert(values().some(value => value.includes('第 26–31 条')));
buttonNamed('上一页').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '+12000' ]);
search.value = 'hello';
buttonNamed('搜索').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ 'hello', 25, 0, '+12000' ]);
assert(values().some(value => value.includes('本地归档 2 条 · 仅 +12000')));
search.value = '';
buttonNamed('搜索').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '+12000' ]);
assert.equal(mutationCount(), none);

// outgoing_sync and last_retention_warning are independent from archive rows.
archiveOptions.sync = { ok:false, added:0, updated:0, full:true, error:'full' };
archiveOptions.warning = { at:1764846000, error:'save_failed', count:2 };
buttonNamed('搜索').attrs.click();
await settle();
assert(values().some(value => value.includes('出站归档已满，部分发送记录未写入')));
assert(values().some(value => value.includes('不改变发送结果')));
assert(values().some(value => value.includes('save_failed') && value.includes('2 条')));
assert(values().some(value => value.includes('不会自动重试')));
assert(values().some(value => value.includes('hello out')));
assert.equal(mutationCount(), none);
archiveOptions.sync = { ok:true, added:3, updated:4, full:true };
archiveOptions.warning = null;
buttonNamed('搜索').attrs.click();
await settle();
assert(values().some(value => value.includes('新增 3 条，更新 4 条') &&
	value.includes('部分记录未写入，不改变发送结果')));
archiveOptions.sync = { ok:true, added:0, updated:0, full:false };
archiveOptions.full = true;
buttonNamed('搜索').attrs.click();
await settle();
assert(values().some(value => value.includes('本地归档已满（2000 条或 4 MiB）')));
archiveOptions.full = false;
archiveOptions.error = 'state';
buttonNamed('搜索').attrs.click();
await settle();
assert(values().some(value => value.includes('本地归档无法解析，未覆盖原文件。')));
assert(values().some(value => value.includes('hello out')));
archiveOptions.error = null;
buttonNamed('搜索').attrs.click();
await settle();

// Read-only sessions keep the write-button limits.
writePermission = false;
const readOnlyDeletes = deleteCalls().length, readOnlyReads = readCalls().length;
itemButton('hello in', '删除本地归档').attrs.click();
await settle();
assert(values().some(value => value.includes('当前会话无写权限，仅可查看。')));
groupButton('+12000', '删除此会话全部…').attrs.click();
await settle();
buttonNamed('清空全部本地归档…').attrs.click();
await settle();
itemButton('hello in', '标为未读').attrs.click();
await settle();
assert.equal(deleteCalls().length, readOnlyDeletes);
assert.equal(readCalls().length, readOnlyReads);
assert.equal(mutationCount(), none);
writePermission = true;

// Archive write failure keeps the row and never touches send/dispatch.
archiveOptions.deleteError = 'save_failed';
const failDeletes = deleteCalls().length;
itemButton('hello in', '删除本地归档').attrs.click();
await settle();
assert.equal(deleteCalls().length, failDeletes + 1);
assert(values().some(value => value.includes('本地归档写入失败，未完成删除。')));
assert(values().some(value => value.includes('hello in')));
assert.equal(mutationCount(), none);
archiveOptions.deleteError = null;

// Selected delete serializes ids/all/confirm/peer and stays local.
autoConfirm = false;
const beforeSelect = deleteCalls().length;
itemButton('hello out', '删除本地归档').attrs.click();
await settle();
assert.equal(deleteCalls().length, beforeSelect);
assert(lastModal.texts.some(value => value.includes('只删除本地归档')));
assert(lastModal.texts.some(value => value.includes('不删除 SIM 卡短信')));
pendingConfirm.attrs.click();
await settle();
autoConfirm = true;
assert.deepEqual(last(deleteCalls()).args, [ [ 'out:' + acceptedOp ], false, true, '+12000' ]);
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '+12000' ]);
assert(values().some(value => value.includes('本地归档已删除 1 条')));
assert(values().some(value => value.includes('本地归档 30 条 · 仅 +12000')));
assert.equal(mutationCount(), none);

// Whole-conversation delete: exact number, all pages/search, other numbers stay.
autoConfirm = false;
const beforePeerDelete = deleteCalls().length;
groupButton('+12000', '删除此会话全部…').attrs.click();
await settle();
assert.equal(deleteCalls().length, beforePeerDelete);
assert(lastModal.texts.some(value => value.includes('+12000')));
assert(lastModal.texts.some(value => value.includes('跨所有分页和搜索结果')));
assert(lastModal.texts.some(value => value.includes('其他号码保留')));
assert(lastModal.texts.some(value => value.includes('SIM 卡')));
pendingConfirm.attrs.click();
await settle();
autoConfirm = true;
assert.deepEqual(last(deleteCalls()).args, [ [], true, true, '+12000' ]);
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '' ]);
assert(values().some(value => value.includes('已删除此会话的本地归档（30 条）')));
assert(!values().some(value => value === '+12000'));
assert(values().some(value => value === '+13000'));
assert(values().some(value => value === '+14000'));
assert.equal(mutationCount(), none);

// Global clear is separate from the current peer filter.
groupButton('+13000', '只看此会话').attrs.click();
await settle();
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '+13000' ]);
autoConfirm = false;
const beforeClear = deleteCalls().length;
buttonNamed('清空全部本地归档…').attrs.click();
await settle();
assert.equal(deleteCalls().length, beforeClear);
assert(lastModal.texts.some(value => value.includes('所有号码')));
assert(lastModal.texts.some(value => value.includes('不受当前搜索、分页或“只看此会话”筛选影响')));
assert(lastModal.texts.some(value => value.includes('其他号码也会被清除')));
pendingConfirm.attrs.click();
await settle();
autoConfirm = true;
assert.deepEqual(last(deleteCalls()).args, [ [], true, true, '' ]);
assert.deepEqual(last(archiveCalls()).args, [ '', 25, 0, '' ]);
assert(values().some(value => value.includes('本地归档已全部清空（所有号码）')));
assert(values().some(value => value.includes('本地归档没有匹配的短信。')));
assert.equal(mutationCount(), none);

// SIM card path is unchanged.
buttonNamed('读取 SIM 收件箱').attrs.click();
await settle();
assert(values().some(value => value.includes('SIM 卡列表超过一次可完整读取的上限')));
assert(values().some(value => value.includes('报告 900 条')));
assert(values().includes('待补齐分段'));
assert(values().some(value => value.includes('已读取部分 SIM 短信')));

// The archive interactions never allocate a send operation or touch a draft.
buttonNamed('开始新短信').attrs.click();
await settle();
assert.equal(sendGenerationCalls, 1);
buttonNamed('搜索').attrs.click();
await settle();
assert.equal(sendGenerationCalls, 1);
assert.equal(sendCalls().filter(call => call.method === 'send').length, 0);

const area = descendants(root).find(node => node.tag === 'textarea');
area.value = '中'.repeat(536);
area.oninput();
assert(values().includes('将发送 8 段（UCS-2）'));
area.value = '中'.repeat(537);
area.oninput();
assert(values().some(value => value.startsWith('正文无效或超过 8 段')));
descendants(root).find(node => node.attrs?.placeholder === '收件号码').value = '+12345';
area.value = 'A';
area.oninput();
buttonNamed('确认发送…').attrs.click();
await settle();
let sent = calls.filter(call => call.method === 'send');
assert.equal(sent.length, 1);
assert.equal(sent[0].args[0], '+12345');
assert.equal(sent[0].args[1], 'A');
assert.equal(sent[0].args[3], true);
assert.match(sent[0].args[2], /^g1-[0-9a-f]{32}-[0-9a-f]{16}$/);
assert(sent[0].args[2].length >= 8 && sent[0].args[2].length <= 64);
assert.equal(sendGenerationCalls, 1);
assert.equal(calls.filter(call => call.method === 'send_ack').length, 0);

if (emitSend) {
	console.log('SEND_ARGS ' + JSON.stringify(sent[0].args));
	process.exit(0);
}
if (stale) {
	assert(values().some(value => value.includes('代次或启动标识已变化')));
	buttonNamed('确认发送…').attrs.click();
	await settle();
	sent = calls.filter(call => call.method === 'send');
	assert.equal(sent.length, 2);
	assert.equal(sent[1].args[2], sent[0].args[2]);
	assert.equal(sendGenerationCalls, 1);
	process.exit(0);
}
assert(values().some(value => value.includes('已入队')));
process.exit(0);
