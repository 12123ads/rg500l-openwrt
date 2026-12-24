'use strict';
'require view';
'require rpc';

const readSlots = rpc.declare({ object: 'rgslots', method: 'status', expect: { '': {} } });
const readModule = rpc.declare({ object: 'rgmodule', method: 'info', expect: { '': {} } });
const readIdentifier = rpc.declare({ object: 'rgmodule', method: 'imei', expect: { '': {} } });
const access = rpc.declare({ object: 'session', method: 'access', params: ['scope', 'object', 'function'], expect: { access: false } });
const errors = {
	ram: '当前为内存试用环境，未读取闪存。',
	busy: '维护工具正在使用启动记录，稍后可刷新。',
	board: '无法核对板型。', model: '系统版本标记不一致。',
	layout: '启动槽、根卷或分区权限与 AB256 布局不符。',
	conflict: '启动记录副本不一致。请保持供电，保留原始记录。',
	ecc: '启动控制区报告介质异常，请暂停维护。',
	read: '启动控制区读取不完整。', state: '启动状态与控制记录不一致。'
};
const states = { confirmed: '已确认', pending: '限时试启动', recovery: '回退恢复' };
const phases = {
	prepared: '已准备', writing: '正在写入对端', pending: '等待试启动确认',
	confirmed: '已确认，等待同步', 'await-return': '等待下载返回验收',
	syncing: '正在同步', complete: '事务已结束', failed: '事务失败'
};

function releaseStatus(d, bytes) {
	const receipt = d.evidence === 'receipt' && d.matched_pairs === null;
	const legacy = d.evidence === undefined && Number.isInteger(d.matched_pairs) &&
		d.matched_pairs >= 0 && d.matched_pairs <= 16;
	if (!Number.isSafeInteger(d.serial) || d.serial < 8 || typeof d.batch !== 'string' ||
	    !/^[0-9a-f]{32}$/.test(d.batch) || d.trust !== 'verified' || d.pair !== null ||
	    (!receipt && !legacy) ||
	    typeof d.phase !== 'string' || !Object.hasOwn(phases, d.phase) ||
	    !['', 'failed', 'incomplete'].includes(d.reason))
		return null;

	const i = d.active === 'a' ? 0 : 4, peer = 4 - i;
	if (bytes[i] !== 15 || bytes[peer] !== 14 || bytes[1] > 6 || bytes[5] > 6 ||
	    bytes[3] || bytes[7] || bytes[2] > 1 || bytes[6] > 1 ||
	    bytes[i+2] !== (d.state === 'pending' ? 0 : 1))
		return null;

	const repair = bytes[peer+1] >= 4 || !bytes[peer+2];
	let detail = '双槽启动与同步事务尚未完成。';
	if (d.phase === 'failed' || d.reason === 'failed')
		detail = '维护失败，设备未提供具体原因。请保留现场并检查维护日志。';
	else if (d.reason === 'incomplete')
		detail = receipt ? '启动或同步回执核验不完整。' : '分区或启动回执核验不完整。';
	else if (d.phase === 'complete' && d.state === 'confirmed' && !repair && (receipt || d.matched_pairs === 16))
		detail = '双槽启动与同步事务已完成。';

	return E('section', { class: 'cbi-section', style: 'overflow-wrap:anywhere' }, [
		E('h3', {}, ['发行序号 ' + d.serial + ' · ' + phases[d.phase]]),
		E('p', {}, ['批次 ' + d.batch]),
		E('strong', {}, [receipt ? '发行清单签名已验证。仅依据事务回执，未回读设备分区镜像。' :
			'旧版报告匹配 ' + d.matched_pairs + '/16 对']),
		E('p', {}, [detail + (repair ? ' 对端待修复。' : '')])
	]);
}

const layout = 'ae906066bc0a30388f5c4af065c2485829647cb7643a0f29053ce5e949253711';
const expected = [
	['rootfs.ubi', 'rootfs', 268435456, [29, 325058560], [42, 734003200]],
	['root_ro.sig', 'rootfs_sig', 1048576, [28, 324009984], [41, 732954624]],
	['boot-verified.img', 'boot', 33554432, [27, 290455552], [40, 699400192]]
];

function regions(data, slot) {
	const m = data.pair;
	if (data.trust !== 'verified' || !m || m.format !== 'rg500l-offline-pair-v1' ||
	    m.model !== 7 || m.online !== false || m.board !== 'cyber,rg500l-eu-aa' ||
	    m.target !== 'mediatek/mt6890' || m.layout !== layout || !m.slots ||
	    !m.slots.a || !m.slots.b || !m.slots.a.policy || !m.slots.b.policy)
		return null;
	const a = m.slots.a.policy, b = m.slots.b.policy;
	if (a.action !== 'resident' || a.automatic_confirm !== false || a.fallback !== 'original-b' ||
	    JSON.stringify(a.writable) !== '[3,29]' || b.action !== 'peer-trial' ||
	    b.confirmable !== false || b.fallback !== 'a' || b.timeout_s !== 300 ||
	    b.attempt !== '0e0001000f060000' || b.expired !== '0f0101000e060000' ||
	    JSON.stringify(b.writable) !== '[42]')
		return null;
	for (const key of ['a', 'b']) {
		const r = m.slots[key].regions;
		if (!Array.isArray(r) || r.length !== expected.length || !r.every((v, i) => {
			const [name, label, capacity, first, second] = expected[i];
			const [mtd, offset] = key === 'a' ? first : second;
			return v && v.name === name && v.label === label + '_' + key &&
				v.mtd === mtd && v.offset === offset && v.capacity === capacity &&
				Number.isSafeInteger(v.length) && v.length > 0 && v.length <= capacity &&
				(i !== 1 || v.length === 3680) && /^[0-9a-f]{64}$/.test(v.sha256);
		}))
			return null;
	}
	return m.slots[slot].regions;
}

