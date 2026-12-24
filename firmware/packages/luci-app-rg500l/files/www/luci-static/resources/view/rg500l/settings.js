'use strict';
'require view';
'require form';
'require rpc';
'require ui';

// Mirrors rg500l.mobile: forwarding needs send enabled, forward enabled and
// two different international (+) numbers. Everything else stays optional.
const phone = /^\+[0-9]{3,15}$/;
const bytes = /^(0|[1-9][0-9]{0,29})$/;
const readQuota = rpc.declare({ object:'rgstats', method:'quota', expect:{ '':{} }, reject:true });
const calibrate = rpc.declare({ object:'rgstats', method:'quota_calibrate', params:['mode','period','revision','used','confirm'], reject:true });
const resume = rpc.declare({ object:'rgstats', method:'quota_resume', params:['mode','period','revision','confirm'], reject:true });
const retry = rpc.declare({ object:'rgstats', method:'quota_retry', params:['mode','period','revision','confirm'], reject:true });
const errors = {
	waiting:'等待下一次流量采样', meter:'没有近期流量采样', state:'配额账本损坏，请检查或从可信备份恢复',
	storage:'配额状态写入失败', config:'配额配置无效', clock:'等待设备校时',
	stale:'配额状态已变化，请刷新后确认', busy:'另一项配额操作正在执行',
	disabled:'配额已关闭', invalid:'用量须为 0 或最多 30 位的正整数字节数',
	confirm:'操作需要确认', rpc:'配额服务读取失败'
};
const network = {
	open:'数据策略允许拨号', armed:'WAN 已手动停用，数据策略将阻止拨号', paused:'蜂窝 WAN 已暂停',
	pending_config:'配置已变化，等待重新核对后恢复 WAN',
	pending_meter:'保持 WAN 停用，等待新样本核对额度',
	checkpoint:'计量服务已保存最后的采样',
	external:'WAN 原已不可用，数据策略未接管', unknown_owner:'无法确认停用归属，保留 WAN 原状态',
	pending:'等待 netifd 确认暂停',
	pause_failed:'暂停失败，蜂窝 WAN 可能仍在线', drain_failed:'WAN 未按时断开',
	release_failed:'恢复 WAN 可用性失败', other_proto:'WAN 当前未使用 RG500L 协议',
	unavailable:'无法确认 WAN 状态'
};
const notices = { reserved:'已保留发送编号，等待核对', queued:'已排队', sending:'正在提交',
	done:'基带已接受', failed:'发送失败', unknown:'结果未知，不再提交', cancelled:'已取消', rejected:'未能提交' };

