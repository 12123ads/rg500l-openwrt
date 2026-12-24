import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const [resources, fixturePath] = process.argv.slice(2);
const fixture = JSON.parse(readFileSync(fixturePath));
function descendants(node) {
	return [node, ...(node.children || []).flatMap(descendants)];
}
function element(tag, attrs = {}, children = []) {
	const node = {
		tag, attrs, children, textContent: '', value: attrs.value == null ? '' : String(attrs.value),
		appendChild(child) {
			if (child && typeof child === 'object') child.parent = node;
			this.children.push(child);
		},
		replaceChildren(...next) {
			for (const c of next) if (c && typeof c === 'object') c.parent = node;
			this.children = next;
		},
		remove() { const p = this.parent; if (p) p.children = p.children.filter(c => c !== node); },
		querySelectorAll() { return descendants(this).filter(n => n.tag === 'button' && !n.disabled); }
	};
	if (tag === 'select') Object.defineProperty(node, 'selectedOptions', { get() {
		return (this.children || []).filter(option => String(option.attrs?.value) === String(this.value));
	} });
	for (const c of children) if (c && typeof c === 'object') c.parent = node;
	return node;
}
const extend = x => x;
let snapshot, controlsResponse = null, queryResponse = {}, sequence = [], inFlight = 0, peak = 0, writeResponse = {}, detailGate = null, calls = [];
const modules = {
	view: { extend }, baseclass: { extend }, ui: { showModal(title, children) {
		const buttons = (children || []).filter(node => node.tag === 'button');
		const confirm = buttons[buttons.length - 1];
		if (confirm) confirm.attrs.click();
	}, hideModal() {} }, poll: {},
	rpc: { declare: spec => async (...args) => {
		calls.push({ method: spec.method, args });
		if (spec.method === 'controls' || spec.method === 'detail') {
			sequence.push(spec.method);
			inFlight++;
			peak = Math.max(peak, inFlight);
			await new Promise(resolve => setTimeout(resolve, 0));
			inFlight--;
		}
		if (spec.method === 'detail') {
			if (detailGate) await detailGate;
			return snapshot;
		}
		if (spec.method === 'controls') return controlsResponse;
		if (['query','plmn','flight'].includes(spec.method)) return queryResponse;
		if (spec.method === 'mimo') return {ok:true,LTE:0,NR:1};
		if (spec.method === 'endc') return {ok:true,endc_available:1,dcnr_restricted:null};
		if (['mimo_set','plmn_set','flight_set'].includes(spec.method)) {
			if (writeResponse instanceof Error) throw writeResponse;
			return writeResponse;
		}
		if (['set_mode', 'set_cells', 'set_bands', 'lock'].includes(spec.method)) return writeResponse;
		return {};
	} },
	'rg500l.link': { read: async () => [null, null], disabled: () => true, command: async () => false }
};
function load(path) {
	const code = readFileSync(join(resources, path), 'utf8');
	const imports = [...code.matchAll(/^'require (\S+?)(?: as (\w+))?';$/gm)];
	return Function('E', 'document', 'L', ...imports.map(m => m[2] || m[1]), code)(
		element, { addEventListener() {} },
		{ hasViewPermission: () => true, resolveDefault: (promise, fallback) => promise.catch(() => fallback) },
		...imports.map(m => modules[m[1]]));
}
const textValues = node => descendants(node).map(n => String(n.textContent ?? ''));
const optionValues = node => descendants(node).filter(n => n.tag === 'option').map(n =>
	(n.children || []).map(c => typeof c === 'string' ? c : String(c.textContent ?? '')).join(''));
const selectByName = (node, name) =>
	descendants(node).find(n => n.tag === 'select' && n.attrs?.['aria-label'] === name);
const buttonNamed = (node, title) => descendants(node).find(n => n.tag === 'button' && n.children.includes(title));
const bandBoxes = node => descendants(node).filter(n => n.tag === 'input' &&
	n.attrs?.type === 'checkbox' && n.attrs?.value != null);
