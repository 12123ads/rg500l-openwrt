'use strict';
'require baseclass';
'require rpc';
'require ui';

const readSchedule = rpc.declare({ object: 'rg500l.mobile', method: 'cell_schedule', reject: true });
const setSchedule = rpc.declare({
	object: 'rg500l.mobile',
	method: 'cell_schedule_set',
	params: [ 'revision', 'enabled', 'rules', 'confirm' ],
	reject: true
});

const DAYS = [ 1, 2, 3, 4, 5, 6, 7 ];
const DAY_LABELS = { 1: '一', 2: '二', 3: '三', 4: '四', 5: '五', 6: '六', 7: '日' };
const LIMITS = {
	LTE: { arfcn: [ 1, 262143 ], pci: [ 0, 503 ] },
	NR: { arfcn: [ 1, 3279165 ], pci: [ 0, 1007 ] }
};
const MAX_RULES = 64;
const PHASES = {
	disabled: '排程已禁用',
	idle: '空闲（当前无生效时段）',
	waiting_time: '等待校时（设备时间未受信）',
	waiting_modem: '等待基带就绪',
	waiting_rf: '等待射频就绪',
	waiting_flight: '等待飞行模式状态',
	waiting_baseline: '等待建立原配置基线',
	single_lock: '单小区锁生效，排程等待',
	active: '排程规则已应用（不代表当前服务小区已匹配）',
	restore_pending: '等待恢复原配置',
	manual: '手工接管，排程暂停',
	needs_review: '需人工核对（未自动重试）'
};
const ERRORS = {
	invalid: '规则无效，请核对制式、ARFCN、PCI、星期与时段。',
	overlap: '规则与现有规则在相同星期的时段重叠。',
	stale: '配置已被修改；草稿与规则 ID 保留，请核对后重新提交。',
	busy: '通道忙，请稍后再试。',
	config_pending: '请先应用或撤销蜂窝配置草稿。',
	save_failed: '本地记录未保存；排程是否生效未知，请手动刷新核对。',
	needs_review: '需人工核对当前基带与锁状态；未自动重试。'
};

