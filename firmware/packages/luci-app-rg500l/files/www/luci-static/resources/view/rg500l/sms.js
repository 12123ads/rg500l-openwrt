'use strict';
'require view';
'require rpc';
'require ui';

const capabilities = rpc.declare({ object:'rg500l.mobile', method:'capabilities', reject:true });
const inbox = rpc.declare({ object:'rg500l.mobile', method:'sms', reject:true });
const send = rpc.declare({
	object:'rg500l.mobile', method:'send', params:['number', 'text', 'confirm'], reject:true
});

function plain(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function messages(result) {
	const list = E('div');
	for (const item of result.messages) {
		const body = plain('p', item.text);
		body.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere';
		list.appendChild(E('section', { 'class':'cbi-section' }, [
			plain('strong', item.number), body
		]));
	}
	if (!result.messages.length) list.appendChild(plain('p', '没有可显示的短信。'));
	if (result.skipped) list.appendChild(plain('p', '已跳过 ' + result.skipped + ' 条不支持的短信。'));
	return list;
}

return view.extend({
	load() { return L.resolveDefault(capabilities(), {}); },
	render: function(caps) {
		const recipient = E('input', { type:'tel', autocomplete:'off', maxlength:16,
			placeholder:'收件号码', 'aria-label':'收件号码' });
		const body = E('textarea', { rows:4, maxlength:70, autocomplete:'off',
			placeholder:'短信正文，最多 70 字', 'aria-label':'短信正文', style:'width:100%' });
		const status = E('p', { role:'status' });
		const list = E('div', { 'class':'rg-inbox' });
		const read = E('button', { type:'button', 'class':'cbi-button cbi-button-action' }, ['读取收件箱']);
		const submit = E('button', { type:'button', 'class':'cbi-button cbi-button-positive' }, ['确认发送…']);
		let pending = false, expired = false;
		function busy(value) {
			pending = value;
			read.disabled = value || expired || !L.hasViewPermission() || caps.ril !== true;
			for (const node of [recipient, body, submit])
				node.disabled = read.disabled || caps.send !== true;
		}
		function clear() {
			recipient.value = body.value = status.textContent = '';
			list.replaceChildren();
		}
		document.addEventListener('poll-stop', () => {
			expired = true;
			clear();
			busy(false);
		}, { once:true });
		window.addEventListener('pagehide', clear, { once:true });
		read.onclick = async () => {
			if (pending || expired || !L.hasViewPermission()) return;
			busy(true);
			list.replaceChildren();
			status.textContent = '正在读取…';
			try {
				const result = await inbox();
				if (expired) return;
				if (!result?.ok || !Array.isArray(result.messages)) {
					status.textContent = result?.error === 'busy' ? '基带通道忙，请稍后再读。' : '当前无法读取 SIM 卡短信。';
					return;
				}
				list.replaceChildren(messages(result));
				status.textContent = '';
			} catch {
				if (!expired) status.textContent = '读取失败，请检查基带和账号权限。';
			} finally { busy(false); }
		};
		submit.onclick = () => {
			if (pending || expired || !L.hasViewPermission()) return;
			const number = recipient.value.trim(), text = body.value;
			if (!/^\+?[0-9]{3,15}$/.test(number) || !text.trim() || text.length > 70 ||
			    /[\u0000\uD800-\uDFFF]/.test(text)) {
				status.textContent = '请输入有效号码和 1 至 70 个 UCS-2 字符，不支持表情或长短信。';
				return;
			}
			const confirm = E('button', { type:'button', 'class':'btn cbi-button-positive' }, ['发送一条短信']);
			const cancel = E('button', { type:'button', 'class':'btn' }, ['取消']);
			cancel.onclick = () => ui.hideModal();
			confirm.onclick = async () => {
				if (pending || expired || !L.hasViewPermission()) return;
				busy(true);
				confirm.disabled = true;
				ui.hideModal();
				status.textContent = '正在提交…';
				try {
					const response = await send(number, text, true);
					if (expired) return;
					if (response?.ok === true) {
						body.value = '';
						status.textContent = '已提交给基带，送达状态请另行确认。';
					} else {
						status.textContent = response?.error === 'unconfirmed' ?
							'发送结果未知，请先核对，避免重复计费。' : '未提交，请检查号码、基带状态和短信权限。';
					}
				} catch {
					if (!expired) status.textContent = '结果未知，请先核对，避免重复发送。';
				} finally { busy(false); }
			};
			ui.showModal('发送确认', [
				plain('p', '将向 ' + number + ' 发送一条短信，运营商可能收费。'),
				plain('p', text), E('div', { 'class':'right' }, [cancel, confirm])
			]);
		};
		busy(false);
		return E('div', { 'class':'rg-sms' }, [
			E('h2', {}, ['SIM 卡短信']),
			E('p', { 'class':'rg-sms-state' }, [caps.ril !== true ? '未检测到兼容短信服务。' :
				(caps.send !== true ? '短信发送已关闭。' : (caps.forwarding ? '已启用指定来源转发。' : '短信发送可用，转发已关闭。'))]),
			E('p', {}, ['仅在点击后读取收件箱。支持单条文本短信，不合并分段。']),
			E('section', { 'class':'cbi-section' }, [
				E('h3', {}, ['新短信']), recipient, body, submit
			]),
			read, E('button', { type:'button', 'class':'cbi-button', click:clear }, ['清除页面内容']),
			status, list
		]);
	},
	handleSave:null, handleSaveApply:null, handleReset:null
});