const bandValue = (node, value) => bandBoxes(node).find(box => box.attrs?.value === String(value));

const settle = () => new Promise(resolve => setTimeout(resolve, 10));
modules['rg500l.metrics'] = load('rg500l/metrics.js');
modules['rg500l.radio'] = load('rg500l/radio.js');
modules['rg500l.cell-schedule'] = load('rg500l/cell-schedule.js');
{
	const rf = load('view/rg500l/mobile.js');
	const start = calls.length;
	await rf.load();
	const page = rf.render([{ril:true,rf:true},null]);
	assert(!calls.slice(start).some(c => ['mimo','endc','mimo_set','plmn','plmn_set','flight','flight_set'].includes(c.method)));
	const readRows = () => Object.fromEntries(descendants(page)
		.filter(n => n.tag === 'tr' && n.children.length === 2)
		.map(n => [n.children[0].children?.[0], n.children[1].textContent]));
	await buttonNamed(page, '读取 MIMO 配置').attrs.click(); await settle();
	assert.equal(readRows()['LTE 4×4 MIMO 配置'],'关闭');
	assert.equal(readRows()['NR 4×4 MIMO 配置'],'启用');
	assert.equal(readRows()['EN-DC 可用标志'],'尚未查询');
	await buttonNamed(page, '读取 EN-DC 标志').attrs.click(); await settle();
	assert.equal(readRows()['EN-DC 可用标志'],'可用');
	assert.equal(readRows()['DCNR 受限标志'],'未上报');
	const show = modules.ui.showModal;
	let confirm;
	modules.ui.showModal = (title, nodes) => { confirm = nodes.at(-1); };
	selectByName(page,'MIMO 制式').value='NR';
	selectByName(page,'4×4 MIMO 配置').value='1';
	const before = calls.length;
	buttonNamed(page,'设置 4×4 MIMO').attrs.click();
	assert(confirm && calls.length === before);
	writeResponse={ok:false,accepted:true,rat:'NR',mode:0,error:'unconfirmed'};
	confirm.attrs.click(); await settle();
	assert.deepEqual(calls.slice(before),[{method:'mimo_set',args:['NR',1,true]}]);
	assert.equal(readRows()['NR 4×4 MIMO 配置'],'关闭');
	for (const [response, expected] of [
		[{ok:false,error:'busy'},'启用'], [{ok:false,error:'invalid'},'启用'],
		[{ok:false,error:'unconfirmed',rat:'NR',mode:null},'未上报'], [new Error('transport'),'未上报']
	]) {
		await buttonNamed(page,'读取 MIMO 配置').attrs.click();
		writeResponse=response;
		const first=calls.length;
		buttonNamed(page,'设置 4×4 MIMO').attrs.click();
		confirm.attrs.click(); await settle();
		assert.deepEqual(calls.slice(first),[{method:'mimo_set',args:['NR',1,true]}]);
		assert.equal(readRows()['NR 4×4 MIMO 配置'],expected);
		assert.equal(readRows()['LTE 4×4 MIMO 配置'],'关闭');
	}
	queryResponse={ok:true,mode:0,plmn:'46001',act:11};
	await buttonNamed(page,'读取驻网信息').attrs.click();
	assert.equal(readRows()['数字运营商读回'],'46001');
	const selection=selectByName(page,'选网模式');
	selection.value='manual'; selection.onchange();
	const digits=descendants(page).find(n => n.attrs?.['aria-label'] === '数字 PLMN');
	assert.equal(digits.disabled,false);
	digits.value='001001'; selectByName(page,'选网接入制式').value='12';
	writeResponse={ok:true,accepted:true,callback_status:0};
	const pending=calls.length;
	buttonNamed(page,'提交选网请求').attrs.click();
	assert.equal(calls.length,pending);
	confirm.attrs.click(); await settle();
	assert.deepEqual(calls.slice(pending),[{method:'plmn_set',args:[1,'001001',12,true]}]);
	assert.equal(readRows()['最近选网请求'],'回调已确认接受');
	assert.equal(readRows()['数字运营商读回'],'待核对');
	queryResponse={ok:true,mode:1,plmn:'001001',act:11};
	await buttonNamed(page,'读取驻网信息').attrs.click();
	assert.equal(readRows()['选网模式读回'],'手动');
	queryResponse={ok:true,desired:1,cfun:1,gate:'hold',network:'pending'};
	await buttonNamed(page,'读取飞行模式').attrs.click();
	assert.equal(readRows()['期望飞行模式'],'启用');
	assert.equal(readRows()['基带 CFUN 读回'],'1（完整功能）');
	assert.equal(readRows()['最近网络执行状态'],'等待链路状态');
	selectByName(page,'期望飞行模式').value='0';
	writeResponse={ok:true,saved:true,desired:0,cfun:1,gate:'hold',network:'paused'};
	const flightStart=calls.length;
	buttonNamed(page,'设置飞行模式').attrs.click();
	assert.equal(calls.length,flightStart);
	confirm.attrs.click(); await settle();
	assert.deepEqual(calls.slice(flightStart),[{method:'flight_set',args:[0,true]}]);
	assert.equal(readRows()['期望飞行模式'],'关闭');
	assert.equal(readRows()['数据准入策略'],'禁止拨号');
	assert.equal(readRows()['最近网络执行状态'],'已确认暂停');
	modules.ui.showModal=show; queryResponse={}; writeResponse={}; calls.length=start; sequence.length=0; peak=0;
}
const view = load('view/rg500l/mobile.js').render({});
const queryButton = buttonNamed(view, '查询小区');
const panel = descendants(view).find(n => n.attrs?.class === 'rg-cells');
async function display(data) {
	snapshot = data;
	queryButton.attrs.click();
	await settle();
	return descendants(panel);
}
const tableRows = nodes => nodes.filter(n => n.tag === 'tr').map(n => n.children.map(c => c.textContent));
const full = await display(fixture.available);
const rows = tableRows(full);
assert(rows.some(row => row[1] === '主载波（PCC）' && row[3] === 33 && row[4] === 240 && row[6] === -99));
assert(rows.some(row => row[1] === '辅载波（SCC）' && row[3] === 33 && row[4] === 200 &&
	row[5] === '2' && row[6] === -112));