async function verifyFiles(files, records, report) {
	if (files.length !== records.length || new Set(files.map(f => f.name)).size !== records.length)
		throw new Error('请选择同一套的三个文件，不能重名。');
	const list = records.map(r => {
		const file = files.find(f => f.name === r.name);
		if (!file || file.size !== r.length) {
			report(r.name, file ? '大小不符' : '缺少文件');
			throw new Error(r.name + ' 与清单不符。');
		}
		return file;
	});
	let good = true;
	for (let i = 0; i < list.length; i++) {
		const file = list[i];
		report(file.name, '正在计算…');
		const bytes = await file.arrayBuffer();
		const digest = new Uint8Array(await window.crypto.subtle.digest('SHA-256', bytes));
		const hex = Array.from(digest, v => v.toString(16).padStart(2, '0')).join('');
		const match = hex === records[i].sha256;
		report(file.name, match ? '一致' : '摘要不符');
		good = good && match;
	}
	return good;
}

function checker(data) {
	const target = data.active === 'a' ? 'b' : 'a';
	const records = regions(data, target);
	const title = E('h3', {}, ['核对 ' + target.toUpperCase() + ' 槽候选文件']);
	const block = E('div', { class: 'cbi-section' }, [title]);
	if (!records) {
		block.appendChild(E('p', {}, [data.trust === 'absent' ?
			'尚未预置已签名的双槽清单。' : '清单签名、槽位或写入策略未通过核对，已停用文件选择。']));
		return block;
	}
	block.appendChild(E('p', {}, ['已验签的序号 7 离线试验清单。文件只在当前浏览器计算 SHA-256，不会上传。']));
	const refs = new Map();
	const list = E('div', { class: 'rg-file-list' });
	records.forEach(r => {
		const state = E('strong', {}, ['待选择']);
		refs.set(r.name, state);
		list.appendChild(E('div', { class: 'rg-file' }, [
			E('code', {}, [r.name]), E('span', {}, [r.length.toLocaleString() + ' 字节']), state
		]));
	});
	block.appendChild(list);
	const note = E('p', { role: 'status', 'aria-live': 'polite' });
	block.appendChild(note);
	if (!window.isSecureContext || !window.crypto || !window.crypto.subtle) {
		note.textContent = '请通过受信任的 HTTPS 连接打开此页后再核对文件。';
		return block;
	}
	const input = E('input', { type: 'file', multiple: 'multiple', style: 'display:none' });
	const choose = E('button', { type: 'button', class: 'btn cbi-button cbi-button-action' }, ['选择三个文件']);
	choose.addEventListener('click', () => {
		if (choose.disabled) return;
		input.value = '';
		note.textContent = '';
		refs.forEach(r => { r.textContent = '待选择'; });
		input.click();
	});
	input.addEventListener('change', async () => {
		if (choose.disabled || !input.files.length) return;
		choose.disabled = true;
		try {
			const ok = await verifyFiles(Array.from(input.files), records, (n, v) => {
				refs.get(n).textContent = v;
			});
			note.textContent = ok ? '三个文件与签名清单一致。仅供离线试验，未写入设备。' :
				'文件摘要不一致，请勿混用不同批次的文件。';
		}
		catch (e) {
			note.textContent = '核对中止。' + (e instanceof Error ? e.message : '无法读取文件。');
		}
		finally {
			choose.disabled = false;
			input.value = '';
		}
	});
	block.appendChild(input);
	block.appendChild(choose);
	return block;
}

