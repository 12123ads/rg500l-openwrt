'use strict';
'require view';
'require rpc';
'require network';
'require ui';

const MAX_RULES = 64;
const MAX_KBIT = 10000000;
const DAYS = [ 1, 2, 3, 4, 5, 6, 7 ];
const DAY_LABELS = { 1: '一', 2: '二', 3: '三', 4: '四', 5: '五', 6: '六', 7: '日' };
const STATES = {
	disabled: '已禁用',
	active: '生效中',
	idle: '空闲',
	waiting_clock: '等待校时',
	waiting_wan: '等待 WAN',
	applying: '应用中',
	conflict: '配置冲突',
	error: '错误'
};
const ERRORS = {
	invalid: '配置无效，请检查接入网、MAC、速率与时段。',
	stale: '配置已被修改，请核对后重新提交。',
	busy: '限速服务暂忙，请稍后再试。',
	conflict: '与现有规则冲突。',
	apply: '应用失败。',
	storage: '保存失败。'
};

const callStatus = rpc.declare({ object: 'rg500l.ratelimit', method: 'status', reject: true });
const callSave = rpc.declare({
	object: 'rg500l.ratelimit',
	method: 'save',
	params: [ 'enabled', 'rules', 'revision', 'confirm' ],
	reject: true
});

function parseKbit(value) {
	const text = String(value == null ? '' : value).trim();
	if (!/^[0-9]+$/.test(text))
		return null;
	const number = Number(text);
	return number <= MAX_KBIT ? number : null;
}

function validMac(mac) {
	return /^([0-9a-f]{2}:){5}[0-9a-f]{2}$/.test(String(mac || '').toLowerCase());
}

function validTime(value) {
	return /^([01][0-9]|2[0-3]):[0-5][0-9]$/.test(value);
}

function validRule(rule) {
	if (!rule || (rule.network !== 'lan' && rule.network !== 'usb') || !validMac(rule.mac))
		return false;
	if (!Number.isInteger(rule.up_kbit) || !Number.isInteger(rule.down_kbit))
		return false;
	if (rule.up_kbit < 0 || rule.down_kbit < 0 ||
	    rule.up_kbit > MAX_KBIT || rule.down_kbit > MAX_KBIT)
		return false;
	if (rule.up_kbit + rule.down_kbit <= 0)
		return false;
	if (!Array.isArray(rule.days))
		return false;
	if (!rule.days.length)
		return rule.start === '' && rule.end === '';
	if (rule.days.some(day => !Number.isInteger(day) || day < 1 || day > 7))
		return false;
	if (new Set(rule.days).size !== rule.days.length)
		return false;
	return validTime(rule.start) && validTime(rule.end);
}

function validRules(rules) {
	return Array.isArray(rules) && rules.length <= MAX_RULES && rules.every(validRule);
}

function hostOptions(hints, current) {
	const options = [];
	const seen = {};
	for (const mac of Object.keys(hints || {})) {
		const lower = mac.toLowerCase();
		if (seen[lower])
			continue;
		seen[lower] = true;
		const host = hints[mac] || {};
		options.push([ lower, host.name ? host.name + ' (' + lower + ')' : lower ]);
	}
	if (current && !seen[String(current).toLowerCase()])
		options.unshift([ String(current).toLowerCase(), String(current).toLowerCase() ]);
	return options;
}

