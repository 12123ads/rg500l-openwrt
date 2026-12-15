'use strict';
'require view';
'require rpc';
'require poll';
'require ui';

const readModem = rpc.declare({ object: 'rg500l', method: 'status', expect: { '': {} } });
const readWAN = rpc.declare({ object: 'network.interface.wan', method: 'status', expect: { '': {} } });
const labels = {
	starting: '正在启动', mounting: '加载基带运行环境', nvram: '读取校准参数',
	handshake: '等待基带握手', unavailable: '此版本未安装基带组件',
	services: '正在启动拨号服务', stopped: '基带服务停止', ready: '就绪',
	offline: '已断开', online: '已连接', connecting: '正在拨号',
	RG_NO_APN: '无法自动选择 APN，请在 WAN 接口中手动设置', RG_ROAMING: '已禁止数据漫游',
	RG_SIM_LOCKED: 'SIM 已锁定', RG_SIM_MISSING: '等待 SIM 就绪', RG_REGISTERING: '等待网络注册',
	RG_STARTING: '基带准备中', RG_BAD_APN: 'APN 格式错误', RG_BAD_FAMILY: 'IP 类型错误',
	RG_BAD_LINK: '未获得可用的蜂窝地址', RG_ACTIVATION: '拨号失败，请检查 APN',
	RG_LINK_LOST: '连接中断，正在重试'
};
const actions = ['up','down','redial'].map(method =>
	rpc.declare({ object: 'rg500l', method: method, expect: { accepted: false } }));

function usage(value) {
	let bytes = Number(value) || 0;
	const units = ['B','KiB','MiB','GiB','TiB'];
	let i = 0;
	while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
	return bytes.toFixed(i > 0 ? 1 : 0) + ' ' + units[i];
}

function read() {
	return Promise.all([readModem(), L.resolveDefault(readWAN(), {})]);
}

return view.extend({
	load: read,
	render: function(data) {
		const summary = E('h3');
		const table = E('div', { 'class':'table' });
		const actionsBox = E('div', { 'class':'cbi-page-actions' });
		const hint = E('p');
		let pending = false;
		const buttons = ['连接','断开','重新拨号'].map((name, i) => E('button', {
			'class':'cbi-button ' + ['cbi-button-positive','cbi-button-negative','cbi-button-action'][i],
			'type':'button',
			'click': ui.createHandlerFn(this, function() {
				pending = true;
				buttons.forEach(b => { b.disabled = true; });
				return actions[i]().then(function(ok) {
					if (!ok) throw new Error('请检查 WAN 协议与基带状态');
					return read().then(update);
				}).catch(function(err) {
					ui.addNotification(null, E('p', {}, [err.message]), 'error');
				}).finally(function() { pending = false; });
			})
		}, [name]));
		function update([m, w]) {
			const on = !!w.up && !!m.device;
			const v4 = (w['ipv4-address'] || []).length > 0;
			const v6 = (w['ipv6-address'] || []).length > 0;
			const pd = (w['ipv6-prefix'] || []).length > 0;
			const signal = m.csq !== '' && m.csq != null ? Number(m.csq) : null;
			const radio = { '7':'4G LTE', '11':'5G NR', '13':'5G NSA' }[m.rat] || '—';
			const sim = { ready:'就绪', locked:'已锁定' }[m.sim] || '等待检测';
			summary.textContent = on ? radio + ' · ' + (m.operator || '蜂窝网络') : (labels[m.state] || '等待联网');
			hint.textContent = m.modem === 'unavailable' ? labels.unavailable :
				(v6 && !pd ? '模组已获得 IPv6 地址，当前未获得供 LAN 使用的委派前缀。' :
				'修改 APN、IP 类型和漫游设置，请打开网络接口并编辑 WAN。');
			table.replaceChildren();
			[
				['基带', labels[m.modem] || '未知'], ['SIM 卡', sim],
				['运营商', m.operator || '—'], ['接入制式', radio],
				['信号强度', signal == null ? '—' : signal + ' / 31 CSQ'],
				['连接状态', on ? '已连接' : (labels[m.state] || '未连接')],
				['蜂窝接口', m.device || '—'], ['本次在线', on ? '%t'.format(w.uptime || 0) : '—'],
				['IPv4 / IPv6', (v4 ? '在线' : '无') + ' / ' + (v6 ? '在线' : '无')],
				['接口累计接收 / 发送', usage(m.rx) + ' / ' + usage(m.tx)]
			].forEach(pair => table.appendChild(E('div', { 'class':'tr' }, [
				E('div', { 'class':'td left', 'style':'width:40%' }, [pair[0]]),
				E('div', { 'class':'td left' }, [String(pair[1])])
			])));
			buttons.forEach((b,i) => {
				b.disabled = pending || !L.hasViewPermission() || m.modem !== 'ready' ||
					(i === 0 && on) || (i === 1 && !on && !w.pending);
			});
		}
		buttons.forEach(b => actionsBox.appendChild(b));
		update(data);
		poll.add(() => read().then(update), 5);
		return E('div', {}, [
			E('h2', {}, ['RG500L-EU · 蜂窝网络']),
			E('section', { 'class':'cbi-section' }, [summary, table, hint,
				E('a', { href:L.url('admin/network/network') }, ['编辑 WAN 接口'])]),
			actionsBox
		]);
	},
	handleSaveApply:null, handleSave:null, handleReset:null
});
