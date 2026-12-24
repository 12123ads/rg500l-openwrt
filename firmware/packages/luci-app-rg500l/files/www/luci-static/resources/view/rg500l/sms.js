'use strict';
'require view';
'require rpc';
'require ui';

const capabilities = rpc.declare({ object:'rg500l.mobile', method:'capabilities', reject:true });
const inbox = rpc.declare({ object:'rg500l.mobile', method:'sms', reject:true });
const send = rpc.declare({
	object:'rg500l.mobile', method:'send', params:['number', 'text', 'operation', 'confirm'], reject:true
});
const sendStatus = rpc.declare({
	object:'rg500l.mobile', method:'send_status', params:['operation'], reject:true
});
const sendGeneration = rpc.declare({ object:'rg500l.mobile', method:'send_generation', reject:true });
const sendList = rpc.declare({ object:'rg500l.mobile', method:'send_list', reject:true });
const sendAck = rpc.declare({
	object:'rg500l.mobile', method:'send_ack', params:['operation', 'confirm'], reject:true
});
const smsDelete = rpc.declare({
	object:'rg500l.mobile', method:'sms_delete', params:['messages', 'confirm'], reject:true
});
const smsStore = rpc.declare({ object:'rg500l.mobile', method:'sms_store', reject:true });
const smsCenter = rpc.declare({ object:'rg500l.mobile', method:'smsc', reject:true });
const archive = rpc.declare({
	object:'rg500l.mobile', method:'archive', params:['query', 'limit', 'offset', 'peer'], reject:true
});
const archiveDelete = rpc.declare({
	object:'rg500l.mobile', method:'archive_delete', params:['ids', 'all', 'confirm', 'peer'], reject:true
});
const archiveRead = rpc.declare({
	object:'rg500l.mobile', method:'archive_read', params:['ids', 'read'], reject:true
});

function plain(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function body(text) {
	const node = plain('p', text);
	node.style.cssText = 'white-space:pre-wrap;overflow-wrap:anywhere';
	return node;
}

function units(text) {
	return Array.from(text).length;
}

function partCount(text) {
	if (/[\u0000\uD800-\uDFFF]/.test(text)) return null;
	const count = units(text);
	if (!count) return null;
	const parts = count <= 70 ? 1 : Math.ceil(count / 67);
	return parts <= 8 ? parts : null;
}

function operationId(generation, boot) {
	const bytes = new Uint8Array(8);
	if (globalThis.crypto && crypto.getRandomValues) crypto.getRandomValues(bytes);
	else for (let i = 0; i < bytes.length; i++) bytes[i] = Math.floor(Math.random() * 256);
	return 'g' + generation + '-' + boot + '-' +
		Array.from(bytes, value => value.toString(16).padStart(2, '0')).join('');
}

function operationValid(value) {
	return typeof value === 'string' && value.length >= 8 && value.length <= 64 &&
		/^g[1-9][0-9]{0,9}-[0-9a-f]{32}-[0-9a-f]{16}$/.test(value);
}

const PART_NAMES = {
	planned:'待发', dispatching:'派发中', accepted:'基带已接受', failed:'失败',
	unknown:'未知', cancelled:'已取消'
};

const OUTGOING_NAMES = {
	queued:'已排队', sending:'发送中', accepted:'基带已接受', unknown:'未知',
	failed:'失败', cancelled:'已取消'
};

function utcStamp(value) {
	const epoch = Number(value);
	if (!Number.isFinite(epoch) || epoch <= 0) return '—';
	const date = new Date(epoch * 1000);
	return Number.isNaN(date.getTime()) ? '—' :
		date.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, ' UTC');
}

function deletionError(result) {
	return {
		state:'本地归档无法解析，未覆盖原文件。',
		full:'本地归档已满或空间不足，未完成删除。',
		save_failed:'本地归档写入失败，未完成删除。',
		busy:'本地归档暂忙，未删除。',
		queue_state:'发送记录无法解析，未删除。'
	}[result?.error] || '本地归档删除失败，未重试。';
}

