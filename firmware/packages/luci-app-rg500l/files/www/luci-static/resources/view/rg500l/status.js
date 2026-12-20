'use strict';
'require view';
'require rg500l.link as link';
'require rg500l.metrics as metrics';
'require poll';
'require ui';

const labels = link.labels;
const methods = ['up', 'down', 'redial'];

function usage(value) {
	let bytes = Number(value) || 0;
	const units = ['B','KiB','MiB','GiB','TiB'];
	let i = 0;
	while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
	return bytes.toFixed(i > 0 ? 1 : 0) + ' ' + units[i];
}

return view.extend({
	load: link.read,
	render: function(data) {
		const summary = E('h3');
		const table = E('div', { 'class':'table' });
		const actionsBox = E('div', { 'class':'cbi-page-actions' });
		const hint = E('p');
		let current = data, generation = 0;
		const controller = link.createController(refresh);
		function refresh() {
			const id = ++generation;
			return link.read().then(result => {
				if (id === generation) update(result);
			});
		}
		function syncButtons() {
			buttons.forEach((b, i) => {
				b.disabled = link.disabled(methods[i], ...current, controller.busy());
			});
		}
		const buttons = ['连接','断开','重新拨号'].map((name, i) => E('button', {
			'class':'cbi-button ' + ['cbi-button-positive','cbi-button-negative','cbi-button-action'][i],
			'type':'button',
			'click': ui.createHandlerFn(this, function() {
				generation++;
				const request = controller.run(methods[i], ...current);
				syncButtons();
				return request.catch(function(err) {
					ui.addNotification(null, E('p', {}, [err.message]), 'error');
				}).finally(syncButtons);
			})
		}, [name]));
		function update(result) {
			current = result;
			const m = result[0] || {}, w = result[1] || {};
			const on = !!w.up && !!m.device;
			const v4 = (w['ipv4-address'] || []).length > 0;
			const v6 = (w['ipv6-address'] || []).some(a => a.address && !/^fe[89ab][0-9a-f]:/i.test(a.address)) ||
				(on && w.l3_device === m.device && Array.isArray(m.ipv6) && m.ipv6.length > 0);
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
			syncButtons();
		}
		buttons.forEach(b => actionsBox.appendChild(b));
		update(data);
		poll.add(() => controller.busy() ? Promise.resolve() : refresh(), 5);
		return E('div', {}, [
			E('h2', {}, ['RG500L-EU · 蜂窝网络']),
			E('section', { 'class':'cbi-section' }, [summary, table, hint,
				E('a', { href:L.url('admin/network/network') }, ['编辑 WAN 接口'])]),
			actionsBox, metrics.render()
		]);
	},
	handleSaveApply:null, handleSave:null, handleReset:null
});
