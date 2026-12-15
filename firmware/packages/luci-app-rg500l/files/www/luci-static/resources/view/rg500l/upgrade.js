'use strict';
'require view';
'require fs';
'require request';
'require rpc';
'require ui';

const directory = '/tmp/rg500l-upgrade';
const target = directory + '/boot-verified.img';

return view.extend({
	async load() {
		try {
			const info = await fs.stat(directory);
			return info.type === 'directory';
		}
		catch {
			return false;
		}
	},

	render(ready) {
		const section = E('section', { 'class': 'cbi-section' }, [
			E('p', {}, ['仅替换 A 槽启动镜像，保留现有配置。需 USB 控制机配合。'])
		]);
		const page = E('div', {}, [E('h2', {}, ['RG500L 常驻升级']), section]);
		if (!ready || !L.hasViewPermission()) {
			section.appendChild(E('p', {}, [!ready
				? '请先在控制机开启上传，再刷新本页。'
				: '当前账户没有上传权限。']));
			return page;
		}

		const status = E('p', { 'role': 'status', 'style': 'overflow-wrap:anywhere' });
		const input = E('input', { 'type': 'file', 'style': 'display:none' });
		const button = E('button', {
			'type': 'button', 'class': 'btn cbi-button cbi-button-action',
			'click': () => {
				if (button.disabled)
					return;
				input.value = '';
				try {
					input.click();
				}
				catch {
					status.textContent = '无法打开文件选择器，请重试。';
				}
			}
		}, ['上传常驻镜像']);

		input.addEventListener('cancel', () => {
			if (!button.disabled)
				status.textContent = '已取消选择，未上传。';
		});
		input.addEventListener('change', ui.createHandlerFn(this, async () => {
			if (button.disabled)
				return;
			const file = input.files[0];
			if (!file) {
				status.textContent = '已取消选择，未上传。';
				return;
			}
			if (file.size === 0 || file.size >= 32 * 1024 * 1024) {
				status.textContent = '请选择非空且小于 32 MiB 的启动镜像。';
				return;
			}

			button.disabled = true;
			status.textContent = '正在上传，请稍候…';
			let error = '上传失败，请检查连接和控制机上传窗口。';
			try {
				const data = new FormData();
				data.append('sessionid', rpc.getSessionID());
				data.append('filename', target);
				data.append('filedata', file);
				const res = await request.post(L.env.cgi_base + '/cgi-upload', data, { timeout: 300000 });
				if (!res.ok) {
					status.textContent = error;
					return;
				}

				error = '上传响应异常，无法核对镜像大小或 SHA-256。';
				const reply = res.json();
				if (!reply || typeof reply !== 'object' || Array.isArray(reply) ||
				    'failure' in reply || reply.size !== file.size ||
				    typeof reply.sha256sum !== 'string' || !/^[0-9a-f]{64}$/i.test(reply.sha256sum)) {
					status.textContent = error;
					return;
				}
				status.textContent = '已上传，等待控制机核验，尚未刷写。大小：' +
					reply.size + ' 字节，SHA-256：' + reply.sha256sum;
			}
			catch {
				status.textContent = error;
			}
			finally {
				button.disabled = false;
			}
		}));
		section.append(input, button, status);
		return page;
	},

	handleSaveApply: null, handleSave: null, handleReset: null
});
