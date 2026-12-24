'use strict';
'require baseclass';
'require rpc';
'require ui';
'require rg500l.metrics as metrics';

const readMimo = rpc.declare({ object:'rg500l.mobile', method:'mimo', reject:true });
const readEndc = rpc.declare({ object:'rg500l.mobile', method:'endc', reject:true });
const writeMimo = rpc.declare({ object:'rg500l.mobile', method:'mimo_set', params:['rat','mode','confirm'], reject:true });
const binary = (value, on, off) => value === 1 ? on : value === 0 ? off : value === undefined ? '尚未查询' : '未上报';
const readPlmn = rpc.declare({ object:'rg500l.mobile', method:'plmn', reject:true });
const writePlmn = rpc.declare({ object:'rg500l.mobile', method:'plmn_set', params:['mode','plmn','act','confirm'], reject:true });
const readFlight = rpc.declare({ object:'rg500l.mobile', method:'flight', reject:true });
const writeFlight = rpc.declare({ object:'rg500l.mobile', method:'flight_set', params:['enabled','confirm'], reject:true });

function select(label, options) {
	return E('select', { 'aria-label':label }, options.map(([value, title]) => E('option', { value }, [title])));
}

function confirmChange(button, title, description, apply) {
	ui.showModal(title, [E('p', {}, [description]), button('取消', () => ui.hideModal()),
		button('确认设置', () => { ui.hideModal(); return apply(); })]);
}

function notDispatched(error) {
	return ['invalid','busy','disabled','unsupported','unavailable','config','config_pending'].includes(error);
}

function field(value) {
	return value === undefined ? '尚未查询' : value == null ? '待核对' : String(value);
}

function plmnSection(button, run, readable, writable) {
	const table = E('div'), error = E('span', { role:'alert' });
	let observed = {}, receipt = '尚未提交';
	function draw() {
		table.replaceChildren(metrics.rows([
			['选网模式读回', observed.mode === 0 ? '自动' : observed.mode === 1 ? '手动' : field(observed.mode)],
			['数字运营商读回', field(observed.plmn)], ['+COPS? 接入制式码', field(observed.act)],
			['最近选网请求', receipt]
		]));
	}
	const mode = select('选网模式', [['auto','自动'],['manual','手动']]);
	const operator = E('input', { type:'text', inputmode:'numeric', maxlength:6, 'aria-label':'数字 PLMN', placeholder:'5 或 6 位数字' });
	const act = select('选网接入制式', [['0','不指定'],['7','LTE'],['12','NG-RAN'],['13','EN-DC']]);
	function sync() {
		operator.disabled = act.disabled = !writable || mode.value !== 'manual';
		error.textContent = '';
	}
	mode.disabled = !writable;
	mode.onchange = sync;
	sync();
	function forget() { observed = {mode:null,plmn:null,act:null}; }
	const apply = button('提交选网请求', () => {
		const manual = mode.value === 'manual', code = manual ? operator.value : '', access = manual ? Number(act.value) : 0;
		if (manual && (!/^[0-9]{5,6}$/.test(code) || !['0','7','12','13'].includes(act.value))) {
			error.textContent = '请输入 5 或 6 位数字 PLMN，并选择接入制式。'; return;
		}
		if (!manual && mode.value !== 'auto') return;
		error.textContent = '';
		confirmChange(button, '确认选网', manual ? '手动选择 ' + code + '，蜂窝连接可能中断。' : '恢复自动选网，蜂窝连接可能中断。',
			() => run(() => writePlmn(manual ? 1 : 0, code, access, true), d => {
				forget();
				receipt = d.accepted === true && d.callback_status === 0 ? '回调已确认接受' : '结果未确认';
				draw(); return receipt + '。请读取驻网信息核对。';
			}, true, null, (d, message) => {
				if (notDispatched(d?.error)) return message;
				forget();
				receipt = d?.error === 'callback_error' && Number.isInteger(d.callback_status) ?
					'回调状态 ' + d.callback_status : '结果未确认';
				draw(); return receipt + '。请读取驻网信息核对。';
			}));
	}, writable);
	draw();
	return E('section', { class:'cbi-section' }, [
		E('h3', {}, ['运营商选择']), table,
		button('读取驻网信息', () => run(readPlmn, d => {
			observed = d; draw(); return '已读取当前选网模式和运营商。';
		}, false, null, (d, message) => { if (d?.error !== 'busy') { forget(); draw(); } return message; }), readable),
		E('div', { class:'cbi-value' }, [
			E('label', {}, ['选网模式 ', mode]), ' ', E('label', {}, ['数字 PLMN ', operator]), ' ',
			E('label', {}, ['接入制式 ', act]), ' ', apply, ' ', error
		])
	]);
}