function syncText(result) {
	const sync = result?.outgoing_sync;
	if (!sync) return '';
	if (!sync.ok) {
		const why = {
			busy:'出站归档同步暂忙',
			queue_state:'出站发送记录无法解析',
			state:'出站归档状态无法解析',
			full:'出站归档已满，部分发送记录未写入',
			save_failed:'出站归档写入失败'
		}[sync.error] || '出站归档同步失败';
		return why + '；只影响本地出站历史，不改变发送结果，也不会触发重发。';
	}
	return '出站归档同步：新增 ' + (sync.added ?? 0) + ' 条，更新 ' + (sync.updated ?? 0) + ' 条' +
		(sync.full ? '；归档已满或空间不足，部分记录未写入，不改变发送结果。' : '。');
}

function warningText(result) {
	const warning = result?.outgoing_sync?.last_retention_warning ||
		result?.last_retention_warning;
	if (!warning) return '';
	return '上次清理旧发送记录时归档警告：' + (warning.error || '未知') +
		(warning.count != null ? '，' + warning.count + ' 条' : '') +
		(warning.at ? '，' + utcStamp(warning.at) : '') +
		'。该警告只说明本地出站历史，不改变发送结果，也不会自动重试。';
}

function button(title, click, kind = '') {
	return E('button', { type:'button', 'class':'cbi-button ' + kind, click }, [title]);
}

function timeText(value) {
	return typeof value === 'string' && value ? value : '—';
}

function inboxList(data, refresh) {
	const list = E('div');
	for (const item of data.messages || []) {
		const actions = button('删除卡上短信', () => {
			ui.showModal('确认删除卡上短信', [
				plain('p', '将从 SIM 卡删除 ' + item.parts.length + ' 条短信记录；本地归档不受影响。'),
				plain('p', '删除前会在锁内核对槽位与原始短信；槽位已变化则不删除。'),
				button('取消', () => ui.hideModal()),
				button('删除', async () => {
					ui.hideModal();
					const result = await smsDelete(item.parts, true);
					const failed = (result?.results || []).filter(row => row.status !== 'deleted');
					if (!failed.length && !result?.ok) {
						refresh('删除结果未知，未重试。');
						return;
					}
					refresh(failed.length ? '部分卡上短信未删除：' + failed.map(row =>
						row.id + '=' + row.status).join('，') : '卡上短信已删除（基带接受）。');
				}, 'cbi-button-negative')
			]);
		}, 'cbi-button-negative');
		list.appendChild(E('section', { 'class':'cbi-section' }, [
			E('p', {}, [plain('strong', item.number), plain('span', ' · ' + timeText(item.time) +
				(item.concat ? ' · ' + item.parts.length + ' 段' : ''))]),
			body(item.text), actions
		]));
	}
	if (!(data.messages || []).length) list.appendChild(plain('p', '没有可显示的 SIM 卡短信。'));
	if (data.pending && data.pending.length) {
		const rows = data.pending.map(item => {
			const why = item.reason === 'no_scts' ? ' · 缺少有效时间，未拼接' :
				(item.conflict || item.reason === 'conflict') ? ' · 内容冲突，未拼接' :
				(item.ambiguous || item.reason === 'ambiguous') ? ' · 可归属多个分组，未拼接' :
				' · 等待补齐';
			return plain('p', item.number + ' · 已收 ' + item.received + '/' + item.total + why);
		});
		list.appendChild(E('h4', {}, ['待补齐分段']));
		for (const row of rows) list.appendChild(row);
	}
	if (data.truncated) list.appendChild(plain('p', 'SIM 卡列表超过一次可完整读取的上限' +
		(typeof data.total === 'number' ? '（报告 ' + data.total + ' 条）' : '') +
		'，当前只显示已读到的部分；这与 SIM 容量和本地归档状态是分开的。'));
	if (data.skipped) list.appendChild(plain('p', '已跳过 ' + data.skipped + ' 条无法完整解析的短信。'));
	return list;
}