assert(rows.some(row => row[0] === 'NR' && row[1] === '服务小区' && row[3] === 240 && row[4] === 33));
assert(rows.some(row => row[0] === 'NR' && row[1] === '辅载波' && row[3] === 200 && row[4] === 33));
assert(rows.some(row => row[0] === 'NR' && row[1] === '未确认' && row[3] === 200 && row[4] === 44));
assert(rows.some(row => row[0] === 'NR' && row[1] === '邻区' && row[3] === 627264 && row[4] === 44 &&
	row[5] === -109 && row[7] === 0));
const onlyCarriers = await display({ ok: true, cells: [], carriers: fixture.available.carriers });
const onlyRows = tableRows(onlyCarriers);
for (const role of ['主载波（PCC）', '辅载波（SCC）'])
	assert.deepEqual(onlyRows.find(row => row[1] === role).slice(6), ['未上报', '未上报', '未上报']);
const samePci = await display({ ok: true,
	cells: [{ rat: 'NR', pci: 677, arfcn: 620640, band: 78, rsrp: -90, rsrq: -10, sinr: 4, role: 'serving' }],
	carriers: [{ rat: 'NR', role: 'PCC', band: 78, pci: 677, arfcn: 620640 },
		{ rat: 'NR', role: 'SCC', band: 78, pci: 677, arfcn: 627264, state: 2 }] });
const scc = tableRows(samePci).find(row => row[1] === '辅载波（SCC）');
assert.equal(scc[4], 627264);
assert.deepEqual(scc.slice(6), ['未上报', '未上报', '未上报']);
assert((await display(fixture.empty)).includes('当前未上报载波记录。'));
assert((await display(fixture.unavailable)).includes('暂未取得载波信息。'));

