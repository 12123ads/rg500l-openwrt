import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const [resources] = process.argv.slice(2);
const emitSave = process.argv.includes('--emit-save');
let readResponse = { ok: false };
let writeResponse = { ok: false };
let calls = [];
let modalConfirm = null;

function descendants(node) {
	return [node, ...(node.children || []).flatMap(child =>
		typeof child === 'object' ? descendants(child) : [])];
}
function textValues(node) {
	return descendants(node).flatMap(child =>
		[String(child.textContent ?? ''), ...(child.children || []).filter(c => typeof c === 'string')]);
}
function element(tag, attrs = {}, children = []) {
	const node = {
		tag, attrs, children: [], textContent: '',
		value: attrs.value == null ? '' : String(attrs.value),
		checked: attrs.checked === true,
		disabled: attrs.disabled === true,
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
const E = element;
const extend = value => value;
const modules = {
	baseclass: { extend },
	rpc: { declare: spec => async (...args) => {
		calls.push({ method: spec.method, args });
		if (spec.method === 'cell_schedule')
			return readResponse;
		if (spec.method === 'cell_schedule_set')
			return writeResponse;
		return { ok: true };
	} },
	ui: {
		showModal(title, children) {
			const buttons = (children || []).filter(node => node.tag === 'button');
			modalConfirm = buttons[buttons.length - 1] || null;
		},
		hideModal() {}
	}
};
function load(path) {
	const code = readFileSync(join(resources, path), 'utf8');
	const imports = [...code.matchAll(/^'require (\S+?)(?: as (\w+))?';$/gm)];
	return Function('E', 'document', 'L', ...imports.map(m => m[2] || m[1]), code)(
		element, { addEventListener() {} }, {},
		...imports.map(m => modules[m[1]]));
}
const settle = (ms = 30) => new Promise(resolve => setTimeout(resolve, ms));
const last = list => list[list.length - 1];
const buttonNamed = (node, title) => descendants(node).find(item =>
	item.tag === 'button' && item.children.includes(title));
const byLabel = (node, label) => descendants(node).find(item =>
	item.attrs?.['aria-label'] === label);
const rowFor = (node, id) => {
	const cell = descendants(node).find(item => item.tag === 'td' && item.textContent === id);
	return cell?.parent || null;
};
const status = node => descendants(node).find(item => item.attrs?.role === 'status');
const values = node => textValues(node);
const setCalls = () => calls.filter(call => call.method === 'cell_schedule_set');
const readCalls = () => calls.filter(call => call.method === 'cell_schedule');

function makeButton(title, click, enabled = true) {
	const node = E('button', { type: 'button', 'class': 'cbi-button cbi-button-action', click }, [ title ]);
	node.disabled = !enabled;
	return node;
}
function makeRun() {
	return async (request, display, write, after, onFailure) => {
		let data;
		try {
			data = await request();
		} catch (e) {
			return onFailure ? onFailure(null, '请求失败，结果未知。') : '请求失败，结果未知。';
		}
		if (!data || data.ok !== true)
			return onFailure ? onFailure(data, '未取得有效结果。') : '未取得有效结果。';
		if (after) await after(data);
		return display ? display(data) : '';
	};
}
function baseStatus(overrides = {}) {
	return {
		ok: true, enabled: false, revision: 5, max_rules: 64,
		rules: [ { id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ],
			all_day: false, start: '23:30', end: '06:00' } ],
		phase: 'idle', clock: { trusted: true, source: 'ntp' }, window: null,
		baseline_known: true, baseline: [], restore_pending: false,
		manual_override: false, needs_tick: false, owned_generation: 'internal',
		...overrides
	};
}

const component = load('rg500l/cell-schedule.js');
if (emitSave) {
	readResponse = baseStatus();
	writeResponse = { ok: false, error: 'emit-save' };
	const emitSection = component.section(makeButton, makeRun(), true, true);
	await settle();
	buttonNamed(emitSection, '保存排程…').attrs.click();
	assert(modalConfirm, 'expected confirmation modal');
	modalConfirm.attrs.click();
	await settle();
	const call = last(setCalls());
	assert(call, 'expected cell_schedule_set call');
	assert.equal(call.args.length, 4);
	assert.equal(Number.isInteger(call.args[0]), true);
	assert.equal(call.args[1], false);
	assert.equal(call.args[3], true);
	console.log('CELL_SCHEDULE_SET_ARGS ' + JSON.stringify(call.args));
	process.exit(0);
}
readResponse = baseStatus();
const section = component.section(makeButton, makeRun(), true, true);
await settle();
assert(values(section).some(value => value.includes('阶段：空闲（当前无生效时段）')));
assert(values(section).some(value => value.includes('设备时间：已受信（NTP）')));
assert(values(section).some(value => value.includes('原配置基线：已确认（空列表）')));
assert(values(section).some(value => value.includes('已提交开关：未启用')));
assert(!values(section).some(value => value.includes('internal')));
assert(!values(section).some(value => value.includes('owned_generation')));
assert(!values(section).some(value => value.includes('revision')));
assert.equal(readCalls().length, 1);
assert.equal(buttonNamed(section, '保存排程…').disabled, false);

// Cross-midnight r1 and adjacent r2 are both legal; IDs survive edit/order.
assert.equal(byLabel(section, 'r1 开始').value, '23:30');
assert.equal(byLabel(section, 'r1 结束').value, '06:00');
buttonNamed(section, '添加规则').attrs.click();
await settle();
assert(rowFor(section, 'r2'));
assert.equal(byLabel(section, 'r2 制式').value, 'NR');
assert.equal(byLabel(section, 'r2 全天').checked, true);
assert(byLabel(section, 'r2 开始').disabled, true);
byLabel(section, 'r2 ARFCN').value = '1650';
byLabel(section, 'r2 PCI').value = '467';
byLabel(section, 'r2 全天').checked = false;
byLabel(section, 'r2 开始').disabled = false;
byLabel(section, 'r2 结束').disabled = false;
for (const day of [ 2, 3, 4, 5, 6, 7 ])
	byLabel(section, 'r2 星期 ' + day).checked = false;
byLabel(section, 'r2 开始').value = '06:00';
byLabel(section, 'r2 结束').value = '07:00';
buttonNamed(section, '保存排程…').attrs.click();
assert.equal(setCalls().length, 0);
assert(modalConfirm);
writeResponse = { ok: true, accepted: true, revision: 6, phase: 'active' };
readResponse = baseStatus({ revision: 6, phase: 'active', rules: [
	{ id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ], all_day: false,
		start: '23:30', end: '06:00' },
	{ id: 'r2', rat: 'NR', arfcn: 1650, pci: 467, days: [ 1 ], all_day: false,
		start: '06:00', end: '07:00' }
] });
modalConfirm.attrs.click();
await settle();
assert.equal(setCalls().length, 1);
assert.deepEqual(setCalls()[0].args, [ 5, false, [
	{ id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ], all_day: false,
		start: '23:30', end: '06:00' },
	{ id: 'r2', rat: 'NR', arfcn: 1650, pci: 467, days: [ 1 ], all_day: false,
		start: '06:00', end: '07:00' }
], true ]);
assert(values(section).some(value => value.includes('排程已提交（已接受）。')));