function archiveList(data, ctx) {
	const list = E('div');
	const groups = new Map();
	for (const item of data.messages || []) {
		const key = item.number || '未知号码';
		if (!groups.has(key)) groups.set(key, []);
		groups.get(key).push(item);
	}
	for (const [number, items] of groups) {
		const section = E('section', { 'class':'cbi-section' }, [
			E('div', {}, [
				E('h3', {}, [number]),
				button('只看此会话', () => ctx.setPeer(number))
			])
		]);
		section.appendChild(button('删除此会话全部…', () => ctx.deleteConversation(number),
			'cbi-button-negative'));
		for (const item of items) {
			const outgoing = item.direction === 'outgoing';
			const meta = [
				outgoing ? (item.source === 'forward' ? '自动转发' : '发出') : '收到',
				timeText(item.time),
				item.read ? '已读' : '未读'
			];
			if (outgoing)
				meta.push('状态：' + (OUTGOING_NAMES[item.status] || '未知'));
			if (Number(item.parts) > 1)
				meta.push(item.parts + ' 段');
			const node = E('div', {}, [
				E('p', {}, [meta.join(' · ')]),
				body(item.text)
			]);
			if (outgoing && (item.operation || (item.results || []).length)) {
				const detail = E('details', {}, [E('summary', {}, ['发送详情'])]);
				if (item.operation)
					detail.appendChild(plain('p', '操作：' + item.operation));
				if ((item.results || []).length)
					detail.appendChild(plain('p', '分段：' + item.results.map(value =>
						PART_NAMES[value] || '未知').join('、')));
				node.appendChild(detail);
			}
			node.appendChild(button(item.read ? '标为未读' : '标为已读', () => ctx.markRead(item)));
			node.appendChild(button('删除本地归档', () => ctx.deleteOne(item), 'cbi-button-negative'));
			section.appendChild(node);
		}
		list.appendChild(section);
	}
	if (!(data.messages || []).length) list.appendChild(plain('p', '本地归档没有匹配的短信。'));
	if (data.full) list.appendChild(plain('p', '本地归档已满（2000 条或 4 MiB）：新短信停止归档，旧记录未自动删除。请显式清理。'));
	return list;
}

