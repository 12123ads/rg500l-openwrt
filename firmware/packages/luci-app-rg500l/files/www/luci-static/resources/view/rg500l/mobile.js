'use strict';
'require view';
'require rpc';
'require ui';
'require rg500l.link as link';
'require rg500l.metrics as metrics';
'require rg500l.radio as radioSettings';
'require rg500l.cell-schedule as cellSchedule';

const call = (method, params = []) => rpc.declare({ object:'rg500l.mobile', method, params, reject:true });
const capabilities = call('capabilities');
const detail = call('detail');
const query = call('query', ['name']);
const diagnostics = call('diagnostics');
const lock = call('lock', ['rat','band','arfcn','pci','confirm']);
const controls = call('controls');
const setMode = call('set_mode', ['mode','confirm']);
const setCells = call('set_cells', ['cells','confirm']);
const setBands = call('set_bands', ['rat','bands','confirm']);

const MODES = { auto:'自动', lte:'仅 4G LTE', nr:'仅 5G NR' };

function text(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function bandName(rat, band) {
	return (rat === 'NR' ? 'n' : 'B') + band;
}

function details(data) {
	const cells = Array.isArray(data.cells) ? data.cells : [];
	const nodes = [];
	if (cells.length) nodes.push(metrics.cellTable(cells, data.carriers));
	else nodes.push(text('p', '本次查询成功，但未返回小区记录。'));
	nodes.push(text('h4', '载波聚合'), metrics.carrierTable(data));
	return E('div', {}, nodes);
}

function choice(name, entries) {
	const select = E('select', { 'aria-label':name }, entries.map(([key, value]) => E('option', { value:key }, [value])));
	if (entries.length) select.value = entries[0][0];
	return select;
}

function integer(value, min, max) {
	return /^(0|[1-9][0-9]*)$/.test(String(value)) && +value >= min && +value <= max;
}

function frequency(rat, mode, band, arfcn, pci) {
	const nr = rat === 'NR';
	if (mode === 'clear') return [rat, 0, 0, 0];
	if (!integer(band, 1, nr ? 1024 : 256)) return null;
	if (!integer(arfcn, 1, nr ? 3279165 : 262143) || !integer(pci, 0, nr ? 1007 : 503)) return null;
	return [rat, +band, +arfcn, +pci];
}

function cellEntry(rat, arfcn, pci) {
	const nr = rat === 'NR';
	if (rat !== 'LTE' && rat !== 'NR') return null;
	if (!integer(arfcn, 1, nr ? 3279165 : 262143) || !integer(pci, 0, nr ? 1007 : 503)) return null;
	return { rat, arfcn: +arfcn, pci: +pci };
}

return view.extend({
	load() {
		return Promise.all([
			L.resolveDefault(capabilities(), {}),
			L.resolveDefault(controls(), null)
		]);
	},
	render(loaded) {
		const caps = loaded?.[0] || {};
		let state = loaded?.[1] || null;
		let stateStale = false, stateFailed = false;
		const available = caps.ril === true && caps.rf === true && !!L.hasViewPermission();
		const output = E('div', { role:'status' });
		const radio = E('div', { 'class':'rg-cells' }, ['点击查询当前小区和信号。']);
		const commands = choice('查询项', [['csq','AT+CSQ · 信号'], ['rat','AT+COPS? · 制式'], ['sim','AT+CPIN? · SIM 状态'],
			['5qi','5QI · 5G QoS'], ['qci','QCI · 4G EPS']]);
		const root = E('div', { 'class':'rg-mobile' });
		let busy = false, expired = false;
		document.addEventListener('poll-stop', () => {
			expired = true;
			root.replaceChildren(text('p','会话已暂停，请重新登录。'));
		}, { once:true });
		async function run(request, display, write, after, onFailure) {
			if (expired || busy || (write && !L.hasViewPermission())) return;
			busy = true;
			const buttons = root.querySelectorAll('button:enabled');
			buttons.forEach(b => b.disabled = true);
			output.textContent = write ? '正在提交…' : '正在查询基带…';
			try {
				const data = await request();
				if (expired) return;
				if (!data?.ok) {
					const message = data?.error === 'save_failed' ?
						data?.accepted === true ?
							'已提交，基带已接受；本地记录未保存，请手动刷新核对。' :
							'本地记录未保存；基带是否接受未知，请手动刷新核对。' :
						({
							busy:'通道忙，请稍后再试。', unavailable:'基带或数据暂不可用。',
							invalid:'参数无效，请核对输入。', disabled:'该功能已关闭。',
							unconfirmed:'基带未确认，请先核对现有状态。', unsupported:'当前运行集不支持此操作。',
							modem_error:'基带拒绝了此设置。', no_saved_bands:'没有可恢复的原频段配置。',
							config_pending:'请先应用或撤销蜂窝配置草稿。',
							not_reported:'当前未上报该记录。'
						})[data?.error] || '未取得有效结果。';
					// A failed write may still have changed the modem. Re-read
					// once, but keep the uncertain result in front of that readback.
					if (onFailure) output.textContent = onFailure(data, message);
					else if (write && !['invalid','disabled','busy','unsupported','no_saved_bands'].includes(data?.error))
						await refresh(message + ' ');
					else
						output.textContent = message;
					return;
				}
				output.textContent = display(data);
				if (after) await after(data);
			} catch {
				if (!expired) {
					const message = write ? '操作结果未知，请先核对，勿重复提交。' : '请求失败，请检查基带和访问权限。';
					output.textContent = onFailure ? onFailure(null, message) : message;
				}
			} finally {
				busy = false;
				if (!expired) {
					buttons.forEach(b => b.disabled = false);
					syncControls();
				}
			}
		}
		function button(title, click, enabled = true) {
			const b = E('button', { type:'button', 'class':'cbi-button cbi-button-action', click }, [title]);
			b.disabled = !enabled;
			return b;
		}

		function enabledText(enabled) {
			return enabled === true ? '已启用' : enabled === false ? '未启用' : '未读取到';
		}
		function modeText(mode) {
			const name = MODES[mode?.current];
			const raw = mode?.raw == null ? '' : '（原始值 ' + mode.raw + '）';
			return (name || '未读取到') + raw;
		}
		function singleText(single) {
			if (single?.enabled !== true) return enabledText(single?.enabled);
			const parts = [single.rat ?? '制式未上报'];
			if (single.arfcn != null) parts.push('ARFCN ' + single.arfcn);
			if (single.pci != null) parts.push('PCI ' + single.pci);
			if (single.mode != null) parts.push('模式码 ' + single.mode);
			return '已启用 · ' + parts.join(' · ');
		}
		function listText(list) {
			if (!list) return '未读取到（不据此判断锁状态）';
			const cells = Array.isArray(list.cells) ? list.cells : null;
			if (list.source === 'modem')
				return '设备读回 · ' + enabledText(list.enabled) +
					(cells ? ' · ' + cells.length + ' 个小区' : '');
			const source = list.source === 'accepted' ? '上次已接受的列表配置' : '来源未知';
			const detail = cells ? (cells.length ? cells.length + ' 个小区' : '空（解除请求已接受）') : '小区数未上报';
			return source + ' · ' + detail;
		}
		function accessText(found) {
			const list = state?.list;
			if (!list || !Array.isArray(list.cells) || (list.source !== 'accepted' && list.source !== 'modem'))
				return '当前服务小区与列表配置：信息不足。';
			const label = list.source === 'accepted' ? '上次已接受的列表配置' : '设备读回列表';
			if (!list.cells.length) return '列表配置为空，不比较当前服务小区。';
			const ids = new Set(list.cells.map(cell => metrics.cellKey(cell)).filter(Boolean));
			const serving = (Array.isArray(found?.cells) ? found.cells : [])
				.filter(cell => metrics.cellRole(cell, found?.carriers) === 'serving');
			if (!serving.length) return '当前服务小区与' + label + '：未取得服务小区。';
			return '当前服务小区与' + label + '：' + serving.map(cell => {
				const key = metrics.cellKey(cell);
				if (!key) return '服务小区身份信息不足，无法比对';
				return cell.rat + ' PCI ' + cell.pci + ' @' + cell.arfcn +
					(ids.has(key) ? ' 在列表中' : ' 不在列表中');
			}).join('；');
		}
		function bandsText(bands) {
			const parts = [];
			for (const rat of ['LTE', 'NR']) {
				const list = Array.isArray(bands?.[rat]) ? bands[rat] : null;
				if (list) parts.push(rat + ' ' + (list.length ? list.map(value => bandName(rat, value)).join('/') : '无'));
			}
			return parts.length ? parts.join('，') : '未读取到';
		}
		function cellRows(cells) {
			const table = E('table', { 'class':'table' }, [
				E('tr', { 'class':'tr table-titles' }, ['制式','ARFCN','PCI'].map(label => text('th', label)))
			]);
			for (const cell of cells) {
				table.appendChild(E('tr', { 'class':'tr' }, [
					text('td', cell?.rat ?? '—'),
					text('td', cell?.arfcn ?? '—'),
					text('td', cell?.pci ?? '—')
				]));
			}
			return E('div', { style:'overflow-x:auto' }, [table]);
		}
		const stateBox = E('div');
		const accessBox = text('p', '当前服务小区与列表配置：尚未查询。');
		let accessRead = null, accessFailed = false;
		function renderAccess() {
			if (!accessRead)
				accessBox.textContent = accessFailed ?
					'当前服务小区与列表配置：读取失败，尚未取得结果。' :
					'当前服务小区与列表配置：尚未查询。';
			else
				accessBox.textContent = accessRead.text +
					(accessRead.stale ? '（本次读取失败，以上为上次读取，尚未刷新。）' : '');
		}
		function renderState() {
			if (!state || state.ok !== true) {
				stateBox.replaceChildren(text('p', stateFailed ?
					'配置读取失败，未取得基带控制状态；不据此判断任何锁开关。' :
					'未读取到基带控制状态；不据此判断任何锁开关。'));
				return;
			}
			const nodes = [];
			if (stateStale)
				nodes.push(text('p', '本次刷新未取得配置读回；以下为上次成功读取的内容，尚未刷新。'));
			nodes.push(metrics.rows([
				['网络模式', modeText(state.mode)],
				['当前频段配置', bandsText(state.bands)],
				['单小区锁', singleText(state.single)],
				['列表锁', listText(state.list)]
			]));
			if (Array.isArray(state.list?.cells) && state.list.cells.length)
				nodes.push(cellRows(state.list.cells));
			stateBox.replaceChildren(...nodes);
		}

		const modeSelect = choice('网络模式', []);
		const applyMode = button('应用模式', () => {
			const mode = modeSelect.value;
			if (!mode) { output.textContent = '未读取到支持的网络模式。'; return; }
			ui.showModal('确认网络模式', [
				text('p', '将网络模式设为 ' + (MODES[mode] || mode) + '。'),
				text('p', '基带可能重新注册网络，请保留 USB 管理连接。'),
				button('取消', () => ui.hideModal()),
				button('应用一次', () => {
					ui.hideModal();
					run(() => setMode(mode, true),
						() => '模式设置已提交，正在刷新配置读回。', true,
						() => refresh('模式设置已提交。'));
				})
			]);
		}, available);

		const rat = choice('制式', [['NR','5G NR'],['LTE','4G LTE']]);
		const mode = choice('操作', [['cell','锁定小区'],['clear','解除单小区锁']]);
		const band = E('select', { 'aria-label':'当前频段配置' });
		const arfcn = E('input', { type:'number', 'aria-label':'ARFCN', placeholder:'ARFCN', style:'width:9em' });
		const pci = E('input', { type:'number', 'aria-label':'PCI', placeholder:'PCI', style:'width:8em' });
		const restore = button('恢复原频段配置', () => {
			ui.showModal('确认恢复原频段配置', [
				text('p', '将 ' + rat.value + ' 的频段配置恢复到保存的原值。'),
				text('p','此操作可能导致掉线。请保留 USB 管理连接。'),
				button('取消', () => ui.hideModal()),
				button('恢复一次', () => {
					ui.hideModal();
					run(() => lock(rat.value, 0, -1, -1, true),
						() => '恢复原频段配置已提交，正在刷新配置读回。', true,
						() => refresh('恢复原频段配置已提交。'));
				})
			]);
		}, false);
		const restoreHint = text('p', '');
		function syncRestore() {
			const can = state?.can_restore_bands?.[rat.value];
			restore.disabled = !available || can !== true;
			restoreHint.textContent = can === true ? '' :
				can === false ? '当前制式没有可恢复的原频段配置。' : '未读取到原频段配置状态。';
		}
		const whitelist = E('div', { style:'display:flex;flex-wrap:wrap;gap:.4rem .9rem' });
		const bandDraft = { LTE: null, NR: null };
		let bandInputs = [];
		function selectedBands() {
			return bandInputs.filter(box => box.checked).map(box => +box.value).sort((a, b) => a - b);
		}
		function fillBandChoices() {
			const list = Array.isArray(state?.supported_bands?.[rat.value]) ? state.supported_bands[rat.value] : null;
			const active = new Set(bandDraft[rat.value] ??
				(Array.isArray(state?.bands?.[rat.value]) ? state.bands[rat.value] : []));
			bandInputs = [];
			whitelist.replaceChildren();
			if (!list?.length) {
				whitelist.appendChild(text('span', '未读取到支持频段。'));
				applyBands.disabled = true;
				return;
			}
			for (const value of list) {
				const box = E('input', { type:'checkbox', value:String(value), 'aria-label':'频段 ' + value });
				box.checked = active.has(value);
				box.disabled = !available;
				box.onchange = () => { bandDraft[rat.value] = selectedBands(); };
				bandInputs.push(box);
				whitelist.appendChild(E('label', { style:'display:inline-flex;gap:.3rem;align-items:center' },
					[box, text('span', bandName(rat.value, value))]));
			}
			applyBands.disabled = !available;
		}
		const loadBands = button('载入当前配置', () => {
			bandDraft[rat.value] = null;
			fillBandChoices();
			output.textContent = state?.ok === true ? '已载入当前读回的频段配置。' : '未读取到当前频段配置，未改动任何记录。';
		});
		const applyBands = button('应用频段', () => {
			const target = rat.value, bands = selectedBands();
			if (!bands.length) {
				output.textContent = '请至少选择一个频段；禁用整个制式请使用“网络模式”。';
				return;
			}
			ui.showModal('确认频段白名单', [
				text('p', '将 ' + target + ' 限定为频段 ' + bands.map(value => bandName(target, value)).join('、') + '。'),
				text('p', '可能暂时断网并重新注册；首次提交会先保存当前频段配置，可用“恢复原频段配置”恢复一次。'),
				button('取消', () => ui.hideModal()),
				button('应用一次', () => {
					ui.hideModal();
					bandDraft[target] = null;
					run(() => setBands(target, bands, true),
						() => '频段白名单已提交（基带接受），正在刷新配置读回。', true,
						() => refresh('频段白名单已提交（基带接受）。'));
				})
			]);
		}, available);
		const apply = button('检查设置…', () => {
			const params = frequency(rat.value, mode.value, band.value, arfcn.value, pci.value);
			if (!params) { output.textContent = '请检查频段、ARFCN 和 PCI 范围。'; return; }
			const description = [rat.value, mode.selectedOptions[0]?.textContent];
			if (params[1]) description.push('频段 ' + bandName(rat.value, params[1]));
			if (mode.value === 'cell') description.push('ARFCN ' + params[2], 'PCI ' + params[3]);
			const action = mode.value;
			ui.showModal('确认更改蜂窝接入', [
				text('p', description.join(' · ')), text('p','此操作可能导致掉线。请保留 USB 管理连接。'),
				button('取消', () => ui.hideModal()),
				button('应用一次', () => {
					ui.hideModal();
					run(() => lock(...params, true),
						() => action === 'clear' ? '解除单小区锁请求已提交，正在刷新配置读回。' :
							'单小区锁设置已提交，正在刷新配置读回。', true,
						() => refresh(action === 'clear' ? '解除单小区锁请求已提交。' : '单小区锁设置已提交。'));
				})
			]);
		}, available);

		const listBody = E('tbody');
		const listRows = [];
		let listSeeded = false, listDirty = false;
		const listTable = E('table', { 'class':'table' }, [
			E('thead', {}, [E('tr', { 'class':'tr table-titles' },
				['制式','ARFCN','PCI',''].map(label => text('th', label)))]),
			listBody
		]);
		function addCellRow(cell = {}) {
			const rat = choice('列表制式', [['NR','5G NR'],['LTE','4G LTE']]);
			rat.value = cell.rat === 'LTE' ? 'LTE' : 'NR';
			const arfcn = E('input', { type:'number', 'aria-label':'列表 ARFCN', placeholder:'ARFCN', style:'width:9em' });
			const pci = E('input', { type:'number', 'aria-label':'列表 PCI', placeholder:'PCI', style:'width:8em' });
			if (cell.arfcn != null) arfcn.value = String(cell.arfcn);
			if (cell.pci != null) pci.value = String(cell.pci);
			rat.onchange = () => { listDirty = true; };
			arfcn.oninput = () => { listDirty = true; };
			pci.oninput = () => { listDirty = true; };
			const row = E('tr', { 'class':'tr' });
			const remove = button('删除', () => {
				listDirty = true;
				const index = listRows.findIndex(item => item.row === row);
				if (index >= 0) listRows.splice(index, 1);
				row.remove();
			});
			row.appendChild(E('td', { 'class':'td' }, [rat]));
			row.appendChild(E('td', { 'class':'td' }, [arfcn]));
			row.appendChild(E('td', { 'class':'td' }, [pci]));
			row.appendChild(E('td', { 'class':'td' }, [remove]));
			listRows.push({ row, rat, arfcn, pci });
			listBody.appendChild(row);
		}
		function loadList(cells) {
			listRows.length = 0;
			listBody.replaceChildren();
			for (const cell of cells) addCellRow(cell);
			listDirty = false;
			listSeeded = true;
		}
		function seedList() {
			if (listSeeded || listDirty) return;
			const cells = state?.list?.cells;
			if (Array.isArray(cells)) loadList(cells);
		}
		function editedCells() {
			const cells = [];
			for (const item of listRows) {
				const cell = cellEntry(item.rat.value, item.arfcn.value, item.pci.value);
				if (!cell) return { error: '请检查每个小区的 ARFCN 和 PCI 范围。' };
				cells.push(cell);
			}
			const max = state?.max_cells_per_rat;
			if (Number.isInteger(max) && max > 0) {
				for (const rat of ['LTE', 'NR']) {
					if (cells.filter(cell => cell.rat === rat).length > max)
						return { error: '每个制式最多 ' + max + ' 个小区。' };
				}
			}
			return { cells };
		}
		const addCell = button('添加小区', () => { listDirty = true; addCellRow(); }, available);
		const loadCurrent = button('载入当前列表', () => {
			const cells = state?.list?.cells;
			if (!Array.isArray(cells)) { output.textContent = '未读取到当前列表配置。'; return; }
			loadList(cells);
			output.textContent = cells.length ? '已载入当前列表配置。' : '当前列表配置为空。';
		});
		const submitCells = button('提交列表', () => {
			const result = editedCells();
			if (result.error) { output.textContent = result.error; return; }
			const cells = result.cells;
			ui.showModal(cells.length ? '确认多小区列表' : '确认解除列表锁', [
				text('p', cells.length ? '将提交 ' + cells.length + ' 个小区。' : '列表为空，将解除列表锁。'),
				text('p', '可能暂时断网并重新注册；提交只代表基带接受请求，是否生效以配置读回和当前接入为准。'),
				button('取消', () => ui.hideModal()),
				button('提交', () => {
					ui.hideModal();
					run(() => setCells(cells, true),
						() => cells.length ? '列表设置已提交（基带接受），正在刷新配置读回。' :
							'解除列表锁请求已提交（基带接受），正在刷新配置读回。', true,
						() => refresh(cells.length ? '列表设置已提交（基带接受）。' :
							'解除列表锁请求已提交（基带接受）。'));
				})
			]);
		}, available);

		let modePicked = false;
		function syncModes() {
			const previous = modeSelect.value;
			const supported = Array.isArray(state?.mode?.supported) ? state.mode.supported : null;
			const entries = supported ? supported.map(item => [item, MODES[item] || item]) : [];
			if (entries.length) {
				modeSelect.replaceChildren(...entries.map(([key, label]) => E('option', { value:key }, [label])));
				if (!modePicked)
					modeSelect.value = supported.includes(state?.mode?.current) ? state.mode.current : supported[0];
				else
					modeSelect.value = entries.some(([key]) => key === previous) ? previous :
						supported.includes(state?.mode?.current) ? state.mode.current : supported[0];
				modePicked = true;
			} else {
				modeSelect.replaceChildren(E('option', { value:'' }, ['未读取到支持的模式']));
				modeSelect.value = '';
			}
			modeSelect.disabled = !available || !entries.length;
			applyMode.disabled = !available || !entries.length;
		}
		function fillBands() {
			const previous = band.value;
			const list = Array.isArray(state?.supported_bands?.[rat.value]) ? state.supported_bands[rat.value] : null;
			band.replaceChildren();
			if (!list || !list.length) {
				band.appendChild(E('option', { value:'' }, ['未读取到支持频段']));
				band.value = '';
			} else {
				for (const value of list) 				band.appendChild(E('option', { value:String(value) }, [bandName(rat.value, value)]));
				band.value = list.some(value => String(value) === String(previous)) ? String(previous) : String(list[0]);
			}
			syncLock();
			syncRestore();
			fillBandChoices();
		}
		function syncLock() {
			const list = Array.isArray(state?.supported_bands?.[rat.value]) ? state.supported_bands[rat.value] : null;
			band.disabled = !available || !list?.length || mode.value !== 'cell';
			arfcn.disabled = pci.disabled = !available || mode.value !== 'cell';
		}
		function syncControls() {
			syncModes();
			fillBands();
		}
		rat.onchange = fillBands;
		mode.onchange = syncLock;

		async function refresh(prefix = '') {
			output.textContent = prefix + '正在读取配置…';
			const next = await L.resolveDefault(controls(), null);
			if (expired) return null;
			const config = next?.ok === true;
			if (config) {
				state = next;
				stateStale = stateFailed = false;
				renderState();
				syncControls();
				seedList();
			} else if (state?.ok === true) {
				stateStale = true;
				renderState();
			} else {
				stateFailed = true;
				renderState();
			}
			const configNote = config ? '配置已重新读取。' : stateStale ?
				'配置读取失败，保留上次读回（尚未刷新）。' : '配置读取失败，未取得控制状态。';
			output.textContent = prefix + configNote + '正在读取当前接入…';
			const found = await L.resolveDefault(detail(), null);
			if (expired) return null;
			const access = found?.ok === true;
			if (access) {
				radio.replaceChildren(details(found));
				accessRead = { text: accessText(found), stale: false };
				accessFailed = false;
			} else if (accessRead) {
				accessRead.stale = true;
			} else {
				accessFailed = true;
			}
			renderAccess();
			const accessNote = access ? '当前接入已重新读取。' : accessRead ?
				'当前接入读取失败，保留上次结果（尚未刷新）。' : '当前接入读取失败。';
			const message = prefix + configNote + accessNote;
			output.textContent = message;
			return { config, access, message };
		}

		root.appendChild(text('h2', '蜂窝诊断'));
		root.appendChild(output);
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','配置读回'),
			text('p','配置读回与实际驻留分别显示；实际接入以下方“小区与信号”的服务小区和 PCC/SCC 为准。'),
			stateBox,
			accessBox,
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [
				button('刷新读回', () => run(async () => {
					const result = await refresh();
					return result ? { ok:true, ...result } : { ok:false, error:'unavailable' };
				}, data => data.message || '未取得有效结果。', false), true),
				button('重新拨号', () => {
					ui.showModal('确认重新拨号', [
						text('p','将请求 WAN 重新拨号，期间可能短暂断网。'),
						button('取消', () => ui.hideModal()),
						button('重拨一次', () => {
							ui.hideModal();
							run(async () => {
								const [m, w] = await link.read();
								if (link.disabled('redial', m, w, false)) return { ok:false, error:'unavailable' };
								if (await link.command('redial') !== true) return { ok:false, error:'unavailable' };
								return { ok:true };
							}, () => '重拨已提交；WAN 重新上线后请刷新配置读回。', true,
								() => refresh('重拨已提交。'));
						})
					]);
				}, caps.ril === true && !!L.hasViewPermission())
			])
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','小区与信号'), radio,
			button('查询小区', () => {
				radio.replaceChildren();
				run(detail, data => {
					radio.replaceChildren(details(data));
					accessRead = { text: accessText(data), stale: false };
					accessFailed = false;
					renderAccess();
					return '小区信息已刷新。';
				});
			})
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','只读 AT 查询'), commands,
			button('查询', () => {
				const item = commands.value;
				run(() => query(item), data => {
					if (item === 'rat')
						return ({'7':'4G LTE','11':'5G NR','13':'5G NSA'})[data.value] || '未知制式';
					if (item === 'csq') return 'CSQ ' + data.value + ' / 31';
					if (item === '5qi' || item === 'qci')
						return data.value
							.map(row => 'CID ' + row.cid + '：' + (item === '5qi' ? '5QI ' : 'QCI ') + row.value)
							.join('；');
					return 'SIM ' + data.value;
				});
			}),
			button('读取基带日志摘要', () => run(diagnostics,
				d => '记录 ' + d.records + '，错误 ' + d.errors + '，超时 ' + d.timeouts, true),
				caps.log === true && !!L.hasViewPermission())
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','网络模式'),
			text('p','仅列出基带读回支持的模式；提交后以“配置读回”为准。'),
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [modeSelect, applyMode])
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','频段白名单'),
			text('p', available ? '只允许所选频段；选项来自基带上报的支持范围，勾选会保留到你提交或点“载入当前配置”。' : '射频写入未启用、运行集不匹配或当前账号只读。'),
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap;align-items:center' }, [rat, applyBands, loadBands, restore]),
			whitelist, restoreHint
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','单小区锁'), text('p', available ? '制式沿用上方选择；按频段、ARFCN 和 PCI 锁定一个小区，与频段白名单、列表锁是独立配置。' : '射频写入未启用、运行集不匹配或当前账号只读。'),
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [mode, band, arfcn, pci, apply])
		]));
		root.appendChild(radioSettings.section(button, run, caps.ril === true, available));
		const limit = state?.max_cells_per_rat;
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','多小区列表锁'),
			text('p', '按 ARFCN 和 PCI 添加小区' +
				(Number.isInteger(limit) && limit > 0 ? '，每个制式最多 ' + limit + ' 个' : '') +
				'；列表为空时提交解除请求，且不会改动单小区锁。列表只表示上次基带接受的配置，不等同于实时锁状态。'),
			E('div', { style:'overflow-x:auto' }, [listTable]),
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [addCell, loadCurrent, submitCells])
		]));
		root.appendChild(cellSchedule.section(button, run, true, available));
		renderState();
		syncControls();
		seedList();
		return root;
	},
	handleSave:null, handleSaveApply:null, handleReset:null
});