buttonNamed(rowFor(section, 'r2'), '上移').attrs.click();
await settle();
buttonNamed(section, '保存排程…').attrs.click();
assert.equal(setCalls().length, 1);
assert(modalConfirm);
writeResponse = { ok: true, accepted: true, revision: 7, phase: 'active' };
readResponse = baseStatus({ revision: 7, phase: 'active', rules: [
	{ id: 'r2', rat: 'NR', arfcn: 1650, pci: 467, days: [ 1 ], all_day: false,
		start: '06:00', end: '07:00' },
	{ id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ], all_day: false,
		start: '23:30', end: '06:00' }
] });
modalConfirm.attrs.click();
await settle();
assert.equal(setCalls().length, 2);
assert.deepEqual(setCalls()[1].args[2].map(rule => rule.id), [ 'r2', 'r1' ]);
assert.equal(Number.isInteger(setCalls()[1].args[0]), true);
assert.equal(setCalls()[1].args[0], 6);
assert.deepEqual(setCalls()[1].args[2][0], { id: 'r2', rat: 'NR', arfcn: 1650, pci: 467,
	days: [ 1 ], all_day: false, start: '06:00', end: '07:00' });

// Invalid drafts never reach the setter and never open a confirm.
const before = setCalls().length;
byLabel(section, 'r2 ARFCN').value = '3279166';
buttonNamed(section, '保存排程…').attrs.click();
assert.equal(setCalls().length, before);
assert(values(section).some(value => value.includes('规则 r2 的 ARFCN 超出 NR 范围。')));
byLabel(section, 'r2 ARFCN').value = '1650';
byLabel(section, 'r2 PCI').value = '1008';
buttonNamed(section, '保存排程…').attrs.click();
assert(values(section).some(value => value.includes('规则 r2 的 PCI 超出 NR 范围。')));
byLabel(section, 'r2 PCI').value = '467';
byLabel(section, 'r2 开始').value = '06:00';
byLabel(section, 'r2 结束').value = '06:00';
buttonNamed(section, '保存排程…').attrs.click();
assert(values(section).some(value => value.includes('规则 r2 的起止时间不能相同。')));
byLabel(section, 'r2 开始').value = '6:00';
byLabel(section, 'r2 结束').value = '07:00';
buttonNamed(section, '保存排程…').attrs.click();
assert(values(section).some(value => value.includes('规则 r2 的起止时间须为 HH:MM。')));
byLabel(section, 'r2 开始').value = '06:00';
for (const day of [ 1, 2, 3, 4, 5, 6, 7 ])
	byLabel(section, 'r2 星期 ' + day).checked = false;
buttonNamed(section, '保存排程…').attrs.click();
assert(values(section).some(value => value.includes('规则 r2 至少选择一个星期。')));
byLabel(section, 'r2 星期 1').checked = true;
byLabel(section, 'r2 全天').checked = true;
assert.equal(setCalls().length, before);

