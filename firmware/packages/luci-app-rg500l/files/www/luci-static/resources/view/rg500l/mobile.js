'use strict';
'require view';
'require rpc';
'require ui';

const call = (method, params = []) => rpc.declare({ object:'rg500l.mobile', method, params, reject:true });
const capabilities = call('capabilities');
const detail = call('detail');
const query = call('query', ['name']);
const diagnostics = call('diagnostics');
const lock = call('lock', ['rat','band','arfcn','pci','confirm']);

function text(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function cells(data) {
	if (!Array.isArray(data) || !data.length) return text('p', '未取得小区数据。');
	const table = E('table', { 'class':'table' }, [
		E('tr', { 'class':'tr table-titles' },
			['制式','频段','ARFCN','PCI','RSRP (dBm)','RSRQ (dB)','SINR (dB)'].map(label => text('th', label)))
	]);
	for (const cell of data) {
		const row = E('tr', { 'class':'tr' });
		for (const k of ['rat','band','arfcn','pci','rsrp','rsrq','sinr'])
			row.appendChild(text('td', cell[k] ?? '—'));
		table.appendChild(row);
	}
	return E('div', { style:'overflow-x:auto' }, [table]);
}

function choice(name, entries) {
	return E('select', { 'aria-label':name }, entries.map(([key, value]) => E('option', { value:key }, [value])));
}

function frequency(rat, mode, band, arfcn, pci) {
	const nr = rat === 'NR';
	const valid = (value, min, max) => /^(0|[1-9][0-9]*)$/.test(value) && +value >= min && +value <= max;
	if (mode === 'auto') return [rat, 0, -1, -1];
	if (mode === 'clear') return [rat, 0, 0, 0];
	if (!valid(band, 1, nr ? 1024 : 256)) return null;
	if (mode === 'band') return [rat, +band, -1, -1];
	if (!valid(arfcn, 1, nr ? 3279165 : 262143) || !valid(pci, 0, nr ? 1007 : 503)) return null;
	return [rat, +band, +arfcn, +pci];
}

return view.extend({
	load() { return L.resolveDefault(capabilities(), {}); },
	render(caps) {
		const output = E('div', { role:'status' });
		const radio = E('div', { 'class':'rg-cells' }, ['点击查询当前小区和信号。']);
		const commands = choice('查询项', [['csq','AT+CSQ · 信号'], ['rat','AT+COPS? · 制式'], ['sim','AT+CPIN? · SIM 状态']]);
		const root = E('div', { 'class':'rg-mobile' });
		let busy = false, expired = false;
		document.addEventListener('poll-stop', () => {
			expired = true;
			root.replaceChildren(text('p','会话已暂停，请重新登录。'));
		}, { once:true });
		async function run(request, display, write) {
			if (expired || busy || (write && !L.hasViewPermission())) return;
			busy = true;
			const buttons = root.querySelectorAll('button:enabled');
			buttons.forEach(b => b.disabled = true);
			output.textContent = '正在查询基带…';
			try {
				const data = await request();
				if (expired) return;
				if (!data?.ok) {
					output.textContent = ({
						busy:'通道忙，请稍后再试。', unavailable:'基带或数据暂不可用。',
						invalid:'参数无效，请核对输入。', disabled:'该功能已关闭。',
						unconfirmed:'基带未确认，请先核对现有状态。', unsupported:'当前运行集不支持此操作。'
					})[data?.error] || '未取得有效结果。';
				} else output.textContent = display(data);
			} catch {
				if (!expired) output.textContent = write ? '操作结果未知，请先核对，勿重复提交。' : '请求失败，请检查基带和访问权限。';
			} finally {
				busy = false;
				if (!expired) buttons.forEach(b => b.disabled = false);
			}
		}
		function button(title, click, enabled = true) {
			const b = E('button', { type:'button', 'class':'cbi-button cbi-button-action', click }, [title]);
			b.disabled = !enabled;
			return b;
		}
		root.appendChild(text('h2', '蜂窝诊断'));
		root.appendChild(output);
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','小区与信号'), radio,
			button('查询小区', () => {
				radio.replaceChildren();
				run(detail, data => { radio.replaceChildren(cells(data.cells)); return '小区信息已刷新。'; });
			})
		]));
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','只读 AT 查询'), commands,
			button('查询', () => {
				const item = commands.value;
				run(() => query(item), data => item === 'rat' ?
					({'7':'4G LTE','11':'5G NR','13':'5G NSA'})[data.value] || '未知制式' :
					item === 'csq' ? 'CSQ ' + data.value + ' / 31' : 'SIM ' + data.value);
			}),
			button('读取基带日志摘要', () => run(diagnostics,
				d => '记录 ' + d.records + '，错误 ' + d.errors + '，超时 ' + d.timeouts, true),
				caps.log === true && !!L.hasViewPermission())
		]));
		const rat = choice('制式', [['NR','5G NR'],['LTE','4G LTE']]);
		const mode = choice('操作', [['band','锁定频段'],['cell','锁定小区'],['auto','恢复支持的频段'],['clear','解除小区锁定']]);
		const field = label => E('input', { type:'number', 'aria-label':label, placeholder:label, style:'width:8em' });
		const band = field('频段号'), arfcn = field('ARFCN'), pci = field('PCI');
		const available = caps.ril === true && caps.rf === true && !!L.hasViewPermission();
		function update() {
			band.disabled = !available || !['band','cell'].includes(mode.value);
			arfcn.disabled = pci.disabled = !available || mode.value !== 'cell';
		}
		mode.onchange = update;
		update();
		const apply = button('检查设置…', () => {
			const params = frequency(rat.value, mode.value, band.value, arfcn.value, pci.value);
			if (!params) { output.textContent = '请检查频段、频点和 PCI 范围。'; return; }
			const description = [rat.value, mode.selectedOptions[0].textContent];
			if (params[1]) description.push('频段 ' + params[1]);
			if (mode.value === 'cell') description.push('ARFCN ' + params[2], 'PCI ' + params[3]);
			ui.showModal('确认更改蜂窝接入', [
				text('p', description.join(' · ')), text('p','此操作可能导致掉线。请保留 USB 管理连接。'),
				button('取消', () => ui.hideModal()),
				button('应用一次', () => {
					ui.hideModal();
					run(() => lock(...params, true), () => '基带已接受请求，请重新查询小区核对实际接入。', true);
				})
			]);
		}, available);
		root.appendChild(E('section', { 'class':'cbi-section' }, [
			text('h3','频段与小区'), text('p', available ? '锁小区按频点和 PCI 生效。' : '射频写入未启用、运行集不匹配或当前账号只读。'),
			E('div', { style:'display:flex;gap:.6rem;flex-wrap:wrap' }, [rat, mode, band, arfcn, pci, apply])
		]));
		return root;
	},
	handleSave:null, handleSaveApply:null, handleReset:null
});
