'use strict';
'require network';
'require form';

network.registerErrorCode('RG_RUNTIME_MISSING', '未安装基带组件，或接口不是 wan');
network.registerErrorCode('RG_STARTING', '基带初始化中');
network.registerErrorCode('RG_SIM_LOCKED', 'SIM 已锁定，未尝试输入 PIN');
network.registerErrorCode('RG_SIM_MISSING', '未检测到就绪的 SIM');
network.registerErrorCode('RG_SIM_QUERY', 'SIM 状态查询失败，基带通信超时或未响应');
network.registerErrorCode('RG_NO_APN', '获取 APN 失败，请手动设置');
network.registerErrorCode('RG_ROAMING', '已禁止数据漫游');
network.registerErrorCode('RG_BAD_APN', '请检查 APN 格式');
network.registerErrorCode('RG_BAD_AUTH', '认证方式、用户名或密码无效');
network.registerErrorCode('RG_ACTIVATION', '数据会话激活失败');
network.registerErrorCode('RG_REGISTERING', '正在搜索运营商网络');
network.registerErrorCode('RG_BAD_LINK', '未获得可用的蜂窝地址');
network.registerErrorCode('RG_LINK_LOST', '连接中断，正在重试');

return network.registerProtocol('rg500l', {
	getI18n: function() { return 'RG500L 内置 5G'; },
	getIfname: function() { return this._ubus('l3_device') || null; },
	getPackageName: function() { return 'rg500l-modem'; },
	isFloating: function() { return true; },
	isVirtual: function() { return true; },
	getDevices: function() { return null; },
	containsDevice: function(ifname) { return network.getIfnameOf(ifname) === this.getIfname(); },
	renderFormOptions: function(s) {
		let o = s.taboption('general', form.Value, 'apn', 'APN', '留空时根据 SIM 卡自动选择。');
		o.placeholder = '自动';
		o.validate = function(section, value) {
			return !value || (value.length <= 100 && value.split('.').every(
				part => /^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$/.test(part)
			)) || '请填写有效的 APN';
		};
		o = s.taboption('general', form.ListValue, 'auth', '认证方式');
		o.value('0', '无认证');
		o.value('1', 'PAP');
		o.value('2', 'CHAP');
		o.value('3', 'PAP / CHAP');
		o.default = '0';
		o = s.taboption('general', form.Value, 'username', '用户名');
		o.depends('auth', '1');
		o.depends('auth', '2');
		o.depends('auth', '3');
		o.validate = function(section, value) {
			return !value || new TextEncoder().encode(value).length <= 128 || '最多 128 字节（UTF-8）';
		};
		o = s.taboption('general', form.Value, 'password', '密码');
		o.password = true;
		o.validate = function(section, value) {
			return !value || new TextEncoder().encode(value).length <= 128 || '最多 128 字节（UTF-8）';
		};
		o.depends('auth', '1');
		o.depends('auth', '2');
		o.depends('auth', '3');
		o = s.taboption('general', form.ListValue, 'iptype', 'IP 类型');
		o.value('3', 'IPv4 + IPv6');
		o.value('1', 'IPv4');
		o.value('2', 'IPv6');
		o.default = '3';
		o = s.taboption('general', form.Flag, 'roaming', '允许数据漫游', '漫游可能产生额外费用。');
		o.default = '0';
		o = s.taboption('advanced', form.Value, 'mtu', 'MTU');
		o.datatype = 'range(1280,1500)';
		o.placeholder = '1400';
	}
});