// Failure keeps the draft and IDs, refreshes read-only, and does not retry.
writeResponse = { ok: false, error: 'stale' };
readResponse = baseStatus({ revision: 8, phase: 'active', rules: [
	{ id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ], all_day: false,
		start: '23:30', end: '06:00' },
	{ id: 'r2', rat: 'NR', arfcn: 1650, pci: 467, days: [ 1 ], all_day: false,
		start: '06:00', end: '07:00' }
] });
const beforeFailure = setCalls().length;
buttonNamed(section, '保存排程…').attrs.click();
assert(modalConfirm);
modalConfirm.attrs.click();
await settle();
assert.equal(setCalls().length, beforeFailure + 1);
assert(values(section).some(value => value.includes('未自动重试')));
assert(values(section).some(value => value.includes('规则 ID 保留') ||
	value.includes('草稿与规则 ID 保留')));
assert(rowFor(section, 'r2'));
assert.equal(byLabel(section, 'r2 ARFCN').value, '1650');
assert.equal(setCalls().length, beforeFailure + 1);
writeResponse = { ok: true, accepted: true, revision: 9, phase: 'active' };
readResponse = baseStatus({ revision: 9, phase: 'active', rules: [
	{ id: 'r2', rat: 'NR', arfcn: 1650, pci: 467, days: [ 1 ], all_day: true,
		start: '', end: '' },
	{ id: 'r1', rat: 'NR', arfcn: 620640, pci: 677, days: [ 1 ], all_day: false,
		start: '23:30', end: '06:00' }
] });
buttonNamed(section, '保存排程…').attrs.click();
modalConfirm.attrs.click();
await settle();
assert.equal(setCalls().length, beforeFailure + 2);
assert.equal(Number.isInteger(last(setCalls()).args[0]), true);
assert.equal(last(setCalls()).args[0], 8);
assert.deepEqual(last(setCalls()).args[2][0], { id: 'r2', rat: 'NR', arfcn: 1650, pci: 467,
	days: [ 1 ], all_day: true, start: '', end: '' });

// Manual takeover, unknown baseline and needs_review render as explicit states.
readResponse = baseStatus({ enabled: true, phase: 'manual', manual_override: true,
	baseline_known: false, window: { rule_id: 'r2', start_day: '2026-12-24',
		end_epoch: 1766617200 } });
buttonNamed(section, '读取排程状态').attrs.click();
await settle();
assert(values(section).some(value => value.includes('阶段：手工接管，排程暂停')));
assert(values(section).some(value => value.includes('手工接管：是（排程暂停）')));
assert(values(section).some(value => value.includes('原配置基线：未知')));
assert(values(section).some(value => value.includes('原配置基线未知：请先在“多小区列表锁”区')));
assert(values(section).some(value => value.includes('规则 r2') && value.includes('（设备本地）')));
assert(values(section).some(value => value.includes('（UTC）')));
const readCount = readCalls().length;
readResponse = baseStatus({ phase: 'needs_review' });
buttonNamed(section, '读取排程状态').attrs.click();
await settle();
assert(values(section).some(value => value.includes('阶段：需人工核对（未自动重试）')));
assert(values(section).some(value => value.includes('不会自动重试')));
assert.equal(readCalls().length, readCount + 1);
assert.equal(setCalls().length, beforeFailure + 2);

// Server limits are honored; the component never invents a 65th rule.
readResponse = baseStatus({ max_rules: 2 });
calls = [];
const limited = component.section(makeButton, makeRun(), true, true);
await settle();
buttonNamed(limited, '添加规则').attrs.click();
await settle();
assert(values(limited).some(value => value.includes('规则 2 / 2')));
assert.equal(buttonNamed(limited, '添加规则').disabled, true);
buttonNamed(limited, '添加规则').attrs.click();
assert(values(limited).some(value => value.includes('最多 2 条规则。')));
assert.equal(setCalls().length, 0);

// Read-only renders the note and refuses writes without a modal.
readResponse = baseStatus();
writeResponse = { ok: true, accepted: true, revision: 6, phase: 'idle' };
const readOnly = component.section(makeButton, makeRun(), true, false);
await settle();
assert(values(readOnly).some(value => value.includes('当前会话无写权限，仅可查看。')));
assert.equal(buttonNamed(readOnly, '添加规则').disabled, true);
assert.equal(buttonNamed(readOnly, '保存排程…').disabled, true);
assert.equal(byLabel(readOnly, 'r1 ARFCN').disabled, true);
buttonNamed(readOnly, '保存排程…').attrs.click();
assert.equal(setCalls().length, 0);

// Without read support the section is visible but does not call the reader.
readResponse = baseStatus();
calls = [];
const unreadable = component.section(makeButton, makeRun(), false, true);
await settle();
assert(values(unreadable).some(value => value.includes('当前运行集不提供排程读取。')));
assert.equal(buttonNamed(unreadable, '读取排程状态').disabled, true);
assert.equal(readCalls().length, 0);
