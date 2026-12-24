'use strict';
'require view';
'require form';
'require rpc';
'require uci';

const lanStatus = rpc.declare({ object: 'network.interface.lan', method: 'status', expect: { '': {} } });

return view.extend({
	load: function() {
		return Promise.all([ uci.load('librespeed-go'), lanStatus() ]);
	},

	render: function([ config, lan ]) {
		const address = lan['ipv4-address']?.[0]?.address;
		const m = new form.Map('librespeed-go', _('有线 LAN 测速'),
			_('测量浏览器与本机 LAN 之间的延迟、下载和上传。请从有线 LAN 打开测速页。'));
		const s = m.section(form.NamedSection, 'config', 'librespeed-go');
		const enable = s.option(form.Flag, 'enabled', _('启用 LAN 测速服务'));
		enable.default = enable.disabled;
		enable.rmempty = false;
		enable.validate = (section, value) => value !== '1' || address ? true : _('有线 LAN 暂无 IPv4 地址');
		enable.write = function(section, value) {
			if (value === '1') uci.set('librespeed-go', section, 'bind_address', address);
			return form.Flag.prototype.write.call(this, section, value);
		};

		const saved = key => uci.get('librespeed-go', 'config', key);
		if (address && saved('enabled') === '1' && saved('bind_address') === address) {
			const protocol = saved('enable_tls') === '1' ? 'https' : 'http';
			const base = saved('url_base') || '/';
			const url = new URL(protocol + '://' + address);
			url.port = saved('listen_port') || '8989';
			url.pathname = base;
			const page = s.option(form.DummyValue, '_page', _('浏览器测速'));
			page.renderWidget = () => E('a', { href: url.href, target: '_blank', rel: 'noopener' }, _('打开 LAN 测速页'));
		}
		return m.render();
	}
});