function quotaSection(m, initial) {
	const s = m.section(form.NamedSection, 'quota', 'quota', _('流量配额'));
	s.addremove = false;
	const enabled = s.option(form.Flag, 'enabled', _('启用配额'),
		_('按蜂窝 WAN 收发字节估算用量，约每 30 秒采样一次。有用量变化时约每 15 分钟保存，正常停服务会保存最后一个样本。异常断电可能漏计检查点后的流量。'));
	enabled.default = enabled.disabled;
	enabled.rmempty = false;

	function field(kind, name, title, description, dep) {
		const o = s.option(kind, name, _(title), description ? _(description) : null);
		o.depends(dep || { enabled:'1' });
		o.retain = true;
		o.rmempty = false;
		return o;
	}
	const mode = field(form.ListValue, 'mode', '计费方式');
	mode.value('monthly', _('每月按账期重置'));
	mode.value('once', _('一次性，从首次启用起累计'));
	mode.default = 'monthly';
	const limit = field(form.Value, 'bytes', '额度（字节）', '1 GB = 1,000,000,000 字节。');
	limit.placeholder = '20000000000';
	limit.validate = (sid, v) => bytes.test(v) && v !== '0' || _('请输入最多 30 位的正整数字节数');
	const warn = field(form.Value, 'warn_bytes', '提醒阈值（已用字节）', '填 0 关闭阈值提醒。');
	warn.default = '0';
	warn.validate = function(sid, v) {
		const cap = limit.formvalue(sid) || '';
		return bytes.test(v) && (v.length < cap.length || (v.length === cap.length && v <= cap)) ||
			_('请输入不大于额度的非负整数字节数');
	};
	const pause = field(form.Flag, 'pause', '达到额度时暂停蜂窝 WAN',
		'计量不完整也会暂停蜂窝数据，可校准用量或豁免本期。LAN 和 USB 管理仍可用。');
	pause.default = pause.disabled;
	const alert = field(form.Flag, 'alert', '短信提醒', '需要允许发送短信。阈值和额度在每个账期各最多提交一次，可能产生短信费用。');
	alert.default = alert.disabled;
	const whenAlert = { enabled:'1', alert:'1' };
	const number = field(form.Value, 'alert_number', '提醒号码', null, whenAlert);
	number.validate = (sid, v) => phone.test(v) || _('须为带 + 的国际号码，3 到 15 位数字');
	const lang = field(form.ListValue, 'alert_lang', '短信语言', null, whenAlert);
	lang.value('zh', _('中文')); lang.value('en', _('英语')); lang.default = 'zh';

	const panel = s.option(form.DummyValue, '_quota', _('当前配额'));
	let data = initial || {}, busy = false;
	const summary = E('div', { style:'overflow-wrap:anywhere' }), detail = E('div'), message = E('div', { role:'status' });
	function button(label, fn) {
		return E('button', { type:'button', 'class':'cbi-button', click:fn }, _(label));
	}
	async function refresh() {
		try { data = await readQuota(); } catch { data = { error:'rpc' }; }
		update();
	}
	function confirmAction(kind) {
		const target = { mode:data.mode, period:data.period, revision:data.revision };
		const input = E('input', { type:'text', inputmode:'numeric', 'aria-label':_('校准后的已用字节'), value:data.used || '0' });
		const titles = { calibrate:'校准配额已用量', resume:'豁免本期暂停', retry:'重试 WAN 策略' };
		const prompts = { calibrate:'输入当前已用字节数。校准只改配额，并重新启用本期暂停条件，历史统计仍保留。',
			resume:target.mode === 'once' ? '豁免本次一次性额度，直到下次校准。手动停用的 WAN 保持停用。' :
				'本账期内即使达到额度也允许蜂窝数据。手动停用的 WAN 保持停用。',
			retry:'再次尝试生效的配额策略，只操作本机蜂窝 WAN。' };
		const validation = E('p', { role:'status' });
		const accept = button('确认', async () => {
			if (kind === 'calibrate' && !bytes.test(input.value)) { validation.textContent = errors.invalid; return; }
			if (busy) return;
			ui.hideModal(); busy = true; update(); message.textContent = '';
			try {
				const r = kind === 'calibrate' ? await calibrate(target.mode, target.period, target.revision, input.value, true) :
					await (kind === 'resume' ? resume : retry)(target.mode, target.period, target.revision, true);
				if (!r?.ok) message.textContent = errors[r?.error] || network[r?.network] || _('操作未完成');
			} catch { message.textContent = errors.rpc; }
			finally { busy = false; await refresh(); }
		});
		ui.showModal(_(titles[kind]), [
			E('p', {}, _(prompts[kind])), ...(kind === 'calibrate' ? [input] : []), validation,
			E('div', { 'class':'right' }, [button('取消', () => ui.hideModal()), ' ', accept])
		]);
	}
	const adjust = button('校准', () => confirmAction('calibrate'));
	const exempt = button('本期豁免', () => confirmAction('resume'));
	const again = button('重试', () => confirmAction('retry'));
	function update() {
		const facts = [];
		if (data.error) facts.push(errors[data.error] || _('读取失败'));
		if (data.clock === 'backward') facts.push(_('设备日期回拨，沿用上次账期'));
		if (data.clock === 'unset') facts.push(_('设备尚未校时'));
		if (data.gap === 'counter') facts.push(_('统计已回退，保留了配额检查点并从新基准续计，可能漏计'));
		if (data.gap === 'reboot') facts.push(_('异常重启，可能漏计最近一次检查点后的流量'));
		if (data.gap && data.gap !== 'none' && data.quota_gate === 'hold')
			facts.push(_('暂停原因是计量不完整，可校准用量或豁免本期'));
		if (data.enabled && data.exempt) facts.push(_('本期已豁免暂停'));
		if (data.flight_mode === 1) facts.push(_('飞行模式设置已阻止拨号'));
		if (data.network && network[data.network] && (data.enabled || data.network !== 'open')) facts.push(network[data.network]);
		if (data.alert && data.send_allowed === false) facts.push(_('发送短信开关已关闭'));
		for (const [key, label] of [['warn_event','阈值短信'],['limit_event','额度短信']]) {
			const n = data[key], last = n?.receipts?.[n.last];
			if (!n || !last) continue;
			const error = { busy:'服务忙', full:'发送记录已满', state:'发送账本异常', save_failed:'发送账本写入失败',
				stale_generation:'发送代次已失效', conflict:'发送编号冲突', disabled:'发送开关已关闭', invalid:'请求无效',
				not_found:'找不到原提交记录', transport:'服务未返回结果', invalid_reply:'服务返回无效',
				missing_history:'旧账本缺少该账期的提醒记录，已跳过补发' };
			const results = last.reply?.results, count = last.reply?.parts;
			const parts = Array.isArray(results) ? results.filter(v => v === 'accepted').length : 0;
			const confirmed = n.status !== 'done' || (last.reply?.status === 'done' && Number.isInteger(count) &&
				count > 0 && parts === count && results?.length === count);
			facts.push([_(label), notices[confirmed ? n.status : 'unknown'], error[confirmed ? last.reply?.error : 'invalid_reply'],
				confirmed && parts ? _('基带已接受 ') + parts + '/' + count : '',
				new Date(last.at * 1000).toLocaleString()].filter(Boolean).join(' · '));
		}
		if (data.used != null) {
			const format = v => String(v).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
			const period = data.mode === 'once' ? _('一次性') : data.period + _(' 起');
			const remaining = data.remaining == null ? _('剩余量未知') : _('剩余 ') + format(data.remaining) + ' B';
			const used = (data.remaining == null ? _('已记录 ') : _('已用 ')) + format(data.used) + ' B';
			summary.textContent = [period, used, remaining,
				data.over ? _('已达到额度') : data.warning ? _('已达到提醒阈值') : ''].filter(Boolean).join(' · ');
		} else summary.textContent = data.error ? '' : data.enabled ? _('等待计量') : _('已关闭');
		detail.textContent = facts.join(' · ');
		const write = L.hasViewPermission() && !busy && !data.error && !!data.period;
		adjust.hidden = !(data.enabled && data.used != null);
		exempt.hidden = !(data.enabled && data.quota_gate === 'hold' && !data.exempt);
		again.hidden = !['pause_failed','release_failed'].includes(data.network);
		adjust.disabled = again.disabled = !write;
		exempt.disabled = !write && !(L.hasViewPermission() && !busy && data.error === 'meter' && data.period);
	}
	update();
	panel.renderWidget = () => E('div', {}, [summary, detail,
		E('div', {}, [button('刷新', refresh), ' ', adjust, ' ', exempt, ' ', again]), message]);
}

