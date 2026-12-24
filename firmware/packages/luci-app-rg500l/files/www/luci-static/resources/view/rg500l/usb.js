'use strict';
'require view';
'require form';
'require rpc';
'require poll';
'require uci';

const status = rpc.declare({ object: 'rgusb', method: 'status', expect: { '': {} } });

return view.extend({
	load: function() {
		return Promise.all([ status(), uci.load('firewall').catch(() => null) ]);
	},

	render: function([ initial ]) {
		const m = new form.Map('rg_ports', _('USB 接口'));
		const s = m.section(form.NamedSection, 'usb', 'ports', _('设备模式'));
		const current = s.option(form.DummyValue, '_active', _('实际组合'));
		const link = s.option(form.DummyValue, '_link', _('主机连接'));
		const addr = s.option(form.DummyValue, '_address', _('管理地址'));
		const activeNode = E('span'), linkNode = E('span'), addrNode = E('span');
		current.renderWidget = () => activeNode;
		link.renderWidget = () => linkNode;
		addr.renderWidget = () => addrNode;

		const mode = s.option(form.ListValue, 'mode', _('USB 网络协议'),
			_('应用后主机会重新枚举 USB。建议从有线 LAN 应用；USB 连接中断后可用有线 LAN 恢复。'));
		for (const name of [ 'ecm', 'ncm', 'rndis' ])
			mode.value(name, name.toUpperCase());
		mode.default = 'ecm';
		mode.rmempty = false;

		const adb = s.option(form.Flag, 'adb', _('USB ADB'));
		adb.default = adb.enabled;
		adb.rmempty = false;

		const at = s.option(form.Flag, 'at', _('只读 AT 串口'),
			_('支持 AT、AT+CSQ 和 AT+CPIN?。'));
		at.default = at.disabled;
		at.rmempty = false;

		function update(data) {
			const parts = [];
			if (data.active) parts.push(data.active.toUpperCase());
			if (data.adb) parts.push('ADB');
			if (data.at) parts.push(_('只读 AT'));
			activeNode.textContent = parts.join(' + ') || _('未绑定');
			const state = { configured: _('已枚举'), 'not attached': _('未连接'),
				attached: _('已连接'), powered: _('已供电'), default: _('枚举中'),
				addressed: _('已分配地址'), suspended: _('已挂起') };
			const speed = { 'low-speed': '1.5 Mbit/s', 'full-speed': '12 Mbit/s',
				'high-speed': '480 Mbit/s', 'super-speed': '5 Gbit/s' };
			linkNode.textContent = [ state[data.state] || data.state || _('未知'),
				speed[data.speed] || '' ].filter(Boolean).join(' · ');
			addrNode.textContent = data.address || _('未取得');
		}

		update(initial);
		poll.add(() => status().then(update, () => {
			activeNode.textContent = linkNode.textContent = addrNode.textContent = _('读取失败');
		}));

		// Use the firewall's own UCI scope and the board's named forwarding.
		const usbWan = uci.get('firewall', 'usb_wan');
		if (usbWan?.['.type'] !== 'forwarding' || usbWan.src !== 'usb' || usbWan.dest !== 'wan')
			return m.render();

		const fw = new form.Map('firewall');
		const forwarding = fw.section(form.NamedSection, 'usb_wan', 'forwarding');
		const sharing = forwarding.option(form.Flag, 'enabled', _('USB 联网共享'),
			_('允许 USB 客户端通过蜂窝 WAN 上网。关闭后仍可用 USB 管理本机。'));
		sharing.default = sharing.enabled;
		sharing.rmempty = false;
		return Promise.all([ m.render(), fw.render() ]).then(maps => E('div', {}, maps));
	}
});
