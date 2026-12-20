'use strict';
'require baseclass';
'require rg500l.link as link';

return baseclass.extend({
	title: _('蜂窝网络'),

	load: link.read,

	render: function(data) {
		const [modem, wan] = data;
		if (!modem) return null;
		const connected = wan?.up === true && !!modem.device;
		const table = E('table', { 'class': 'table' });
		const signal = /^(?:[0-9]|[12][0-9]|3[01])$/.test(modem.csq) ? modem.csq + ' / 31' : '—';
		const technology = { '7': '4G LTE', '11': '5G NR', '13': '5G NSA' }[modem.rat];
		const status = connected ? link.labels.online :
			(modem.modem === 'ready' ? link.labels[modem.state === 'online' ? 'offline' : modem.state]
				: link.labels[modem.modem]);
		for (const [name, value] of [
			[_('连接状态'), status], [_('运营商'), modem.operator], [_('接入制式'), technology],
			[_('信号强度 (CSQ)'), signal], [_('蜂窝接口'), modem.device],
			[_('本次在线'), connected && Number.isFinite(wan.uptime) ? '%t'.format(wan.uptime) : null]
		]) {
			const cell = E('td', { 'class': 'td left' });
			cell.textContent = value || '—';
			table.appendChild(E('tr', { 'class': 'tr' }, [
				E('td', { 'class': 'td left', 'style': 'width:33%' }, [name]), cell
			]));
		}
		return E('div', { 'class': 'rg500l-summary' }, [
			table, E('a', { href: L.url('admin/network/rg500l') }, [_('查看蜂窝网络详情')])
		]);
	}
});