return view.extend({
	load() {
		return Promise.all([
			L.resolveDefault(capabilities(), {}),
			L.resolveDefault(smsStore(), null),
			L.resolveDefault(archive('', 25, 0, ''), null),
			L.resolveDefault(sendList(), null),
			L.resolveDefault(smsCenter(), null)
		]);
	},
	render(loaded) {
		const caps = loaded?.[0] || {};
		let store = loaded?.[1] || null;
		let archiveData = loaded?.[2] || null;
		let recent = loaded?.[3] || null;
		const center = loaded?.[4] || null;
		let draft = null;
		let busy = false, expired = false, timer = null;
		let offset = 0, query = '', peer = '';
		const status = E('p', { role:'status' });
		const inboxBox = E('div');
		const archiveBox = E('div');
		const storeLine = E('p');
		const centerLine = E('p');
		const pendingOperation = E('p');
		const recentBox = E('div');
		const archiveSummary = E('p');
		const syncLine = E('p');
		const warningLine = E('p');
		const peerLine = E('p');
		const peerAll = button('返回全部', () => {
			if (!peer)
				return;
			peer = '';
			offset = 0;
			loadArchive();
		});
		const peerBox = E('div', {}, [peerLine, peerAll]);
		const recipient = E('input', { type:'tel', autocomplete:'off', maxlength:16,
			placeholder:'收件号码', 'aria-label':'收件号码' });
		const text = E('textarea', { rows:4, maxlength:536, autocomplete:'off',
			placeholder:'短信正文，最多 8 段 / 536 个 UCS-2 字符', 'aria-label':'短信正文',
			style:'width:100%' });
		const countLine = E('p');
		const search = E('input', { type:'search', placeholder:'搜索号码或正文',
			'aria-label':'搜索本地归档' });
		const readButton = button('读取 SIM 收件箱', async () => {
			if (busy || expired || !L.hasViewPermission()) return;
			busy = true;
			status.textContent = '正在读取 SIM 收件箱…';
			try {
				const [result, count] = await Promise.all([
					inbox(), L.resolveDefault(smsStore(), null)
				]);
				if (expired) return;
				store = count;
				storeLine.textContent = store?.ok ? 'SIM 容量 ' + store.used + '/' + store.max :
					'未读取到 SIM 容量。';
				if (!result?.ok || !Array.isArray(result.messages)) {
					status.textContent = result?.error === 'busy' ? '基带通道忙，请稍后再读。' :
						'当前无法读取 SIM 卡短信。';
					return;
				}
				inboxBox.replaceChildren(inboxList(result, refresh));
				status.textContent = result.archive?.error === 'save_failed' ?
					'SIM 收件箱已读取；本地归档写入失败，未报告新增或已满变化。' :
					result.archive?.error === 'state' ?
						'SIM 收件箱已读取；本地归档无法解析，未覆盖原文件。' :
					(result.truncated ? '已读取部分 SIM 短信；卡上还有更多未显示。' :
						(result.archive?.full ? 'SIM 收件箱已读取；本地归档已满。' : 'SIM 收件箱已读取。'));
				await loadArchive();
			} catch {
				if (!expired) status.textContent = '读取失败，请检查基带和账号权限。';
			} finally { busy = false; }
		});
		const OPERATION_NAMES = {
			queued:'已排队', sending:'发送中', done:'基带已接受', failed:'失败',
			unknown:'未知', cancelled:'已取消'
		};

		function renderRecent() {
			const rows = recent?.operations || [];
			recentBox.replaceChildren();
			if (!rows.length) {
				recentBox.appendChild(plain('p', '没有近期发送操作。'));
				return;
			}
			for (const op of rows) {
				const section = E('section', { 'class':'cbi-section' }, [
					plain('p', (op.source === 'forward' ? '自动转发' : '用户发送') + ' · ' + op.operation),
					plain('p', '状态：' + (OPERATION_NAMES[op.status] || op.status) +
						(op.waiting ? ' · 等待射频恢复' : '') +
						(op.number ? ' · ' + op.number : '') +
						(op.preview ? ' · ' + op.preview : ''))
				]);
				if (!['queued', 'sending'].includes(op.status)) {
					section.appendChild(button('知悉并清理…', () => {
						ui.showModal('确认清理发送记录', [
							plain('p', '将清除这条已结束记录的本地操作状态；不会删除 SIM 卡短信，也不会重发。'),
							button('取消', () => ui.hideModal()),
							button('确认清理', async () => {
								ui.hideModal();
								const result = await sendAck(op.operation, true);
								if (!result?.ok) {
									status.textContent = result?.error === 'save_failed' ?
										'发送状态写入失败，未清理。' : '未清理发送记录。';
									return;
								}
								await loadRecent();
								status.textContent = '已确认并清理发送记录。';
							}, 'cbi-button-negative')
						]);
					}, 'cbi-button-negative'));
				}
				recentBox.appendChild(section);
			}
		}

		async function loadRecent() {
			const result = await sendList();
			if (result?.ok) {
				recent = result;
				renderRecent();
			}
		}

		const start = button('开始新短信', async () => {
			if (busy || expired || !L.hasViewPermission()) return;
			busy = true;
			try {
				const result = await sendGeneration();
				if (expired) return;
				if (!result?.ok) {
					status.textContent = result?.error === 'save_failed' ?
						'发送状态写入失败，未开始新消息。' : '当前无法取得发送代次。';
					return;
				}
				draft = { generation: result.generation, boot: result.boot, operation: null };
				recipient.value = '';
				text.value = '';
				updateCount();
				pendingOperation.textContent = '';
				status.textContent = '已开始新消息（代次 ' + result.generation + '）。';
			} finally { busy = false; }
		});

		function updateCount() {
			const parts = partCount(text.value);
			countLine.textContent = !text.value ? '' : parts == null ?
				'正文无效或超过 8 段（536 个 UCS-2 字符）' :
				'将发送 ' + parts + ' 段（UCS-2）';
		}

		function renderPeer() {
			peerLine.textContent = peer ?
				'仅显示此会话：' + peer + '（收发合并；搜索与分页均限定此号码）' :
				'全部号码（收发合并）';
			peerAll.disabled = !peer;
		}

		function renderSync(result) {
			syncLine.textContent = syncText(result);
			warningLine.textContent = warningText(result);
		}

		async function loadArchive() {
			let result;
			try {
				result = await archive(query, 25, offset, peer);
			} catch {
				result = { ok:false, error:'transport' };
			}
			if (expired) return;
			renderPeer();
			if (!result?.ok) {
				archiveSummary.textContent = result?.error === 'state' ?
					'本地归档无法解析，未覆盖原文件。' :
					result?.error === 'busy' ? '本地归档暂忙，本次未读取。' : '本地归档读取失败。';
				syncLine.textContent = '';
				warningLine.textContent = '';
				return;
			}
			archiveData = result;
			const pages = result.total ? (offset < result.total ?
				' · 第 ' + (offset + 1) + '–' + Math.min(offset + 25, result.total) + ' 条' : ' · 无更多记录') : '';
			archiveSummary.textContent = '本地归档 ' + result.total + ' 条' +
				(peer ? ' · 仅 ' + peer : '') + (result.full ? ' · 已满' : '') + pages;
			archiveBox.replaceChildren(archiveList(result, archiveActions));
			renderSync(result);
		}

		function refresh(message = '') {
			status.textContent = message;
			return loadArchive();
		}

		async function markArchiveRead(item) {
			if (!L.hasViewPermission()) {
				status.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			let result;
			try {
				result = await archiveRead([item.id], !item.read);
			} catch {
				result = { ok:false, error:'transport' };
			}
			if (result?.ok) {
				await refresh('本地已读状态已更新（不修改 SIM 卡）。');
				return;
			}
			status.textContent = result?.error === 'save_failed' ?
				'本地归档写入失败，未更改已读状态。' :
				'本地已读状态更新失败（' + (result?.error || '未知') + '），未重试。';
		}

		function deleteArchiveRow(item) {
			if (!L.hasViewPermission()) {
				status.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			ui.showModal('确认删除本地归档', [
				plain('p', '将删除本地归档中的 1 条记录（' + item.number + '，' +
					(item.direction === 'outgoing' ? '发出' : '收到') + '）。'),
				plain('p', '只删除本地归档：不删除 SIM 卡短信，不取消已排队发送，不重发，也不会调用发送确认。其他记录保留。'),
				button('取消', () => ui.hideModal()),
				button('删除', async () => {
					ui.hideModal();
					let result;
					try {
						result = await archiveDelete([item.id], false, true, peer);
					} catch {
						result = { ok:false, error:'transport' };
					}
					if (!result?.ok) {
						status.textContent = deletionError(result);
						return;
					}
					status.textContent = '本地归档已删除 ' + (result.deleted ?? 1) + ' 条；SIM 卡短信未删除。';
					await loadArchive();
				}, 'cbi-button-negative')
			]);
		}

		function deleteArchiveConversation(number) {
			if (!L.hasViewPermission()) {
				status.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			ui.showModal('确认删除此会话的全部本地归档', [
				plain('p', '将删除 ' + number + ' 在本地归档中的全部收发记录，跨所有分页和搜索结果；不受当前搜索词或“只看此会话”状态影响。其他号码保留。'),
				plain('p', '还会抑制该号码仍在队列中的本地发送历史；但不会取消已入队发送，不会重发，不会调用发送确认，也不删除 SIM 卡短信。'),
				button('取消', () => ui.hideModal()),
				button('删除此会话全部', async () => {
					ui.hideModal();
					let result;
					try {
						result = await archiveDelete([], true, true, number);
					} catch {
						result = { ok:false, error:'transport' };
					}
					if (!result?.ok) {
						status.textContent = deletionError(result);
						return;
					}
					if (peer === number) {
						peer = '';
						offset = 0;
					}
					status.textContent = '已删除此会话的本地归档（' + (result.deleted ?? 0) +
						' 条）；其他号码保留，SIM 卡短信未删除。';
					await loadArchive();
				}, 'cbi-button-negative')
			]);
		}

		const archiveActions = {
			setPeer(number) {
				peer = number;
				offset = 0;
				loadArchive();
			},
			markRead: markArchiveRead,
			deleteOne: deleteArchiveRow,
			deleteConversation: deleteArchiveConversation
		};

		function renderOperation(result) {
			const rows = (result.results || []).map((value, index) =>
				'第 ' + (index + 1) + ' 段：' + (PART_NAMES[value] || '待发'));
			const overall = { done:'基带已接受', failed:'失败', unknown:'未知',
				sending:'发送中', queued:'已排队', cancelled:'已取消' }[result.status] || result.status;
			pendingOperation.textContent = '操作 ' + result.operation + ' · ' + overall +
				(result.waiting ? ' · 等待射频恢复' : '') +
				(rows.length ? ' · ' + rows.join('；') : '') +
				(result.status === 'unknown' ? '。不要重复提交；如需重发请新建操作并确认重复风险。' : '');
		}

		function pollOperation(operation) {
			clearTimeout(timer);
			timer = setTimeout(async () => {
				timer = null;
				if (expired) return;
				try {
					const result = await sendStatus(operation);
					if (expired) return;
					if (!result?.ok) {
						pendingOperation.textContent = result?.error === 'state' ?
							'发送状态文件无法解析；未覆盖，未重发。' :
							'操作 ' + operation + ' 未找到；不要重复提交。';
						return;
					}
					renderOperation(result);
					if (['done', 'failed', 'unknown', 'cancelled'].includes(result.status)) return;
					pollOperation(operation);
				} catch {
					if (!expired) pendingOperation.textContent = '操作状态读取失败；不要重复提交。';
				}
			}, 3000);
		}

		const submit = button('确认发送…', () => {
			if (busy || expired || !L.hasViewPermission()) return;
			if (!draft) {
				status.textContent = '请先点击“开始新短信”取得当前代次。';
				return;
			}
			const number = recipient.value.trim(), value = text.value;
			const parts = partCount(value);
			if (!/^\+?[0-9]{3,15}$/.test(number) || parts == null) {
				status.textContent = '请输入有效号码和 1–8 段 UCS-2 文字；不支持表情或非法字符。';
				return;
			}
			if (!draft.operation) draft.operation = operationId(draft.generation, draft.boot);
			if (!operationValid(draft.operation)) {
				status.textContent = '操作标识长度或格式无效，未发送。';
				return;
			}
			const operation = draft.operation;
			ui.showModal('发送确认', [
				plain('p', '将向 ' + number + ' 发送 ' + parts + ' 段短信，运营商可能分段计费。'),
				plain('p', '发送后由现有短信进程逐段处理；同一操作不会自动重试。'),
				button('取消', () => ui.hideModal()),
				button('入队发送', async () => {
					ui.hideModal();
					const result = await send(number, value, operation, true);
					if (result?.ok) {
						text.value = '';
						updateCount();
						pendingOperation.textContent = '操作 ' + operation + ' 已入队，共 ' +
							result.parts + ' 段。';
						pollOperation(operation);
						draft = null;
						await loadRecent();
					} else if (result?.error === 'stale_generation') {
						pendingOperation.textContent = '代次或启动标识已变化，未新建；请重新开始新短信。';
					} else if (result?.error === 'full') {
						pendingOperation.textContent = '发送记录已满；请先确认并清理旧操作。';
					} else if (result?.error === 'state' || result?.error === 'save_failed') {
						pendingOperation.textContent = '发送状态未能持久保存，未入队。';
					} else if (result?.error === 'disabled' && result?.reason === 'flight_mode') {
						pendingOperation.textContent = '飞行模式已开启，短信未入队；关闭飞行模式后可重试，操作标识不变。';
					} else {
						pendingOperation.textContent = result?.error === 'conflict' ?
							'操作标识冲突：同一标识已用于不同内容，未入队。' :
							'未入队，请检查号码、短信权限和服务状态。';
					}
				}, 'cbi-button-positive')
			]);
		});
		const doSearch = button('搜索', () => {
			query = search.value.trim();
			offset = 0;
			loadArchive();
		});
		const prev = button('上一页', () => {
			offset = Math.max(0, offset - 25);
			loadArchive();
		});
		const next = button('下一页', () => {
			offset += 25;
			loadArchive();
		});
		const clearArchive = button('清空全部本地归档…', () => {
			if (!L.hasViewPermission()) {
				status.textContent = '当前会话无写权限，仅可查看。';
				return;
			}
			ui.showModal('确认清空全部本地归档', [
				plain('p', '将删除本地归档中的所有号码、所有收发记录；不受当前搜索、分页或“只看此会话”筛选影响。其他号码也会被清除。'),
				plain('p', '不会删除 SIM 卡短信，不会取消已入队发送，不会重发，也不会调用发送确认。'),
				button('取消', () => ui.hideModal()),
				button('清空全部', async () => {
					ui.hideModal();
					let result;
					try {
						result = await archiveDelete([], true, true, '');
					} catch {
						result = { ok:false, error:'transport' };
					}
					if (!result?.ok) {
						status.textContent = deletionError(result);
						return;
					}
					query = '';
					search.value = '';
					peer = '';
					offset = 0;
					status.textContent = '本地归档已全部清空（所有号码）；SIM 卡短信未删除。';
					await loadArchive();
				}, 'cbi-button-negative')
			]);
		}, 'cbi-button-negative');

		text.oninput = updateCount;
		document.addEventListener('poll-stop', () => {
			expired = true;
			clearTimeout(timer);
		}, { once:true });
		window.addEventListener('pagehide', () => {
			expired = true;
			clearTimeout(timer);
		}, { once:true });

		storeLine.textContent = store?.ok ? 'SIM 容量 ' + store.used + '/' + store.max :
			'尚未读取 SIM 容量。';
		centerLine.textContent = center?.ok ? '短信中心：' + center.address + '（类型 ' + center.type + '，只读）' :
			'短信中心：未读取或不可用（只读）。';
		archiveBox.replaceChildren(archiveList(archiveData || { messages:[] }, archiveActions));
		archiveSummary.textContent = archiveData?.ok ? '本地归档 ' + archiveData.total + ' 条' +
			(archiveData.full ? ' · 已满' : '') : '尚未读取本地归档。';
		renderPeer();
		renderSync(archiveData || {});
		renderRecent();
		updateCount();

		return E('div', { 'class':'rg-sms' }, [
			E('h2', {}, ['SIM 卡短信']),
			E('p', {}, [caps.ril !== true ? '未检测到兼容短信服务。' :
				(caps.send !== true ? '短信发送已关闭。' : '短信发送可用；发送由现有短信进程逐段处理。')]),
			E('p', {}, ['SIM 卡短信与本地归档分开：删除本地归档不会删除卡上短信。']),
			E('section', { 'class':'cbi-section' }, [
				E('h3', {}, ['新短信']), start, recipient, text, countLine, submit, pendingOperation
			]),
			E('section', { 'class':'cbi-section' }, [
				E('h3', {}, ['近期发送操作']), recentBox
			]),
			E('section', { 'class':'cbi-section' }, [
				E('h3', {}, ['SIM 收件箱（卡上）']), storeLine, centerLine,
				readButton,
				inboxBox
			]),
			E('section', { 'class':'cbi-section' }, [
				E('h3', {}, ['本地归档（设备）']),
				E('p', {}, ['收到、发出与自动转发按号码合并；发送状态只表示本地或基带处理结果，未知保持未知，不要重复提交。']),
				E('div', {}, [search, doSearch, clearArchive]),
				peerBox, archiveSummary, syncLine, warningLine,
				E('div', {}, [prev, next]), archiveBox
			]),
			status
		]);
	},
	handleSave:null, handleSaveApply:null, handleReset:null
});
