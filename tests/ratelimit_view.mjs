import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const [resources] = process.argv.slice(2);
let writePermission = true;
let statusResponse = null;
let saveResponse = null;
let statusCalls = 0;
let modalConfirm = null;
let lastModal = null;
let modalShows = 0;
let deferredSave = null;
const calls = [];
const hints = { 'AA:BB:CC:DD:EE:FF': { name: 'phone' } };

function descendants(node) {
	return [node, ...(node.children || []).flatMap(child =>
		typeof child === 'object' ? descendants(child) : [])];
}
function flattenText(nodes) {
	return (nodes || []).flatMap(node => {
		if (!node || typeof node !== 'object') return [ String(node) ];
		return [ String(node.textContent ?? ''), ...flattenText(node.children) ];
	});
}
function element(tag, attrs = {}, children = []) {
	const node = {
		tag, attrs, children: [], textContent: '',
		value: attrs.value == null ? '' : String(attrs.value),
		// LuCI serializes every non-null attribute with setAttribute().
		checked: attrs.checked != null,
		disabled: attrs.disabled != null,
		style: {},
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
const modules = {
	view: { extend }, baseclass: { extend }, poll: {},
	ui: {
		showModal(title, children) {
			modalShows++;
			lastModal = { title, texts: flattenText(children) };
			const buttons = descendants({ children: children || [] })
				.filter(node => node.tag === 'button');
			modalConfirm = buttons[buttons.length - 1] || null;
		},
		hideModal() {}
	},
	rpc: { declare: spec => async (...args) => {
		calls.push({ method: spec.method, args });
		if (spec.method === 'status') {
			statusCalls++;
			return statusResponse;
		}
		if (spec.method === 'save') {
			if (deferredSave)
				return new Promise(resolve => { deferredSave.resolve = resolve; });
			return saveResponse;
		}
		return { ok: true };
	} },
	network: { fetchHostHints: async () => hints }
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
const last = list => list[list.length - 1];
const buttonNamed = (node, title) => descendants(node).find(item =>
	item.tag === 'button' && (item.children || []).includes(title));
const byId = (node, id) => descendants(node).find(item => item.attrs?.id === id);
const saveCalls = () => calls.filter(call => call.method === 'save');
const status = node => descendants(node).find(item => item.attrs?.role === 'status');
const values = node => flattenText([ node ]);
const rulePayload = overrides => ({
	network: 'lan', mac: 'aa:bb:cc:dd:ee:ff', up_kbit: 1000, down_kbit: 0,
	days: [], start: '', end: '', ...overrides
});

statusResponse = { ok: true, enabled: false, rules: [], revision: '9',
	state: 'disabled', active_count: 0, wan: 'ccmni1' };
const view = load('view/rg500l/ratelimit.js');
const root = view.render(await view.load());
assert.equal(byId(root, 'ratelimit-state').textContent, '已禁用');
assert.equal(byId(root, 'ratelimit-active').textContent, '生效规则：0 条');
assert.equal(byId(root, 'ratelimit-wan').textContent, 'WAN：ccmni1');
assert.equal(byId(root, 'ratelimit-enabled').checked, false);
assert.equal(buttonNamed(root, '添加规则').disabled, false);
assert.equal(buttonNamed(root, '保存').disabled, false);
assert(values(root).some(value => value.includes('最多 64 条')));

buttonNamed(root, '添加规则').attrs.click();
assert.equal(byId(root, 'rule-0-up').value, '0');
assert.equal(byId(root, 'rule-0-down').value, '0');
assert.equal(byId(root, 'rule-0-allday').checked, true);
assert.equal(byId(root, 'rule-0-mac').value, 'aa:bb:cc:dd:ee:ff');
assert(descendants(byId(root, 'rule-0-mac')).some(option =>
	(option.children || []).includes('phone (aa:bb:cc:dd:ee:ff)')));
assert.equal(byId(root, 'rule-0-network').value, 'lan');
assert(values(root).some(value => value.includes('每天全天')));
assert.equal(byId(root, 'rule-0-day-1').disabled, true);
assert.equal(byId(root, 'rule-0-start').disabled, true);
assert.equal(byId(root, 'rule-0-end').disabled, true);

// Both directions zero is invalid and never reaches the writer.
const before = saveCalls().length;
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert.equal(saveCalls().length, before);
assert.equal(modalConfirm, null);
assert.equal(status(root).textContent, '配置无效，请检查接入网、MAC、速率与时段。');

// The first real save carries four typed arguments and shows the CPU warning.
byId(root, 'rule-0-up').value = '1000';
byId(root, 'ratelimit-enabled').checked = true;
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert.equal(saveCalls().length, before);
assert(modalConfirm);
assert(lastModal.texts.some(value => value.includes('全机路由转发走 CPU')));
assert(lastModal.texts.some(value => value.includes('纯 LAN 互访不分类')));
saveResponse = { ok: true, enabled: true, revision: '10', state: 'active',
	active_count: 1, wan: 'ccmni1', rules: [ rulePayload({ up_kbit: 1000 }) ] };
modalConfirm.attrs.click();
await settle();
assert.equal(saveCalls().length, before + 1);
assert.deepEqual(last(saveCalls()).args, [ true, [ rulePayload({ up_kbit: 1000 }) ], '9', true ]);
assert.deepEqual(last(saveCalls()).args[1][0].days, []);
assert.equal(last(saveCalls()).args[1][0].start, '');
assert.equal(last(saveCalls()).args[1][0].end, '');
assert.equal(status(root).textContent, '已保存。');
assert.equal(byId(root, 'ratelimit-state').textContent, '生效中');
assert.equal(byId(root, 'ratelimit-active').textContent, '生效规则：1 条');
assert.equal(byId(root, 'ratelimit-enabled').checked, true);

// Timed rules serialize days and crossing-midnight times as typed values.
byId(root, 'rule-0-allday').checked = false;
byId(root, 'rule-0-allday').onchange();
assert.equal(byId(root, 'rule-0-day-1').disabled, false);
assert.equal(byId(root, 'rule-0-start').disabled, false);
assert.equal(byId(root, 'rule-0-end').disabled, false);
byId(root, 'rule-0-day-1').checked = true;
byId(root, 'rule-0-day-3').checked = true;
byId(root, 'rule-0-up').value = '10000000';
byId(root, 'rule-0-start').value = '23:30';
byId(root, 'rule-0-end').value = '06:00';
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert(modalConfirm);
saveResponse = { ok: true, enabled: true, revision: '11', state: 'active',
	active_count: 1, wan: 'ccmni1', rules: [ rulePayload({ up_kbit: 10000000,
		days: [ 1, 3 ], start: '23:30', end: '06:00' }) ] };
modalConfirm.attrs.click();
await settle();
assert.deepEqual(last(saveCalls()).args, [ true, [ rulePayload({ up_kbit: 10000000,
	days: [ 1, 3 ], start: '23:30', end: '06:00' }) ], '10', true ]);

// Numeric bounds and time/day validation stay in the UI.
const validSaveCount = saveCalls().length;
for (const invalid of [ '10000001', '-1', '1.5', 'abc' ]) {
	byId(root, 'rule-0-up').value = invalid;
	modalConfirm = null;
	buttonNamed(root, '保存').attrs.click();
	assert.equal(saveCalls().length, validSaveCount);
	assert.equal(modalConfirm, null);
	assert.equal(status(root).textContent, '配置无效，请检查接入网、MAC、速率与时段。');
}
byId(root, 'rule-0-up').value = '0';
byId(root, 'rule-0-down').value = '0';
buttonNamed(root, '保存').attrs.click();
assert.equal(saveCalls().length, validSaveCount);
byId(root, 'rule-0-down').value = '10000000';
byId(root, 'rule-0-day-1').checked = false;
byId(root, 'rule-0-day-3').checked = false;
byId(root, 'rule-0-start').value = '24:00';
buttonNamed(root, '保存').attrs.click();
assert.equal(saveCalls().length, validSaveCount);
byId(root, 'rule-0-start').value = '23:30';
byId(root, 'rule-0-day-1').checked = true;
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert(modalConfirm);
saveResponse = { ok: true, enabled: true, revision: '12', state: 'active',
	active_count: 1, wan: 'ccmni1', rules: [ rulePayload({ up_kbit: 0, down_kbit: 10000000,
		days: [ 1 ], start: '23:30', end: '06:00' }) ] };
modalConfirm.attrs.click();
await settle();
assert.deepEqual(last(saveCalls()).args, [ true, [ rulePayload({ up_kbit: 0,
	down_kbit: 10000000, days: [ 1 ], start: '23:30', end: '06:00' }) ], '11', true ]);

// A failed write refreshes read-only, keeps the draft and does not retry.
statusResponse = { ok: true, enabled: true, revision: '20', state: 'active',
	active_count: 1, wan: 'ccmni1', rules: [ rulePayload({ up_kbit: 0,
		down_kbit: 10000000, days: [ 1 ], start: '23:30', end: '06:00' }) ] };
saveResponse = { ok: false, error: 'stale' };
const failedAt = saveCalls().length;
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert(modalConfirm);
modalConfirm.attrs.click();
await settle();
assert.equal(saveCalls().length, failedAt + 1);
assert.equal(statusCalls, 2);
assert(status(root).textContent.includes('配置已被修改'));
assert(status(root).textContent.includes('状态已刷新；草稿保留。'));
assert.equal(byId(root, 'rule-0-down').value, '10000000');
assert.equal(byId(root, 'ratelimit-enabled').checked, true);
assert.equal(saveCalls().length, failedAt + 1);

saveResponse = { ok: false, error: 'busy' };
modalConfirm = null;
buttonNamed(root, '保存').attrs.click();
assert(modalConfirm);
modalConfirm.attrs.click();
await settle();
assert(status(root).textContent.includes('限速服务暂忙'));
assert(status(root).textContent.includes('状态已刷新；草稿保留。'));
assert.equal(saveCalls().length, failedAt + 2);

// An unresolved save keeps the in-flight guard closed and write controls off.
statusResponse = { ok: true, enabled: false, revision: '9', state: 'idle',
	active_count: 0, wan: 'ccmni1', rules: [ rulePayload({ days: [ 1 ],
		start: '23:30', end: '06:00' }) ] };
const flightView = load('view/rg500l/ratelimit.js');
const flight = flightView.render(await flightView.load());
assert.equal(byId(flight, 'rule-0-day-1').disabled, false);
assert.equal(byId(flight, 'rule-0-start').disabled, false);
const flightStart = saveCalls().length;
const flightShows = modalShows;
deferredSave = { resolve: null };
modalConfirm = null;
buttonNamed(flight, '保存').attrs.click();
assert(modalConfirm);
modalConfirm.attrs.click();
await settle();
assert.equal(saveCalls().length, flightStart + 1);
assert.equal(buttonNamed(flight, '保存').disabled, true);
assert.equal(byId(flight, 'ratelimit-enabled').disabled, true);
assert.equal(buttonNamed(flight, '添加规则').disabled, true);
assert.equal(byId(flight, 'rule-0-up').disabled, true);
assert.equal(byId(flight, 'rule-0-allday').disabled, true);
assert.equal(byId(flight, 'rule-0-day-1').disabled, true);
assert.equal(byId(flight, 'rule-0-start').disabled, true);
assert.equal(byId(flight, 'rule-0-end').disabled, true);
assert.equal(descendants(flight).find(node => node.tag === 'button' &&
	(node.children || []).includes('删除')).disabled, true);
const flightConfirm = modalConfirm;
buttonNamed(flight, '保存').attrs.click();
await settle();
assert.equal(modalShows, flightShows + 1);
assert.equal(saveCalls().length, flightStart + 1);
flightConfirm.attrs.click();
await settle();
assert.equal(saveCalls().length, flightStart + 1);
deferredSave.resolve({ ok: true, enabled: false, revision: '10', state: 'idle',
	active_count: 0, wan: 'ccmni1', rules: [ rulePayload({ days: [ 1 ],
		start: '23:30', end: '06:00' }) ] });
deferredSave = null;
await settle();
assert.equal(saveCalls().length, flightStart + 1);
assert.equal(buttonNamed(flight, '保存').disabled, false);
assert.equal(byId(flight, 'ratelimit-enabled').disabled, false);
assert.equal(buttonNamed(flight, '添加规则').disabled, false);
assert.equal(byId(flight, 'rule-0-up').disabled, false);
assert.equal(byId(flight, 'rule-0-allday').disabled, false);
assert.equal(byId(flight, 'rule-0-day-1').disabled, false);
assert.equal(byId(flight, 'rule-0-start').disabled, false);
assert.equal(byId(flight, 'rule-0-end').disabled, false);
assert.equal(status(flight).textContent, '已保存。');
const afterFlight = saveCalls().length;

// The 64-rule ceiling is enforced before rendering another row.
statusResponse = { ok: true, enabled: false, rules: [], revision: '9',
	state: 'disabled', active_count: 0, wan: 'ccmni1' };
const limitView = load('view/rg500l/ratelimit.js');
const limitRoot = limitView.render(await limitView.load());
for (let i = 0; i < 64; i++)
	buttonNamed(limitRoot, '添加规则').attrs.click();
assert.equal(buttonNamed(limitRoot, '添加规则').disabled, true);
buttonNamed(limitRoot, '添加规则').attrs.click();
assert.equal(status(limitRoot).textContent, '最多 64 条规则。');
assert.equal(saveCalls().length, afterFlight);

// Read-only sessions cannot mutate and keep the status read.
writePermission = false;
statusResponse = { ok: true, enabled: false, revision: '9', state: 'idle',
	active_count: 0, wan: 'ccmni1', rules: [ rulePayload({ days: [ 1 ],
		start: '23:30', end: '06:00' }) ] };
const readOnlyView = load('view/rg500l/ratelimit.js');
const readOnly = readOnlyView.render(await readOnlyView.load());
assert.equal(byId(readOnly, 'ratelimit-enabled').disabled, true);
assert.equal(buttonNamed(readOnly, '添加规则').disabled, true);
assert.equal(buttonNamed(readOnly, '保存').disabled, true);
assert.equal(byId(readOnly, 'rule-0-up').disabled, true);
assert.equal(byId(readOnly, 'rule-0-allday').disabled, true);
assert.equal(byId(readOnly, 'rule-0-day-1').disabled, true);
assert.equal(byId(readOnly, 'rule-0-start').disabled, true);
assert.equal(byId(readOnly, 'rule-0-end').disabled, true);
assert.equal(descendants(readOnly).find(node => node.tag === 'button' &&
	(node.children || []).includes('删除')).disabled, true);
modalConfirm = null;
buttonNamed(readOnly, '保存').attrs.click();
assert.equal(modalConfirm, null);
assert.equal(status(readOnly).textContent, '当前会话无写权限，仅可查看。');
assert.equal(saveCalls().length, afterFlight);

// A failed status read disables the save button and shows an explicit state.
writePermission = true;
statusResponse = { ok: false, error: 'unavailable' };
const failedView = load('view/rg500l/ratelimit.js');
const failedRoot = failedView.render(await failedView.load());
assert.equal(byId(failedRoot, 'ratelimit-state').textContent, '无法读取');
assert.equal(byId(failedRoot, 'ratelimit-active').textContent, '');
assert.equal(byId(failedRoot, 'ratelimit-wan').textContent, '');
assert.equal(buttonNamed(failedRoot, '保存').disabled, true);
assert.equal(buttonNamed(failedRoot, '添加规则').disabled, false);