const controlsState = {
	ok: true,
	mode: { current: 'nr', raw: 2, supported: ['auto', 'lte', 'nr'] },
	bands: { LTE: [3], NR: [78] },
	supported_bands: { LTE: [1, 3, 5], NR: [41, 78] },
	can_restore_bands: { LTE: false, NR: true },
	single: { enabled: true, rat: 'NR', arfcn: 620640, pci: 677, mode: 1 },
	list: { source: 'accepted', enabled: true, cells: [{ rat: 'NR', arfcn: 627264, pci: 677 }] },
	max_cells_per_rat: 2
};
const configured = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const values = textValues(configured);
assert(values.includes('仅 5G NR（原始值 2）'));
assert(values.includes('LTE B3，NR n78'));
assert(values.includes('已启用 · NR · ARFCN 620640 · PCI 677 · 模式码 1'));
const cellText = cell => typeof cell === 'string' ? cell :
	(cell.textContent || (cell.children || []).filter(c => typeof c === 'string').join(''));
const stateRows = node => {
	const table = descendants(node).find(n => n.tag === 'table');
	return table.children.map(row => row.children.map(cellText));
};
assert.deepEqual(stateRows(configured).find(row => row[0] === '列表锁'),
	['列表锁', '上次已接受的列表配置 · 1 个小区']);
const acceptedEmpty = load('view/rg500l/mobile.js').render([{},
	{ ...controlsState, list: { source: 'accepted', enabled: false, cells: [] } }]);
assert.deepEqual(stateRows(acceptedEmpty).find(row => row[0] === '列表锁'),
	['列表锁', '上次已接受的列表配置 · 空（解除请求已接受）']);
const unknownList = load('view/rg500l/mobile.js').render([{}, { ...controlsState, list: null }]);
assert.deepEqual(stateRows(unknownList).find(row => row[0] === '列表锁'),
	['列表锁', '未读取到（不据此判断锁状态）']);
const modemList = load('view/rg500l/mobile.js').render([{}, { ...controlsState,
	list: { source: 'modem', enabled: true, cells: [{ rat: 'NR', arfcn: 627264, pci: 677 }] } }]);
assert.deepEqual(stateRows(modemList).find(row => row[0] === '列表锁'),
	['列表锁', '设备读回 · 已启用 · 1 个小区']);
const modes = selectByName(configured, '网络模式');
assert.deepEqual(optionValues(modes), ['自动', '仅 4G LTE', '仅 5G NR']);
assert.equal(modes.value, 'nr');
assert.deepEqual(optionValues(selectByName(configured, '操作')), ['锁定小区', '解除单小区锁']);
assert.deepEqual(optionValues(selectByName(configured, '当前频段配置')), ['n41', 'n78']);
const atItem = selectByName(configured, '查询项');
assert.deepEqual(optionValues(atItem).slice(-2), ['5QI · 5G QoS', 'QCI · 4G EPS']);
const atButton = buttonNamed(configured, '查询');
const statusText = () => descendants(configured).find(n => n.attrs?.role === 'status').textContent;
atItem.value = '5qi';
queryResponse = { ok: true, value: [{ cid: 1, value: '6' }, { cid: 1, value: '9' }] };
atButton.attrs.click();
await settle();
assert.equal(statusText(), 'CID 1：5QI 6；CID 1：5QI 9');
atItem.value = 'qci';
queryResponse = { ok: false, error: 'not_reported' };
atButton.attrs.click();
await settle();
assert.equal(statusText(), '当前未上报该记录。');
queryResponse = { ok: false, error: 'unsupported' };
atButton.attrs.click();
await settle();
assert.equal(statusText(), '当前运行集不支持此操作。');
const restore = buttonNamed(configured, '恢复原频段配置');
assert.equal(restore.disabled, false);
const rat = selectByName(configured, '制式');
rat.value = 'LTE';
rat.onchange();
assert.deepEqual(optionValues(selectByName(configured, '当前频段配置')), ['B1', 'B3', 'B5']);
assert(textValues(configured).includes('B3'));
assert.equal(restore.disabled, true);
assert(textValues(configured).includes('当前制式没有可恢复的原频段配置。'));
assert(!optionValues(configured).includes('恢复该制式全部频段'));
rat.value = 'NR';
rat.onchange();
assert.deepEqual(bandBoxes(configured).map(box => box.attrs.value), ['41', '78']);
assert.equal(bandValue(configured, '78').checked, true);
assert.equal(bandValue(configured, '41').checked, false);
assert(textValues(configured).includes('n78'));
assert(!textValues(configured).includes('B78'));

