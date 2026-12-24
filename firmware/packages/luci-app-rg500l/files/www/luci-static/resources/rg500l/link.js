'use strict';
'require baseclass';
'require rpc';

const readModem = rpc.declare({ object: 'rg500l', method: 'status', reject: true, expect: { '': {} } });
const readWAN = rpc.declare({ object: 'network.interface.wan', method: 'status', reject: true, expect: { '': {} } });
const labels = {
	starting: '正在启动', mounting: '加载基带运行环境', nvram: '读取校准参数',
	handshake: '等待基带握手', unavailable: '此版本未安装基带组件',
	services: '正在启动拨号服务', stopped: '基带服务停止', ready: '就绪',
	offline: '已断开', online: '已连接', connecting: '正在拨号',
	RG_NO_APN: '无法自动选择 APN，请在 WAN 接口中手动设置', RG_ROAMING: '已禁止数据漫游',
	RG_SIM_LOCKED: 'SIM 已锁定', RG_SIM_MISSING: '等待 SIM 就绪', RG_SIM_QUERY: 'SIM 状态查询失败，基带通信超时或未响应',
	RG_REGISTERING: '等待网络注册',
	RG_STARTING: '基带准备中', RG_BAD_APN: 'APN 格式错误', RG_BAD_FAMILY: 'IP 类型错误',
	RG_BAD_AUTH: '认证信息无效',
	RG_QUOTA_HOLD: '流量配额已阻止拨号，可在蜂窝设置中查看或豁免',
	RG_QUOTA_WAIT: '等待有效的流量计量后再拨号', RG_QUOTA_GAP: '计量不完整，请在蜂窝设置中校准或豁免本期',
	RG_FLIGHT_HOLD: '飞行模式设置已阻止蜂窝拨号', RG_POLICY_STATE: '数据准入状态未确认，请检查蜂窝设置',
	RG_BAD_LINK: '未获得可用的蜂窝地址', RG_ACTIVATION: '拨号失败，请检查 APN',
	RG_LINK_LOST: '连接中断，正在重试'
};
const methods = ['up', 'down', 'redial'];
const actions = methods.map(method =>
	rpc.declare({ object: 'rg500l', method: method, expect: { accepted: false }, reject: true }));

function command(method) {
	const index = methods.indexOf(method);
	if (index < 0) return Promise.reject(new Error('不支持的操作'));
	return actions[index]();
}

function disabled(method, m, w, pending) {
	if (pending || !L.hasViewPermission() || !methods.includes(method) ||
	    m?.modem !== 'ready' || typeof w?.up !== 'boolean') return true;
	const on = w.up && !!m.device;
	return (method === 'up' && on) || (method === 'down' && !on && !w.pending);
}

function createController(refresh) {
	let pending = false;
	return {
		busy: () => pending,
		async run(method, m, w) {
			if (disabled(method, m, w, pending)) return false;
			pending = true;
			try {
				if (await command(method) !== true) throw new Error('请检查 WAN 协议与基带状态');
				await refresh();
				return true;
			}
			finally {
				pending = false;
			}
		}
	};
}

return baseclass.extend({
	labels, command, disabled, createController,
	read() {
		return Promise.all([readModem().catch(() => null), readWAN().catch(() => null)]);
	}
});