function moduleInfo() {
	const result = E('div', { 'aria-live':'polite', style:'overflow-wrap:anywhere' }), identifier = E('p', { 'aria-live':'polite' });
	const info = E('button', { type:'button', class:'btn cbi-button' }, ['读取模块型号与版本']);
	const id = E('button', { type:'button', class:'btn cbi-button' }, ['读取并显示 IMEI']);
	const section = E('section', { class:'cbi-section' }, [
		E('h3', {}, ['关于本机']),
		E('a', { href:L.url('admin','status','overview') }, ['查看板型、内核和存储']),
		E('p', {}, [info]), result, identifier
	]);
	info.addEventListener('click', async () => {
		info.disabled = true;
		try {
			const d = await readModule();
			if (d.ok) result.replaceChildren(E('p', {}, ['模块型号　' + (d.model || '未上报')]), E('p', {}, ['基带版本　' + (d.revision || '未上报')]));
			else result.textContent = d.error === 'busy' ? '基带通道忙，尚未查询。' : '模块信息未上报。';
		} catch { result.textContent = '模块信息读取失败。'; }
		finally { info.disabled = false; }
	});
	id.addEventListener('click', async () => {
		if (id.dataset.shown === 'yes') {
			identifier.textContent = ''; id.textContent = '读取并显示 IMEI'; id.dataset.shown = 'no'; return;
		}
		id.disabled = true;
		try {
			const d = await readIdentifier();
			if (d.ok && /^[0-9]{15}$/.test(d.imei)) {
				identifier.textContent = 'IMEI：' + d.imei;
				id.dataset.shown = 'yes'; id.textContent = '隐藏 IMEI';
			} else identifier.textContent = d.error === 'busy' ? '基带通道忙，尚未查询。' : 'IMEI 未上报。';
		} catch { identifier.textContent = 'IMEI 读取失败。'; }
		finally { id.disabled = false; }
	});
	access('ubus', 'rgmodule', 'imei').then(ok => { if (ok) section.appendChild(id); }).catch(() => {});
	return section;
}

return view.extend({
	load: function() { return readSlots().catch(() => ({})); },
	render: function(data) {
		const page = E('div', { class: 'cbi-map rg-slots' });
		const content = E('div');
		const refresh = E('button', { type: 'button', class: 'btn cbi-button' }, ['刷新状态']);
		function draw(d) {
			content.replaceChildren();
			if (!d || d.result !== 'ok' || !['a','b'].includes(d.active) ||
			    ![6,7,8].includes(d.model) || typeof d.state !== 'string' ||
			    !Object.hasOwn(states, d.state) || typeof d.control !== 'string' ||
			    !/^[0-9a-f]{16}$/.test(d.control) || d.online_upgrade !== false) {
				const reason = d && Object.hasOwn(errors, d.result) ? errors[d.result] : '无法核对当前双槽状态。';
				content.appendChild(E('p', { role: 'alert' }, [reason]));
				return;
			}
			const slots = E('div', { class: 'rg-slot-grid' });
			const bytes = d.control.match(/../g).map(b => parseInt(b, 16));
			if (d.model === 8) {
				const release = releaseStatus(d, bytes);
				if (!release) {
					content.appendChild(E('p', { role: 'alert' }, ['无法核对发行信息或双槽状态。']));
					return;
				}
				content.appendChild(release);
			}
			else content.appendChild(E('p', {}, ['当前禁止在线升级，请保留已确认的原 B。']));
			for (const [i, name] of ['a', 'b'].entries()) {
				const active = d.active === name, j = i * 4;
				const success = bytes[j+2] === 1;
				const title = name.toUpperCase() + ' 槽' + (active ? ' · 当前系统' : ' · 对端');
				const label = active ? states[d.state] : (success ? '已确认备用' : '未确认');
				slots.appendChild(E('section', { class: 'cbi-section' + (active ? ' rg-current' : '') }, [
					E('h3', {}, [title]), E('strong', {}, [label]),
					E('p', {}, ['启动优先级 ' + bytes[j] + '　启动计数 ' + bytes[j+1]])
				]));
			}
			content.appendChild(slots);
			if (d.model === 8) return;
			content.appendChild(E('p', {}, ['当前系统序号 ' + d.model +
				'。四份启动记录一致。确认标记不保证备用系统一定能启动。']));
			if (d.state === 'confirmed') content.appendChild(checker(d));
			else content.appendChild(E('p', {}, ['试启动或恢复期间不能提交维护操作。']));
		}
		refresh.addEventListener('click', async () => {
			if (refresh.disabled) return;
			refresh.disabled = true;
			try { draw(await readSlots()); } catch { draw(null); }
			finally { refresh.disabled = false; }
		});
		page.appendChild(E('style', {}, [
			'.rg-slots .rg-slot-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,16rem),1fr));gap:1rem}' +
			'.rg-slots .rg-current{border-inline-start:4px solid #0989a4}' +
			'.rg-slots .rg-file{display:grid;grid-template-columns:1fr auto 7em;align-items:center;gap:.75rem;padding:.7rem 0;border-bottom:1px solid #8884}' +
			'.rg-slots .rg-file code{white-space:normal;overflow-wrap:anywhere}' +
			'@media(max-width:600px){.rg-slots .rg-file{grid-template-columns:1fr auto}.rg-slots .rg-file code{grid-column:1/-1}}'
		]));
		page.appendChild(E('h2', {}, ['双槽维护']));
		page.appendChild(E('p', {}, ['AB256 · 此页只读，不能提交升级。']));
		page.appendChild(refresh);
		page.appendChild(content);
		if (data?.model === 8) page.appendChild(moduleInfo());
		draw(data);
		return page;
	},
	handleSaveApply: null,
	handleSave: null,
	handleReset: null
});