controlsResponse = controlsState;
snapshot = { ok: true, cells: [], carriers: [] };
const bandsView = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const bandsStatus = descendants(bandsView).find(n => n.attrs?.role === 'status');
writeResponse = { ok: true };
calls = [];
bandValue(bandsView, '41').checked = true;
buttonNamed(bandsView, '应用频段').attrs.click();
await settle();
assert.deepEqual(calls.find(call => call.method === 'set_bands').args, ['NR', [41, 78], true]);
assert.equal(bandsStatus.textContent, '频段白名单已提交（基带接受）。配置已重新读取。当前接入已重新读取。');
assert.equal(bandValue(bandsView, '41').checked, false);

bandValue(bandsView, '78').checked = false;
calls = [];
buttonNamed(bandsView, '应用频段').attrs.click();
assert.equal(bandsStatus.textContent, '请至少选择一个频段；禁用整个制式请使用“网络模式”。');
assert.equal(calls.filter(call => call.method === 'set_bands').length, 0);

const draftBands = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
controlsResponse = { ...controlsState, bands: { LTE: [3], NR: [78] } };
snapshot = { ok: true, cells: [], carriers: [] };
bandValue(draftBands, '78').checked = false;
bandValue(draftBands, '41').checked = true;
bandValue(draftBands, '41').onchange();
buttonNamed(draftBands, '刷新读回').attrs.click();
await settle();
assert.equal(bandValue(draftBands, '41').checked, true);
assert.equal(bandValue(draftBands, '78').checked, false);
buttonNamed(draftBands, '载入当前配置').attrs.click();
assert.equal(bandValue(draftBands, '41').checked, false);
assert.equal(bandValue(draftBands, '78').checked, true);

const failedBands = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const failedStatus = descendants(failedBands).find(n => n.attrs?.role === 'status');
controlsResponse = { ...controlsState, bands: { LTE: [3], NR: [41] } };
snapshot = { ok: true, cells: [], carriers: [] };
writeResponse = { ok: false, error: 'unconfirmed' };
calls = [];
bandValue(failedBands, '78').checked = false;
bandValue(failedBands, '41').checked = true;
buttonNamed(failedBands, '应用频段').attrs.click();
await settle();
assert.equal(calls.filter(call => call.method === 'set_bands').length, 1);
assert.equal(calls.filter(call => call.method === 'controls').length, 1);
assert(failedStatus.textContent.startsWith('基带未确认，请先核对现有状态。'));
assert(failedStatus.textContent.includes('配置已重新读取。'));
assert(!failedStatus.textContent.includes('已提交'));
assert.deepEqual(stateRows(failedBands).find(row => row[0] === '当前频段配置'),
	['当前频段配置', 'LTE B3，NR n41']);
assert.equal(bandValue(failedBands, '41').checked, true);
assert.equal(bandValue(failedBands, '78').checked, false);

controlsResponse = controlsState;
snapshot = { ok: true, cells: [], carriers: [] };
writeResponse = { ok: true };
calls = [];
buttonNamed(failedBands, '恢复原频段配置').attrs.click();
await settle();
assert.deepEqual(calls.find(call => call.method === 'lock').args, ['NR', 0, -1, -1, true]);
assert(failedStatus.textContent.includes('恢复原频段配置已提交。配置已重新读取。'));

