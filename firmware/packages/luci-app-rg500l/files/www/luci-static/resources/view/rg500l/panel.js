'use strict';
'require view';
'require form';
'require rpc';
'require poll';

const getLEDs = rpc.declare({ object: 'luci', method: 'getLEDs', expect: { '': {} } });
const lamps = { sim:'SIM', voice:'语音', wifi_mesh:'Wi-Fi Mesh', net_mode:'网络模式' };
const validTime = /^(?:[01]\d|2[0-3]):[0-5]\d$/;

return view.extend({
	load: function() { return getLEDs(); },
	render: function(leds) {
		const m = new form.Map('rg_panel', _('面板按键与指示灯'));
		const buttons = m.section(form.NamedSection, 'buttons', 'buttons', _('按键动作'),
			_('松开时执行一次。按住满 5 秒为长按。'));
		for (const [key, title] of [ ['reset', 'RESET'], ['wps', 'WPS'] ]) {
			for (const [gesture, name] of [ ['short', '短按'], ['long', '长按'] ]) {
				const o = buttons.option(form.ListValue, key + '_' + gesture, title + ' ' + name);
				o.value('none', _('仅记录按键')); o.value('wan_up', _('连接蜂窝数据'));
				o.value('wan_down', _('断开蜂窝数据')); o.value('reboot', _('重启本机'));
				o.default = 'none'; o.rmempty = false;
			}
		}
		const readings = {};
		for (const [id, name] of Object.entries(lamps)) {
			const s = m.section(form.NamedSection, id, 'lamp', name + ' 指示灯');
			const actual = s.option(form.DummyValue, '_actual', _('驱动读回'));
			const span = readings[id] = E('span');
			actual.renderWidget = () => span;
			const mode = s.option(form.ListValue, 'mode', _('控制方式'),
				_('已绑定系统触发器时由该触发器控制。恢复系统管理会还原接管前的二值亮度。'));
			mode.value('native', _('由系统管理')); mode.value('on', _('常亮'));
			mode.value('off', _('熄灭')); mode.value('schedule', _('每日定时'));
			mode.default = 'native'; mode.rmempty = false;
			mode.readonly = leds['5g_evb_' + id]?.max_brightness !== 1;
			const a = s.option(form.Value, 'start', _('亮灯时间'));
			const b = s.option(form.Value, 'end', _('熄灯时间'), _('使用本机时间，可跨午夜。'));
			for (const field of [a, b]) {
				field.depends('mode', 'schedule'); field.rmempty = false;
				field.validate = (section, value) => validTime.test(value) || _('请输入 HH:MM 格式的时间');
			}
			a.default = '08:00'; b.default = '22:00';
			b.validate = (section, value) => validTime.test(value)
				? (a.formvalue(section) !== value || _('亮灯和熄灯时间须不同')) : _('请输入 HH:MM 格式的时间');
		}
		const update = state => {
			for (const [id, node] of Object.entries(readings)) {
				const led = state['5g_evb_' + id];
				node.textContent = !led ? _('未注册') : led.active_trigger !== 'none'
					? _('系统触发器') + ' · ' + led.active_trigger
					: led.brightness === 1 ? _('亮') : led.brightness === 0 ? _('灭') : _('未知');
			}
		};
		update(leds);
		poll.add(() => getLEDs().then(update));
		return m.render();
	}
});