return view.extend({
	load: function() {
		return Promise.all([
			L.resolveDefault(callStatus(), null),
			L.resolveDefault(network.fetchHostHints(), {})
		]);
	},

	render: function(data) {
		let status = (data && data[0] && data[0].ok) ? data[0] : null;
		const hints = (data && data[1]) || {};
		let enabled = !!(status && status.enabled);
		let revision = status ? String(status.revision || '') : '';
		let rules = (status && Array.isArray(status.rules)) ? status.rules.map(function(rule) {
			return {
				network: rule.network === 'usb' ? 'usb' : 'lan',
				mac: String(rule.mac || '').toLowerCase(),
				up_kbit: Number(rule.up_kbit) || 0,
				down_kbit: Number(rule.down_kbit) || 0,
				days: Array.isArray(rule.days) ? rule.days.slice() : [],
				start: rule.start || '',
				end: rule.end || ''
			};
		}) : [];
		const canWrite = L.hasViewPermission();
		const refs = [];
		const tbody = E('tbody', {});
		const stateLine = E('span', { 'id': 'ratelimit-state' }, [ '' ]);
		const activeLine = E('span', { 'id': 'ratelimit-active' }, [ '' ]);
		const wanLine = E('span', { 'id': 'ratelimit-wan' }, [ '' ]);
		const message = E('p', { 'class': 'cbi-value-description', 'role': 'status' }, [ '' ]);

		const enabledBox = E('input', {
			'id': 'ratelimit-enabled',
			'type': 'checkbox',
			'checked': enabled || null,
			'disabled': !canWrite
		});

		const addButton = E('button', {
			'class': 'btn cbi-button cbi-button-add',
			'disabled': !canWrite,
			'click': function() { addRule(); }
		}, [ '添加规则' ]);

		const saveButton = E('button', {
			'class': 'btn cbi-button cbi-button-save',
			'disabled': !canWrite || !status,
			'click': function() { saveDraft(); }
		}, [ '保存' ]);

		function applyStatus(next, keepForm) {
			if (!next || !next.ok)
				return;
			status = next;
			enabled = !!next.enabled;
			revision = String(next.revision || '');
			stateLine.textContent = STATES[next.state] || next.state || '';
			activeLine.textContent = '生效规则：' + (Number(next.active_count) || 0) + ' 条';
			wanLine.textContent = next.wan ? 'WAN：' + next.wan : '';
			if (!keepForm)
				enabledBox.checked = enabled;
		}

		function readRules() {
			const next = [];
			for (const ref of refs) {
				const up = parseKbit(ref.up.value);
				const down = parseKbit(ref.down.value);
				const allDay = !!ref.allDay.checked;
				next.push({
					network: ref.network.value,
					mac: String(ref.mac.value || '').toLowerCase(),
					up_kbit: up,
					down_kbit: down,
					days: allDay ? [] : DAYS.filter(function(day) { return ref.days[day - 1].checked; }),
					start: allDay ? '' : String(ref.start.value || ''),
					end: allDay ? '' : String(ref.end.value || '')
				});
			}
			rules = next;
			return next;
		}

		function ruleRow(rule, index) {
			const ref = { days: [] };
			ref.network = E('select', {
				'id': 'rule-' + index + '-network',
				'disabled': !canWrite
			}, [ [ 'lan', 'LAN' ], [ 'usb', 'USB' ] ].map(function(entry) {
				return E('option', { 'value': entry[0], 'selected': rule.network === entry[0] }, [ entry[1] ]);
			}));
			ref.network.value = rule.network;
			ref.mac = E('select', {
				'id': 'rule-' + index + '-mac',
				'disabled': !canWrite
			}, hostOptions(hints, rule.mac).map(function(entry) {
				return E('option', {
					'value': entry[0],
					'selected': String(rule.mac).toLowerCase() === String(entry[0]).toLowerCase()
				}, [ entry[1] ]);
			}));
			ref.mac.value = String(rule.mac).toLowerCase();
			ref.up = E('input', {
				'id': 'rule-' + index + '-up',
				'type': 'number', 'min': 0, 'max': MAX_KBIT, 'step': 1,
				'value': String(rule.up_kbit),
				'disabled': !canWrite
			});
			ref.down = E('input', {
				'id': 'rule-' + index + '-down',
				'type': 'number', 'min': 0, 'max': MAX_KBIT, 'step': 1,
				'value': String(rule.down_kbit),
				'disabled': !canWrite
			});
			ref.allDay = E('input', {
				'id': 'rule-' + index + '-allday',
				'type': 'checkbox',
				'checked': rule.days.length === 0 || null,
				'disabled': !canWrite
			});
			ref.allDay.onchange = function() {
				syncWriteControls();
			};
			ref.days = DAYS.map(function(day) {
				return E('input', {
					'id': 'rule-' + index + '-day-' + day,
					'type': 'checkbox',
					'value': String(day),
					'checked': rule.days.indexOf(day) >= 0 || null,
					'disabled': !canWrite
				});
			});
			ref.start = E('input', {
				'id': 'rule-' + index + '-start',
				'type': 'time',
				'value': rule.start,
				'disabled': !canWrite
			});
			ref.end = E('input', {
				'id': 'rule-' + index + '-end',
				'type': 'time',
				'value': rule.end,
				'disabled': !canWrite
			});
			refs[index] = ref;

			const removeButton = E('button', {
				'class': 'btn cbi-button cbi-button-remove',
				'disabled': !canWrite,
				'click': function() {
					if (!canWrite || saving)
						return;
					readRules();
					rules.splice(index, 1);
					renderRules();
				}
			}, [ '删除' ]);
			ref.removeButton = removeButton;

			return E('tr', { 'class': 'cbi-rowstyle-' + (index % 2 + 1) }, [
				E('td', { 'class': 'cbi-value-field' }, [ ref.network ]),
				E('td', { 'class': 'cbi-value-field' }, [ ref.mac ]),
				E('td', { 'class': 'cbi-value-field' }, [ ref.up ]),
				E('td', { 'class': 'cbi-value-field' }, [ ref.down ]),
				E('td', { 'class': 'cbi-value-field' }, [
					E('label', {}, [ ref.allDay, ' 每天全天' ]),
					E('span', {}, [ ' ' ]),
					...DAYS.map(function(day, pos) {
						return E('label', { 'style': 'margin-right:4px' }, [ ref.days[pos], DAY_LABELS[day] ]);
					})
				]),
				E('td', { 'class': 'cbi-value-field' }, [ ref.start ]),
				E('td', { 'class': 'cbi-value-field' }, [ ref.end ]),
				E('td', { 'class': 'cbi-value-field' }, [ removeButton ])
			]);
		}

		function syncWriteControls() {
			const busy = !canWrite || saving;
			enabledBox.disabled = busy;
			addButton.disabled = busy || rules.length >= MAX_RULES;
			saveButton.disabled = busy || !status;
			for (const ref of refs) {
				ref.network.disabled = busy;
				ref.mac.disabled = busy;
				ref.up.disabled = busy;
				ref.down.disabled = busy;
				ref.allDay.disabled = busy;
				for (const box of ref.days)
					box.disabled = busy || ref.allDay.checked;
				ref.start.disabled = busy || ref.allDay.checked;
				ref.end.disabled = busy || ref.allDay.checked;
				ref.removeButton.disabled = busy;
			}
		}

		function renderRules() {
			refs.length = 0;
			tbody.replaceChildren.apply(tbody, rules.map(function(rule, index) {
				return ruleRow(rule, index);
			}));
			syncWriteControls();
		}

		function addRule() {
			if (!canWrite || saving)
				return;
			readRules();
			if (rules.length >= MAX_RULES) {
				message.textContent = '最多 64 条规则。';
				return;
			}
			rules.push({
				network: 'lan',
				mac: String(Object.keys(hints || {})[0] || '').toLowerCase(),
				up_kbit: 0,
				down_kbit: 0,
				days: [],
				start: '',
				end: ''
			});
			renderRules();
		}

		async function refreshStatus() {
			try {
				const next = await callStatus();
				applyStatus(next, true);
				return !!(next && next.ok);
			} catch (e) {
				return false;
			}
		}

		let saving = false;

		async function submit() {
			if (!canWrite || saving)
				return;
			if (!validRules(rules)) {
				message.textContent = ERRORS.invalid;
				return;
			}
			const payload = rules.map(function(rule) {
				return {
					network: rule.network,
					mac: rule.mac,
					up_kbit: rule.up_kbit,
					down_kbit: rule.down_kbit,
					days: rule.days.slice(),
					start: rule.start,
					end: rule.end
				};
			});
			saving = true;
			syncWriteControls();
			try {
				const result = await callSave(enabledBox.checked, payload, revision, true);
				if (result && result.ok) {
					applyStatus(result, false);
					rules = (result.rules || []).map(function(rule) {
						return {
							network: rule.network === 'usb' ? 'usb' : 'lan',
							mac: String(rule.mac || '').toLowerCase(),
							up_kbit: Number(rule.up_kbit) || 0,
							down_kbit: Number(rule.down_kbit) || 0,
							days: Array.isArray(rule.days) ? rule.days.slice() : [],
							start: rule.start || '',
							end: rule.end || ''
						};
					});
					renderRules();
					message.textContent = '已保存。';
				} else {
					const base = ERRORS[result && result.error] || '保存失败，请稍后重试。';
					const refreshed = await refreshStatus();
					message.textContent = base + (refreshed ? ' 状态已刷新；草稿保留。' : ' 状态读取失败；草稿保留。');
				}
			} catch (e) {
				const refreshed = await refreshStatus();
				message.textContent = '保存失败，结果未知，请先核对。' +
					(refreshed ? ' 状态已刷新；草稿保留。' : ' 状态读取失败；草稿保留。');
			} finally {
				saving = false;
				syncWriteControls();
			}
		}

		function saveDraft() {
			if (!canWrite) {
				message.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			if (saving)
				return;
			readRules();
			if (!validRules(rules)) {
				message.textContent = ERRORS.invalid;
				return;
			}
			const warning = enabledBox.checked
				? '总开关开启期间全机路由转发走 CPU（纯 LAN 互访不分类），即使规则未命中或处于空闲时段也一样，吞吐可能下降。'
				: '';
			ui.showModal('保存客户端限速', [
				E('p', {}, [ warning ]),
				E('div', { 'class': 'right' }, [
					E('button', { 'class': 'btn', 'click': function() { ui.hideModal(); } }, [ '取消' ]),
					E('button', {
						'class': 'btn cbi-button cbi-button-action important',
						'click': function() { ui.hideModal(); submit(); }
					}, [ '确认保存' ])
				])
			]);
		}

		applyStatus(status, true);
		if (!status) {
			stateLine.textContent = '无法读取';
			activeLine.textContent = '';
			wanLine.textContent = '';
		}
		renderRules();

		return E('div', { 'class': 'cbi-map' }, [
			E('h2', {}, [ '客户端限速' ]),
			E('div', { 'class': 'cbi-map-descr' }, [
				'按接入网与客户端 MAC 限制经蜂窝转发的上下行速率。单向 0 表示不限，每条规则至少一个方向大于 0；最多 64 条。'
			]),
			E('div', { 'class': 'cbi-section' }, [
				E('h3', {}, [ '状态' ]),
				E('div', { 'class': 'cbi-value' }, [
					E('label', { 'class': 'cbi-value-title' }, [ '当前状态' ]),
					E('div', { 'class': 'cbi-value-field' }, [
						stateLine, E('br'), activeLine, E('br'), wanLine
					])
				]),
				E('div', { 'class': 'cbi-value' }, [
					E('label', { 'class': 'cbi-value-title' }, [ '启用限速' ]),
					E('div', { 'class': 'cbi-value-field' }, [
						enabledBox,
						E('p', { 'class': 'cbi-value-description' }, [
							'总开关开启后全机路由转发走 CPU（纯 LAN 互访不分类），空闲时段也如此，吞吐可能下降。'
						])
					])
				]),
				message,
				E('p', { 'class': 'cbi-value-description' }, [
					canWrite ? '' : '当前会话无写权限，仅可查看。'
				])
			]),
			E('div', { 'class': 'cbi-section' }, [
				E('h3', {}, [ '规则' ]),
				E('div', { 'style': 'max-width:100%;overflow-x:auto' }, [
					E('table', { 'class': 'cbi-section-table' }, [
						E('thead', {}, [
							E('tr', { 'class': 'tr table-titles' }, [
								E('th', {}, [ '接入网' ]),
								E('th', {}, [ '客户端 MAC' ]),
								E('th', {}, [ '上行 kbit/s' ]),
								E('th', {}, [ '下行 kbit/s' ]),
								E('th', {}, [ '星期与时段' ]),
								E('th', {}, [ '开始' ]),
								E('th', {}, [ '结束' ]),
								E('th', {}, [ '操作' ])
							])
						]),
						tbody
					])
				]),
				E('div', { 'class': 'cbi-page-actions' }, [ addButton, saveButton ])
			])
		]);
	}
});