const single = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
controlsResponse = controlsState;
snapshot = { ok: true, cells: [], carriers: [] };
writeResponse = { ok: true };
calls = [];
const cellMode = selectByName(single, '操作');
cellMode.value = 'clear';
cellMode.onchange();
buttonNamed(single, '检查设置…').attrs.click();
await settle();
assert.deepEqual(calls.find(call => call.method === 'lock').args, ['NR', 0, 0, 0, true]);
const lockView = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
selectByName(lockView, '当前频段配置').value = '78';
descendants(lockView).find(n => n.tag === 'input' && n.attrs?.['aria-label'] === 'ARFCN').value = '620640';
descendants(lockView).find(n => n.tag === 'input' && n.attrs?.['aria-label'] === 'PCI').value = '677';
calls = [];
buttonNamed(lockView, '检查设置…').attrs.click();
await settle();
assert.deepEqual(calls.find(call => call.method === 'lock').args, ['NR', 78, 620640, 677, true]);

const live = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
controlsResponse = controlsState;
snapshot = { ok: true,
	cells: [{ rat: 'NR', pci: 677, arfcn: 627264, role: 'serving', rsrp: -90 }],
	carriers: [{ rat: 'NR', role: 'PCC', pci: 677, arfcn: 627264 }] };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('当前服务小区与上次已接受的列表配置：NR PCI 677 @627264 在列表中'));
snapshot = { ok: true,
	cells: [{ rat: 'NR', pci: 677, arfcn: 620640, role: 'serving', rsrp: -90 }], carriers: [] };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('当前服务小区与上次已接受的列表配置：NR PCI 677 @620640 不在列表中'));
sequence = []; inFlight = 0; peak = 0;
controlsResponse = controlsState;
snapshot = { ok: true, cells: [], carriers: [] };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert.deepEqual(sequence, ['controls', 'detail']);
assert.equal(peak, 1);

controlsResponse = { ...controlsState, list: { source: 'accepted', enabled: false, cells: [] } };
snapshot = { ok: true,
	cells: [{ rat: 'NR', pci: 677, arfcn: 620640, role: 'serving', rsrp: -90 }], carriers: [] };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('列表配置为空，不比较当前服务小区。'));
assert(!textValues(live).some(value => value.includes('不在列表中')));
assert.deepEqual(stateRows(live).find(row => row[0] === '列表锁'),
	['列表锁', '上次已接受的列表配置 · 空（解除请求已接受）']);
controlsResponse = { ...controlsState, list: { source: 'modem', enabled: false, cells: [] } };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('列表配置为空，不比较当前服务小区。'));
assert(!textValues(live).some(value => value.includes('不在列表中')));
controlsResponse = { ...controlsState, list: null };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('当前服务小区与列表配置：信息不足。'));
assert(!textValues(live).some(value => value.includes('不在列表中')));
controlsResponse = controlsState;
snapshot = { ok: true, cells: [{ rat: 'NR', role: 'serving', pci: 677 }], carriers: [] };
buttonNamed(live, '刷新读回').attrs.click();
await settle();
assert(textValues(live).includes('当前服务小区与上次已接受的列表配置：服务小区身份信息不足，无法比对'));
assert(!textValues(live).some(value => value.includes('不在列表中')));

const stale = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const staleStatus = descendants(stale).find(n => n.attrs?.role === 'status');
controlsResponse = null;
snapshot = { ok: true, cells: [], carriers: [] };
buttonNamed(stale, '刷新读回').attrs.click();
assert.equal(staleStatus.textContent, '正在读取配置…');
await settle();
assert.equal(staleStatus.textContent, '配置读取失败，保留上次读回（尚未刷新）。当前接入已重新读取。');
assert(textValues(stale).includes('本次刷新未取得配置读回；以下为上次成功读取的内容，尚未刷新。'));
assert(textValues(stale).includes('仅 5G NR（原始值 2）'));
assert.deepEqual(stateRows(stale).find(row => row[0] === '列表锁'),
	['列表锁', '上次已接受的列表配置 · 1 个小区']);