function text(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function integer(value, min, max) {
	const raw = String(value == null ? '' : value).trim();
	if (!/^(0|[1-9][0-9]*)$/.test(raw))
		return null;
	const number = Number(raw);
	return number >= min && number <= max ? number : null;
}

function validTime(value) {
	return /^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(value);
}

function validId(value) {
	return typeof value == 'string' && value != 'main' && /^[A-Za-z][A-Za-z0-9_]{0,31}$/.test(value);
}

function normalize(rule) {
	const days = Array.isArray(rule.days) ? rule.days.filter(day => Number.isInteger(day) && day >= 1 && day <= 7) : [];
	days.sort((a, b) => a - b);
	return {
		id: typeof rule.id == 'string' ? rule.id : '',
		rat: rule.rat === 'LTE' ? 'LTE' : 'NR',
		arfcn: rule.arfcn == null ? '' : String(rule.arfcn),
		pci: rule.pci == null ? '' : String(rule.pci),
		days: Array.from(new Set(days)),
		all_day: rule.all_day === true,
		start: typeof rule.start == 'string' ? rule.start : '',
		end: typeof rule.end == 'string' ? rule.end : ''
	};
}

function nextId(rules) {
	const used = new Set(rules.map(rule => rule.id));
	for (let number = 1; number <= MAX_RULES; number++)
		if (!used.has('r' + number))
			return 'r' + number;
	return null;
}

function phaseText(data) {
	const phase = PHASES[data.phase];
	return phase || (data.phase ? String(data.phase) : '未读取');
}

function windowText(win) {
	if (!win)
		return '无';
	const rule = win.rule_id ? String(win.rule_id) : '未上报';
	const start = win.start_day ? '起始日 ' + win.start_day + '（设备本地）' : '起始日未上报';
	let end = '结束未上报';
	const epoch = Number(win.end_epoch);
	if (Number.isFinite(epoch)) {
		const date = new Date(epoch * 1000);
		if (!isNaN(date.getTime()))
			end = '结束 ' + date.toISOString() + '（UTC）';
		else
			end = '结束 ' + win.end_epoch;
	} else if (win.end_epoch != null) {
		end = '结束 ' + String(win.end_epoch);
	}
	return '规则 ' + rule + '；' + start + '；' + end;
}

function baselineText(data) {
	if (data.baseline_known !== true)
		return data.baseline_known === false ? '未知（需在多小区列表锁区明确提交或清空）' : '未读取';
	const cells = Array.isArray(data.baseline) ? data.baseline : null;
	if (!cells)
		return '已确认';
	return cells.length ? '已确认（' + cells.length + ' 个小区）' : '已确认（空列表）';
}

return baseclass.extend({
	section(button, run, readable, writable) {
		let status = null;
		let revision = 0;
		let rules = [];
		let rows = [];
		let limit = MAX_RULES;
		let dirty = false;
		let reading = false;
		let readNote = '尚未读取排程状态。';

		const message = E('p', { 'role': 'status' });
		const statusBox = E('div');
		const count = text('span', '');
		const tbody = E('tbody');

		const enabledBox = E('input', { 'id': 'cell-schedule-enabled', 'type': 'checkbox' });
		enabledBox.disabled = !writable;
		enabledBox.onchange = () => { dirty = true; };

		const readButton = button('读取排程状态', () => { refreshStatus(false); }, readable);
		const addButton = button('添加规则', () => {
			if (!writable)
				return;
			collect();
			if (rules.length >= limit) {
				message.textContent = '最多 ' + limit + ' 条规则。';
				return;
			}
			const id = nextId(rules);
			if (!id) {
				message.textContent = '无法分配规则 ID。';
				return;
			}
			rules.push({ id, rat: 'NR', arfcn: '', pci: '', days: DAYS.slice(), all_day: true, start: '', end: '' });
			dirty = true;
			renderRows();
		}, writable);
		const saveButton = button('保存排程…', () => { save(); }, writable);
		saveButton.disabled = true;

		function collect() {
			const next = [];
			for (const item of rows) {
				next.push({
					id: item.id,
					rat: item.rat.value === 'LTE' ? 'LTE' : 'NR',
					arfcn: item.arfcn.value,
					pci: item.pci.value,
					days: DAYS.filter((day, position) => item.days[position].checked),
					all_day: item.allDay.checked === true,
					start: item.start.value,
					end: item.end.value
				});
			}
			rules = next;
			return next;
		}

		function rowFor(rule, index) {
			const id = rule.id;
			const rat = E('select', { 'aria-label': id + ' 制式' }, [
				E('option', { 'value': 'NR' }, [ '5G NR' ]),
				E('option', { 'value': 'LTE' }, [ '4G LTE' ])
			]);
			rat.value = rule.rat;
			rat.disabled = !writable;
			rat.onchange = () => { dirty = true; };
			const arfcn = E('input', { 'type': 'number', 'min': 1, 'aria-label': id + ' ARFCN' });
			arfcn.value = rule.arfcn;
			arfcn.disabled = !writable;
			arfcn.oninput = () => { dirty = true; };
			const pci = E('input', { 'type': 'number', 'min': 0, 'aria-label': id + ' PCI' });
			pci.value = rule.pci;
			pci.disabled = !writable;
			pci.oninput = () => { dirty = true; };
			const dayBoxes = DAYS.map(day => {
				const box = E('input', { 'type': 'checkbox', 'value': String(day), 'aria-label': id + ' 星期 ' + day });
				box.checked = rule.days.indexOf(day) >= 0;
				box.disabled = !writable;
				box.onchange = () => { dirty = true; };
				return box;
			});
			const allDay = E('input', { 'type': 'checkbox', 'aria-label': id + ' 全天' });
			allDay.checked = rule.all_day;
			allDay.disabled = !writable;
			const start = E('input', { 'type': 'time', 'aria-label': id + ' 开始' });
			const end = E('input', { 'type': 'time', 'aria-label': id + ' 结束' });
			start.value = rule.start;
			end.value = rule.end;
			start.disabled = end.disabled = !writable || allDay.checked;
			start.oninput = end.oninput = () => { dirty = true; };
			allDay.onchange = () => {
				dirty = true;
				start.disabled = end.disabled = !writable || allDay.checked;
			};
			const up = button('上移', () => {
				if (!writable)
					return;
				collect();
				if (index > 0) {
					const moved = rules.splice(index, 1)[0];
					rules.splice(index - 1, 0, moved);
					dirty = true;
					renderRows();
				}
			}, writable && index > 0);
			const down = button('下移', () => {
				if (!writable)
					return;
				collect();
				if (index < rules.length - 1) {
					const moved = rules.splice(index, 1)[0];
					rules.splice(index + 1, 0, moved);
					dirty = true;
					renderRows();
				}
			}, writable && index < rules.length - 1);
			const remove = button('删除', () => {
				if (!writable)
					return;
				collect();
				rules.splice(index, 1);
				dirty = true;
				renderRows();
			}, writable);
			const row = E('tr', { 'class': 'tr' }, [
				text('td', id),
				E('td', {}, [ rat ]),
				E('td', {}, [ arfcn ]),
				E('td', {}, [ pci ]),
				E('td', {}, DAYS.map((day, position) =>
					E('label', { 'style': 'margin-right:.35rem' }, [ dayBoxes[position], DAY_LABELS[day] ]))),
				E('td', {}, [ allDay ]),
				E('td', {}, [ start ]),
				E('td', {}, [ end ]),
				E('td', { 'style': 'white-space:nowrap' }, [ up, down, remove ])
			]);
			return { id, rat, arfcn, pci, days: dayBoxes, allDay, start, end, row };
		}

		function renderRows() {
			rows = rules.map((rule, index) => rowFor(rule, index));
			tbody.replaceChildren.apply(tbody, rows.map(item => item.row));
			count.textContent = '规则 ' + rules.length + ' / ' + limit;
			addButton.disabled = !writable || rules.length >= limit;
		}

		function renderStatus() {
			const nodes = [];
			if (!status) {
				nodes.push(text('p', readNote));
			} else {
				if (readNote)
					nodes.push(text('p', readNote));
				nodes.push(text('p', '已提交开关：' +
					(status.enabled === true ? '已启用' : status.enabled === false ? '未启用' : '未读取')));
				nodes.push(text('p', '阶段：' + phaseText(status)));
				nodes.push(text('p', '设备时间：' + (status.clock && status.clock.trusted === true ?
					'已受信（' + (status.clock.source === 'rtc' ? 'RTC' : status.clock.source === 'ntp' ? 'NTP' : status.clock.source || '来源未知') + '）' :
					status.clock && status.clock.trusted === false ? '未受信' : '未读取')));
				nodes.push(text('p', '当前时段：' + windowText(status.window)));
				nodes.push(text('p', '原配置基线：' + baselineText(status)));
				nodes.push(text('p', '手工接管：' +
					(status.manual_override === true ? '是（排程暂停）' : status.manual_override === false ? '否' : '未读取')));
				nodes.push(text('p', '恢复状态：' +
					(status.restore_pending === true ? '等待恢复原配置' : status.restore_pending === false ? '无' : '未读取')));
				nodes.push(text('p', '规则数：' + (Array.isArray(status.rules) ? status.rules.length : 0) + ' / ' + limit));
				if (status.reason)
					nodes.push(text('p', '原因：' + String(status.reason)));
				if (status.baseline_known === false)
					nodes.push(text('p', '原配置基线未知：请先在“多小区列表锁”区明确提交现有名单或清空列表；排程不会自动清空。'));
				if (status.manual_override === true)
					nodes.push(text('p', '排程已被手工接管暂停；确认保存启用状态后恢复。'));
				if (status.phase === 'needs_review')
					nodes.push(text('p', '需人工核对当前基带与锁状态；不会自动重试。'));
			}
			statusBox.replaceChildren.apply(statusBox, nodes);
		}

		function apply(data, force) {
			status = data;
			if (Number.isInteger(data.revision))
				revision = data.revision;
			limit = Number.isInteger(data.max_rules) && data.max_rules > 0 && data.max_rules <= MAX_RULES ? data.max_rules : MAX_RULES;
			if (force || !dirty) {
				enabledBox.checked = data.enabled === true;
				rules = Array.isArray(data.rules) ? data.rules.map(normalize) : [];
				dirty = false;
				renderRows();
			}
			renderStatus();
			saveButton.disabled = !writable || !status;
		}

		async function refreshStatus(force, prefix) {
			if (!readable || reading)
				return;
			reading = true;
			readButton.disabled = true;
			message.textContent = '正在读取排程状态…';
			const lead = prefix ? prefix + ' ' : '';
			try {
				const data = await readSchedule();
				if (data && data.ok) {
					readNote = '';
					apply(data, force);
					message.textContent = lead + (force ? '排程状态已重新读取。' :
						dirty ? '排程状态已读取；保留未保存的草稿与规则 ID。' : '排程状态已读取。');
				} else {
					readNote = '排程状态读取失败；' + (status ? '以下为上次读取，尚未刷新。' : '尚未取得状态。');
					renderStatus();
					message.textContent = lead + '排程状态读取失败。';
				}
			} catch (e) {
				readNote = '排程状态读取失败；' + (status ? '以下为上次读取，尚未刷新。' : '尚未取得状态。');
				renderStatus();
				message.textContent = lead + '排程状态读取失败。';
			} finally {
				reading = false;
				readButton.disabled = !readable;
			}
		}

		function serialize() {
			if (!Array.isArray(rules) || rules.length > limit)
				return { error: '最多 ' + limit + ' 条规则。' };
			const seen = new Set();
			const output = [];
			for (const rule of rules) {
				const id = validId(rule.id) ? rule.id : '（无效 ID）';
				if (!validId(rule.id))
					return { error: '规则 ' + id + ' 的 ID 无效。' };
				if (seen.has(rule.id))
					return { error: '规则 ID ' + rule.id + ' 重复。' };
				seen.add(rule.id);
				const bounds = LIMITS[rule.rat];
				if (!bounds)
					return { error: '规则 ' + id + ' 的制式无效。' };
				const arfcn = integer(rule.arfcn, bounds.arfcn[0], bounds.arfcn[1]);
				if (arfcn === null)
					return { error: '规则 ' + id + ' 的 ARFCN 超出 ' + rule.rat + ' 范围。' };
				const pci = integer(rule.pci, bounds.pci[0], bounds.pci[1]);
				if (pci === null)
					return { error: '规则 ' + id + ' 的 PCI 超出 ' + rule.rat + ' 范围。' };
				if (!Array.isArray(rule.days) || !rule.days.length)
					return { error: '规则 ' + id + ' 至少选择一个星期。' };
				if (new Set(rule.days).size !== rule.days.length ||
				    rule.days.some(day => !Number.isInteger(day) || day < 1 || day > 7))
					return { error: '规则 ' + id + ' 的星期无效。' };
				if (typeof rule.all_day != 'boolean')
					return { error: '规则 ' + id + ' 的全天标记无效。' };
				let start = '', end = '';
				if (!rule.all_day) {
					if (!validTime(rule.start) || !validTime(rule.end))
						return { error: '规则 ' + id + ' 的起止时间须为 HH:MM。' };
					if (rule.start === rule.end)
						return { error: '规则 ' + id + ' 的起止时间不能相同。' };
					start = rule.start;
					end = rule.end;
				}
				output.push({
					id: rule.id,
					rat: rule.rat,
					arfcn,
					pci,
					days: rule.days.slice().sort((a, b) => a - b),
					all_day: rule.all_day,
					start,
					end
				});
			}
			return { rules: output };
		}

		function save() {
			if (!writable) {
				message.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			if (!status) {
				message.textContent = '请先读取排程状态。';
				return;
			}
			collect();
			const result = serialize();
			if (result.error) {
				message.textContent = result.error;
				return;
			}
			const next = result.rules;
			const enabled = enabledBox.checked === true;
			const notes = [];
			if (status.manual_override === true)
				notes.push('当前为手工接管暂停；确认保存启用状态后恢复排程。');
			if (status.baseline_known === false)
				notes.push('原配置基线未知：需先在“多小区列表锁”区明确提交现有名单或清空；排程不会自动清空。');
			ui.showModal('确认提交小区排程', [
				text('p', '将' + (enabled ? '启用' : '禁用') + '排程并提交 ' + next.length + ' 条规则。'),
				text('p', '规则按路由器本地时间生效；提交可能触发小区锁定或恢复，期间可能短暂断网。'),
				...notes.map(note => text('p', note)),
				button('取消', () => ui.hideModal()),
				button('确认提交', () => {
					ui.hideModal();
					commit(next, enabled);
				})
			]);
		}

		async function commit(next, enabled) {
			dirty = true;
			let accepted = null;
			await run(async () => {
				accepted = await setSchedule(revision, enabled, next, true);
				return accepted;
			}, () => '排程已提交（已接受），正在重新读取状态…', true, null,
				(data, fallback) => ERRORS[data && data.error] || fallback);
			const ok = !!(accepted && accepted.ok);
			if (ok) {
				if (Number.isInteger(accepted.revision))
					revision = accepted.revision;
				dirty = false;
			}
			const failure = '提交失败：' + (ERRORS[accepted && accepted.error] || '未取得有效结果。') + ' 未自动重试。';
			await refreshStatus(ok, ok ? '排程已提交（已接受）。' : failure);
		}

		enabledBox.checked = false;
		renderRows();
		renderStatus();
		refreshStatus(false);

		return E('section', { 'class': 'cbi-section' }, [
			text('h3', '定时小区锁定'),
			text('p', '按路由器本地时间在指定时段锁定物理小区。规则提交需确认；提交后以状态读回为准；“已应用”不代表当前服务小区已匹配。'),
			E('div', { 'style': 'display:flex;gap:.6rem;flex-wrap:wrap;align-items:center' }, [ readButton, count ]),
			E('div', { 'style': 'margin:.4rem 0' }, [
				E('label', { 'style': 'display:inline-flex;gap:.4rem;align-items:center' }, [
					enabledBox, text('span', '启用排程（提交后生效）')
				])
			]),
			statusBox,
			message,
			...(readable ? [] : [ text('p', '当前运行集不提供排程读取。') ]),
			...(writable ? [] : [ text('p', '当前会话无写权限，仅可查看。') ]),
			E('div', { 'style': 'overflow-x:auto' }, [
				E('table', { 'class': 'table' }, [
					E('thead', {}, [
						E('tr', { 'class': 'tr table-titles' }, [
							text('th', 'ID'), text('th', '制式'), text('th', 'ARFCN'), text('th', 'PCI'),
							text('th', '星期'), text('th', '全天'), text('th', '开始'), text('th', '结束'), text('th', '操作')
						])
					]),
					tbody
				])
			]),
			E('div', { 'style': 'display:flex;gap:.6rem;flex-wrap:wrap;margin-top:.5rem' }, [ addButton, saveButton ])
		]);
	}
});