function flightSection(button, run, readable, writable) {
	const table = E('div');
	let state = {};
	const networks = { open:'准入已开放', paused:'已确认暂停', pending:'等待链路状态',
		armed:'等待拨号', external:'由其他设置控制', manual:'保持手动停用', pending_meter:'等待流量读数' };
	function draw() {
		table.replaceChildren(metrics.rows([
			['期望飞行模式', binary(state.desired, '启用', '关闭')],
			['基带 CFUN 读回', state.cfun === 4 ? '4（射频关闭）' : state.cfun === 1 ? '1（完整功能）' : field(state.cfun)],
			['数据准入策略', state.gate === 'hold' ? '禁止拨号' : state.gate === 'open' ? '允许拨号' : field(state.gate)],
			['最近网络执行状态', networks[state.network] ?? field(state.network)]
		]));
	}
	function update(d) {
		state = { desired:d?.desired ?? null, cfun:d?.cfun ?? null, gate:d?.gate ?? null, network:d?.network ?? null };
		draw();
	}
	const desired = select('期望飞行模式', [['','选择状态'],['1','启用'],['0','关闭']]);
	desired.disabled = !writable;
	const apply = button('设置飞行模式', () => {
		if (!['0','1'].includes(desired.value)) return;
		const enabled = Number(desired.value);
		confirmChange(button, '确认修改飞行模式', enabled ?
			'将关闭蜂窝射频。关闭写入权限后，重启时仍会应用已保存的飞行模式。请通过 LAN 或 USB 管理设备。' :
			'将恢复蜂窝射频。数据连接仍遵循配额和拨号策略。',
			() => run(() => writeFlight(enabled, true), d => {
				update(d); return '已核对基带功能级并保存期望状态。';
			}, true, null, (d, message) => {
				if (notDispatched(d?.error) && d?.desired == null) return message;
				update(d);
				if (d?.error === 'policy_unconfirmed') return '射频和保存值已确认，网络策略执行结果待核对。';
				if (d?.error === 'save_failed') return '射频读回已更新，期望状态保存未确认。';
				return message;
			}));
	}, writable);
	draw();
	return E('section', { class:'cbi-section' }, [
		E('h3', {}, ['持久飞行模式']), table,
		button('读取飞行模式', () => run(readFlight, d => { update(d); return '已读取期望状态和基带功能级。'; },
			false, null, (d, message) => { if (d?.error !== 'busy') update(d); return message; }), readable),
		E('div', { class:'cbi-value' }, [E('label', {}, ['期望飞行模式 ', desired]), ' ', apply])
	]);
}

return baseclass.extend({
	section(button, run, readable, writable) {
		const modes = {}, flags = {};
		const table = E('div');
		function draw() {
			table.replaceChildren(metrics.rows([
				['LTE 4×4 MIMO 配置', binary(modes.LTE, '启用', '关闭')],
				['NR 4×4 MIMO 配置', binary(modes.NR, '启用', '关闭')],
				['EN-DC 可用标志', binary(flags.endc_available, '可用', '不可用')],
				['DCNR 受限标志', binary(flags.dcnr_restricted, '受限', '未受限')]
			]));
		}
		const rat = E('select', { 'aria-label':'MIMO 制式' }, [
			E('option', { value:'LTE' }, ['LTE']), E('option', { value:'NR' }, ['NR'])
		]);
		const mode = E('select', { 'aria-label':'4×4 MIMO 配置' }, [
			E('option', { value:'' }, ['选择配置']), E('option', { value:'1' }, ['启用']),
			E('option', { value:'0' }, ['关闭'])
		]);
		rat.disabled = mode.disabled = !writable;
		const apply = button('设置 4×4 MIMO', () => {
			if (!['LTE','NR'].includes(rat.value) || !['0','1'].includes(mode.value)) return;
			const target = rat.value, requested = Number(mode.value);
			ui.showModal('确认修改 MIMO 配置', [
				E('p', {}, [target + ' 4×4 MIMO 将' + (requested ? '启用' : '关闭') + '。蜂窝连接可能暂时中断。']),
				button('取消', () => ui.hideModal()),
				button('确认设置', () => {
					ui.hideModal();
					run(() => writeMimo(target, requested, true), d => {
						modes[target] = d.rat === target ? d.mode : null;
						draw();
						return modes[target] === requested ? target + ' 配置已读回。' : '读回与请求不一致，请重新查询。';
					}, true, null, (d, message) => {
						if (['busy','invalid','disabled','unsupported'].includes(d?.error)) return message;
						const confirmedAcceptance = d?.accepted === true && d.rat === target;
						modes[target] = confirmedAcceptance ? (d.mode ?? null) : null;
						draw();
						return confirmedAcceptance ? '基带已接受请求，但同制式读回未确认目标值。' :
							target + ' 写入结果未知，请读取 MIMO 配置核对。';
					});
				})
			]);
		}, writable);
		draw();
		const mimoSection = E('section', { class:'cbi-section' }, [
			E('h3', {}, ['MIMO 与双连接']), E('p', {}, ['按需显示最近的配置和能力读回。实际传输层数及 NSA 驻留需单独观测。']),
			table,
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [
				button('读取 MIMO 配置', () => run(readMimo, d => {
					modes.LTE = d.LTE; modes.NR = d.NR; draw(); return 'MIMO 配置已读回。';
				}), readable),
				button('读取 EN-DC 标志', () => run(readEndc, d => {
					flags.endc_available = d.endc_available; flags.dcnr_restricted = d.dcnr_restricted; draw();
					return 'EN-DC 标志已读回。';
				}), readable),
				rat, mode, apply
			])
		]);
		return E('div', {}, [mimoSection, plmnSection(button, run, readable, writable),
			flightSection(button, run, readable, writable)]);
	}
});