controlsResponse = controlsState;
snapshot = { ok: true, cells: [{ rat: 'NR', pci: 677, arfcn: 627264, role: 'serving' }], carriers: [] };
buttonNamed(stale, '刷新读回').attrs.click();
await settle();
assert.equal(staleStatus.textContent, '配置已重新读取。当前接入已重新读取。');
assert(!textValues(stale).some(value => value.includes('尚未刷新')));
snapshot = null;
buttonNamed(stale, '刷新读回').attrs.click();
await settle();
assert.equal(staleStatus.textContent, '配置已重新读取。当前接入读取失败，保留上次结果（尚未刷新）。');
assert(textValues(stale).includes(
	'当前服务小区与上次已接受的列表配置：NR PCI 677 @627264 在列表中（本次读取失败，以上为上次读取，尚未刷新。）'));

let releaseDetail;
detailGate = new Promise(resolve => { releaseDetail = resolve; });
controlsResponse = { ...controlsState,
	list: { source: 'accepted', enabled: true, cells: [{ rat: 'NR', arfcn: 627264, pci: 677 }] } };
snapshot = { ok: true, cells: [{ rat: 'NR', pci: 677, arfcn: 627264, role: 'serving' }], carriers: [] };
buttonNamed(stale, '刷新读回').attrs.click();
await settle();
assert.equal(staleStatus.textContent, '配置已重新读取。正在读取当前接入…');
assert.deepEqual(stateRows(stale).find(row => row[0] === '列表锁'),
	['列表锁', '上次已接受的列表配置 · 1 个小区']);
releaseDetail();
await settle();
detailGate = null;
assert.equal(staleStatus.textContent, '配置已重新读取。当前接入已重新读取。');

const unknownState = load('view/rg500l/mobile.js').render([{}, null]);
assert(textValues(unknownState).includes('未读取到基带控制状态；不据此判断任何锁开关。'));
assert(textValues(unknownState).includes('未读取到原频段配置状态。'));
assert.deepEqual(optionValues(selectByName(unknownState, '当前频段配置')), ['未读取到支持频段']);
assert.deepEqual(optionValues(selectByName(unknownState, '网络模式')), ['未读取到支持的模式']);
assert.equal(selectByName(unknownState, '网络模式').value, '');
const unread = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, null]);
assert.equal(selectByName(unread, '网络模式').disabled, true);
assert.equal(selectByName(unread, '当前频段配置').disabled, true);
assert.equal(buttonNamed(unread, '应用模式').disabled, true);
assert.equal(buttonNamed(unread, '应用频段').disabled, true);
assert.equal(bandBoxes(unread).length, 0);
assert.deepEqual(optionValues(selectByName(unread, '网络模式')), ['未读取到支持的模式']);
const readonly = load('view/rg500l/mobile.js').render([{ ril: true, rf: false }, controlsState]);
assert.equal(buttonNamed(readonly, '应用频段').disabled, true);
assert(bandBoxes(readonly).every(box => box.disabled));
assert.equal(buttonNamed(readonly, '恢复原频段配置').disabled, true);

const seededBody = descendants(configured).find(n => n.tag === 'tbody');
assert.equal(seededBody.children.length, 1);
const seededInputs = descendants(seededBody.children[0]).filter(n => n.tag === 'input');
assert.equal(seededInputs[0].value, '627264');
assert.equal(seededInputs[1].value, '677');

const draft = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const draftBody = descendants(draft).find(n => n.tag === 'tbody');
assert.equal(draftBody.children.length, 1);
buttonNamed(draft, '添加小区').attrs.click();
assert.equal(draftBody.children.length, 2);
const draftInputs = descendants(draftBody.children[1]).filter(n => n.tag === 'input');
draftInputs[0].value = '111';
draftInputs[1].value = '222';
controlsResponse = { ...controlsState,
	list: { source: 'accepted', enabled: true, cells: [{ rat: 'NR', arfcn: 620640, pci: 678 }] } };