return view.extend({
	load: function() { return readQuota().catch(() => ({ error:'rpc' })); },
	render: function(initial) {
		const m = new form.Map('rg500l', _('蜂窝设置'),
			_('短信发送与射频的缺省状态由本页控制。自动转发只处理启用后收到的匹配来源号码的新短信。'));

		const s = m.section(form.NamedSection, 'mobile', 'mobile', _('短信与射频'));
		s.addremove = false;

		const send = s.option(form.Flag, 'send', _('允许发送短信'),
			_('关闭后网页、自动转发和配额提醒都会停止提交新短信。'));
		send.default = send.enabled;
		send.rmempty = false;

		const rf = s.option(form.Flag, 'rf', _('允许射频写入'),
			_('关闭后锁定频段和锁定小区不可用。'));
		rf.default = rf.enabled;
		rf.rmempty = false;

		const forward = s.option(form.Flag, 'forward', _('自动转发收到的短信'),
			_('只转发来源号码与下方一致的新短信。需要允许发送短信。'));
		forward.default = forward.disabled;
		forward.rmempty = false;
		forward.depends('send', '1');

		function international(option) {
			option.placeholder = '+8613800000000';
			option.rmempty = false;
			option.optional = false;
			option.depends({ send: '1', forward: '1' });
		}

		const from = s.option(form.Value, 'from', _('来源号码'),
			_('只转发这个号码发来的短信。'));
		international(from);

		const to = s.option(form.Value, 'to', _('转发到'),
			_('转发目标号码。'));
		international(to);

		from.validate = function(section_id, value) {
			if (!phone.test(value))
				return _('须为带 + 的国际号码，3 到 15 位数字');
			if (value === to.formvalue(section_id))
				return _('来源号码与转发目标不能相同');
			return true;
		};

		to.validate = function(section_id, value) {
			if (!phone.test(value))
				return _('须为带 + 的国际号码，3 到 15 位数字');
			if (value === from.formvalue(section_id))
				return _('来源号码与转发目标不能相同');
			return true;
		};

		const stats = m.section(form.NamedSection, 'stats', 'stats', _('流量统计'));
		stats.addremove = false;

		const billing = stats.option(form.Value, 'billing_day', _('每月账期起始日'),
			_('1 到 31。短月按当月最后一天起算；累计量不随账期清零。'));
		billing.datatype = 'range(1,31)';
		billing.default = '1';
		billing.rmempty = false;

		quotaSection(m, initial);
		return m.render();
	}
});