snapshot = { ok: true, cells: [], carriers: [] };
buttonNamed(draft, '刷新读回').attrs.click();
await settle();
assert.equal(draftBody.children.length, 2);
assert.equal(descendants(draftBody.children[1]).filter(n => n.tag === 'input')[0].value, '111');
buttonNamed(draft, '载入当前列表').attrs.click();
assert.equal(draftBody.children.length, 1);
const loaded = descendants(draftBody.children[0]).filter(n => n.tag === 'input');
assert.equal(loaded[0].value, '620640');
assert.equal(loaded[1].value, '678');

controlsResponse = null;
const capacity = load('view/rg500l/mobile.js').render([{ ril: true, rf: true },
	{ ...controlsState, list: null }]);
const capacityBody = descendants(capacity).find(n => n.tag === 'tbody');
assert.equal(capacityBody.children.length, 0);
assert(textValues(capacity).some(value => value.includes('每个制式最多 2 个')));
const capacityAdd = buttonNamed(capacity, '添加小区');
for (let i = 0; i < 4; i++) capacityAdd.attrs.click();
for (const [index, row] of capacityBody.children.entries()) {
	const rat = index < 2 ? 'NR' : 'LTE';
	descendants(row).find(n => n.tag === 'select').value = rat;
	const inputs = descendants(row).filter(n => n.tag === 'input');
	inputs[0].value = rat === 'NR' ? String(627264 + index) : String(1000 + index);
	inputs[1].value = rat === 'NR' ? '677' : '100';
}
const capacityStatus = descendants(capacity).find(n => n.attrs?.role === 'status');
const capacitySubmit = buttonNamed(capacity, '提交列表');
writeResponse = { ok: true };
capacitySubmit.attrs.click();
await settle();
assert.equal(capacityStatus.textContent,
	'列表设置已提交（基带接受）。配置读取失败，保留上次读回（尚未刷新）。当前接入已重新读取。');
capacityAdd.attrs.click();
const extraInputs = descendants(capacityBody.children[4]).filter(n => n.tag === 'input');
extraInputs[0].value = '627999';
extraInputs[1].value = '677';
capacitySubmit.attrs.click();
assert.equal(capacityStatus.textContent, '每个制式最多 2 个小区。');
buttonNamed(capacityBody.children[0], '删除').attrs.click();
assert.equal(capacityBody.children.length, 4);
descendants(capacityBody.children[0]).find(n => n.tag === 'input').value = '';
capacitySubmit.attrs.click();
assert.equal(capacityStatus.textContent, '请检查每个小区的 ARFCN 和 PCI 范围。');

const errmap = load('view/rg500l/mobile.js').render([{ ril: true, rf: true }, controlsState]);
const errStatus = descendants(errmap).find(n => n.attrs?.role === 'status');
const applyMode = buttonNamed(errmap, '应用模式');
controlsResponse = controlsState;
snapshot = { ok: true, cells: [], carriers: [] };
writeResponse = { ok: false, error: 'modem_error' };
applyMode.attrs.click();
await settle();
assert.equal(errStatus.textContent, '基带拒绝了此设置。 配置已重新读取。当前接入已重新读取。');
writeResponse = { ok: false, error: 'config_pending' };
applyMode.attrs.click();
await settle();
assert.equal(errStatus.textContent, '请先应用或撤销蜂窝配置草稿。 配置已重新读取。当前接入已重新读取。');
writeResponse = { ok: false, error: 'save_failed', accepted: true };
applyMode.attrs.click();
await settle();
assert.equal(errStatus.textContent,
	'已提交，基带已接受；本地记录未保存，请手动刷新核对。 配置已重新读取。当前接入已重新读取。');
assert(!errStatus.textContent.includes('未提交'));
assert(!errStatus.textContent.includes('重试'));
writeResponse = { ok: false, error: 'save_failed' };
applyMode.attrs.click();
await settle();
assert.equal(errStatus.textContent,
	'本地记录未保存；基带是否接受未知，请手动刷新核对。 配置已重新读取。当前接入已重新读取。');
