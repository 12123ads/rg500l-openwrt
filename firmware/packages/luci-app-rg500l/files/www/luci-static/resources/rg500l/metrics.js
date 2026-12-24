'use strict';
'require baseclass';
'require rpc';
'require poll';

const stats = rpc.declare({ object: 'rgstats', method: 'status', reject: true });
const sensors = rpc.declare({ object: 'rgboard', method: 'sensors', reject: true });

function bytes(raw) {
	if (typeof raw !== 'string' || !/^[0-9]{1,32}$/.test(raw)) return '—';
	let value = BigInt(raw);
	const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
	let divisor = 1n, i = 0;
	while (i < units.length - 1 && value >= divisor * 1024n) {
		divisor *= 1024n;
		i++;
	}
	if (!i) return value + ' B';
	const scaled = (value * 100n + divisor / 2n) / divisor;
	return (scaled / 100n) + '.' + String(scaled % 100n).padStart(2, '0') + ' ' + units[i];
}

function text(tag, value) {
	const node = E(tag);
	node.textContent = value;
	return node;
}

function rows(values) {
	const table = E('table', { 'class': 'table' });
	for (const [name, value] of values) {
		const cell = E('td', { 'class': 'td left' });
		cell.textContent = value;
		table.appendChild(E('tr', { 'class': 'tr' }, [
			E('td', { 'class': 'td left', 'style': 'width:45%' }, [name]), cell
		]));
	}
	return table;
}

const commonTemperatures = new Map([
	['soc_mc', 'SoC'], ['board_mc', 'NTC1（SoC/DRAM）'], ['pmic_mc', 'PMIC'],
	['nrpa_ntc_mc', 'NTC2（NR PA）'], ['ltepa_ntc_mc', 'NTC3（LTE PA）'], ['rf_ntc_mc', 'NTC4（RF）']
]);
const moreTemperatures = new Map([
	['pmic_vcore_mc', 'PMIC Vcore'], ['pmic_vproc_mc', 'PMIC Vproc'], ['pmic_vgpu_mc', 'PMIC Vgpu'],
	['cpu_little0_mc', 'CPU 0'], ['cpu_little1_mc', 'CPU 1'], ['cpu_little2_mc', 'CPU 2'], ['cpu_little3_mc', 'CPU 3'],
	['gpu0_mc', 'GPU 0'], ['gpu1_mc', 'GPU 1'], ['dramc_mc', 'DRAM 控制器'], ['mmsys_mc', '多媒体'],
	['md_5g_mc', '5G 基带'], ['md_4g_mc', '4G 基带'], ['md_3g_mc', '3G 基带']
]);

function board(data, power = E('div', { 'class':'rg-sensors' })) {
	const readings = [], more = [];
	function add(group, key, title) {
		const temp = data?.[key];
		if (Number.isInteger(temp) && temp >= -40000 && temp <= 150000)
			group.push([title, (temp / 1000).toFixed(1) + ' °C']);
	}
	for (const [key, title] of commonTemperatures) add(readings, key, title);
	for (const [key, title] of moreTemperatures) add(more, key, title);
	for (const key of Object.keys(data || {})) {
		if (key.endsWith('_mc') && !commonTemperatures.has(key) && !moreTemperatures.has(key))
			add(more, key, key.slice(0, -3));
	}
	const voltage = data?.voltage_mv;
	if (Number.isInteger(voltage) && voltage >= 2500 && voltage <= 6000)
		readings.push(['供电电压', (voltage / 1000).toFixed(3) + ' V']);

	if (!power.children.length) {
		power.appendChild(E('div'));
		power.appendChild(E('details', {}, [E('summary'), E('div')]));
	}
	const [main, details] = power.children;
	const [summary, extra] = details.children;
	main.replaceChildren();
	if (readings.length) main.appendChild(rows(readings));
	else if (!more.length) main.appendChild(E('p', {}, ['暂无有效温度或电压读数']));
	details.hidden = !more.length;
	summary.textContent = '更多温度（' + more.length + '项）';
	extra.replaceChildren();
	if (more.length) extra.appendChild(rows(more));
	return power;
}

function timeText(time) {
	return Number.isSafeInteger(time) && time > 0 ? new Date(time * 1000).toLocaleString() : '—';
}

function points(samples) {
	let line = false;
	const segments = [];
	for (let i = 0; i < samples.length; i++) {
		const sample = samples[i], csq = sample.csq;
		if (!Number.isInteger(csq) || csq < 0 || csq > 31 || !Number.isSafeInteger(sample.time)) {
			line = false;
			continue;
		}
		const dt = i && sample.time - samples[i - 1].time;
		if (!line || !sample.valid || sample.rat !== samples[i - 1].rat || !(dt > 0 && dt <= 60))
			segments.push([]);
		segments[segments.length - 1].push([i * 600 / Math.max(1, samples.length - 1), 124 - 4 * csq]);
		line = true;
	}
	return segments;
}

function chart(samples) {
	const segments = points(samples);
	if (!segments.length) return E('p', {}, ['暂无CSQ读数']);
	const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
	svg.setAttribute('viewBox', '-26 -8 634 144');
	svg.setAttribute('style', 'width:100%;max-width:56rem;display:block;margin:auto');
	svg.setAttribute('role', 'img');
	svg.setAttribute('aria-label', '最近信号强度 CSQ，范围 0 到 31');
	function draw(tag, attrs) {
		const node = document.createElementNS(svg.namespaceURI, tag);
		for (const [k,v] of Object.entries(attrs)) node.setAttribute(k, v);
		svg.appendChild(node);
		return node;
	}
	for (const level of [0, 10, 20, 31]) {
		const y = 124 - level * 4;
		draw('line', { x1:0, y1:y, x2:600, y2:y, stroke:'currentColor', opacity:0.14 });
		draw('text', { x:-25, y:y+4, fill:'currentColor', 'font-size':13 }).textContent = level;
	}
	for (const segment of segments) {
		if (segment.length === 1) {
			draw('circle', { cx:segment[0][0], cy:segment[0][1], r:2.5, fill:'#168d87' });
		} else {
			draw('polyline', { points:segment.map(p => p.join(',')).join(' '),
				stroke:'#168d87', 'stroke-width':2.5, 'stroke-linejoin':'round', fill:'none' });
		}
	}
	const label = time => Number.isSafeInteger(time) && time > 0 ?
		new Date(time * 1000).toLocaleTimeString() : '—';
	return E('div', {}, [svg, E('p', { 'style':'text-align:center' }, [
		label(samples[0].time) + ' – ' + label(samples[samples.length - 1].time) +
		' · 每 30 秒采样，断线或换制式时断开曲线'
	])]);
}

const SIGNALS = [
	['rsrp', 'RSRP (dBm)', -156, -30],
	['rsrq', 'RSRQ (dB)', -43, -1],
	['sinr', 'SINR (dB)', -40, 60]
];

function inRange(value, lo, hi) {
	return Number.isInteger(value) && value >= lo && value <= hi;
}

const ROLE_NAMES = { serving: '服务小区', secondary: '辅载波', neighbor: '邻区' };
const CARRIER_NAMES = { PCC: '主载波（PCC）', SCC: '辅载波（SCC）' };

function cellKey(cell) {
	const rat = cell?.rat, pci = cell?.pci;
	if ((rat !== 'LTE' && rat !== 'NR') || !Number.isInteger(pci) || pci < 0) return null;
	if (!Number.isInteger(cell.arfcn) || cell.arfcn < 0) return null;
	return rat + ':' + pci + ':' + cell.arfcn;
}

function roleName(role) {
	return ROLE_NAMES[role] || null;
}

function carrierName(role) {
	return CARRIER_NAMES[role] || null;
}

function cellName(cell, role) {
	const key = cellKey(cell);
	if (!key) return null;
	const name = roleName(role);
	return cell.rat + (name ? ' ' + name : '') + ' PCI ' + cell.pci + ' @' + cell.arfcn;
}

function latest(samples) {
	for (let i = samples.length - 1; i >= 0; i--) {
		const sample = samples[i];
		if (Array.isArray(sample.cells) || Array.isArray(sample.carriers))
			return { cells: Array.isArray(sample.cells) ? sample.cells : [],
				carriers: Array.isArray(sample.carriers) ? sample.carriers : null,
				time: Number.isSafeInteger(sample.time) ? sample.time : null };
	}
	return null;
}

function cellRole(cell, carriers) {
	if (cell?.role === 'serving' || cell?.role === 'secondary') return cell.role;
	const key = cellKey(cell);
	if (!key) return null;
	const carrier = Array.isArray(carriers) && carriers.find(item => cellKey(item) === key);
	if (carrier?.role === 'PCC') return 'serving';
	if (carrier?.role === 'SCC') return 'secondary';
	return cell.rat === 'NR' && cell.role === 'neighbor' ? 'neighbor' : null;
}

function snapshotRoles(sample) {
	const roles = new Map();
	for (const cell of sample.cells || []) {
		const key = cellKey(cell);
		const role = cellRole(cell, sample.carriers);
		if (key && role) roles.set(key, role);
	}
	return roles;
}

function series(samples) {
	const points = {};
	for (const sample of samples) {
		if (!Array.isArray(sample.cells) && !Array.isArray(sample.carriers)) continue;
		if (!Number.isSafeInteger(sample.time)) continue;
		const cells = Array.isArray(sample.cells) ? sample.cells : [];
		const roles = snapshotRoles(sample);
		const serving = new Set(), secondary = new Set();
		for (const [id, role] of roles) {
			if (role === 'serving') serving.add(id);
			else if (role === 'secondary') secondary.add(id);
		}
		const selected = serving.size ? serving : secondary.size ? secondary :
			new Set(cells.map(cellKey).filter(Boolean));
		for (const id of selected)
			if (!points[id]) points[id] = { rsrp: [], rsrq: [], sinr: [] };
		for (const id of Object.keys(points)) {
			const line = points[id];
			const cell = selected.has(id) && cells.find(item => cellKey(item) === id);
			if (cell) {
				line.cell = cell;
				const role = roles.get(id);
				if (role || line.role === 'neighbor') line.role = role;
			}
			for (const [key, , lo, hi] of SIGNALS) {
				const value = cell && inRange(cell[key], lo, hi) ? cell[key] : null;
				line[key].push(value == null ? null : [sample.time, value]);
			}
		}
	}
	const ids = Object.keys(points);
	const out = { cells: ids.map(id => ({ id, name: cellName(points[id].cell, points[id].role) || id })),
		rsrp: {}, rsrq: {}, sinr: {} };
	for (const id of ids) {
		out.rsrp[id] = points[id].rsrp;
		out.rsrq[id] = points[id].rsrq;
		out.sinr[id] = points[id].sinr;
	}
	return out;
}

function signalSegments(points, gap = 360) {
	const segments = [];
	let current = null, last = null;
	for (const point of points || []) {
		if (!point) { current = null; last = null; continue; }
		const time = point[0];
		if (!current || !Number.isSafeInteger(time) || (last != null && (time <= last || time - last > gap))) {
			current = [];
			segments.push(current);
			last = null;
		}
		current.push(point);
		last = time;
	}
	return segments;
}

function metricChart(samples, title, lo, hi, values, cells) {
	const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
	svg.setAttribute('viewBox', '-3 -4 606 136');
	svg.setAttribute('preserveAspectRatio', 'none');
	svg.setAttribute('style', 'display:block;width:100%;height:136px');
	svg.setAttribute('role', 'img');
	svg.setAttribute('aria-label', title + '，范围 ' + lo + ' 到 ' + hi);
	const palette = ['#168d87', '#c45d18', '#4a6fa5', '#8a5a9e'];
	const times = [];
	for (const sample of samples)
		if (Number.isSafeInteger(sample.time)) times.push(sample.time);
	const first = times.length ? Math.min(...times) : 0;
	const last = times.length ? Math.max(...times) : 0;
	const x = time => last > first ? 600 * (time - first) / (last - first) : 0;
	const y = value => 124 - (value - lo) * 120 / (hi - lo);
	function draw(tag, attrs) {
		const node = document.createElementNS(svg.namespaceURI, tag);
		for (const [k,v] of Object.entries(attrs)) node.setAttribute(k, v);
		svg.appendChild(node);
		return node;
	}
	const levels = [hi, Math.round((lo + hi) / 2), lo];
	for (const level of levels) {
		const line = y(level);
		draw('line', { x1:0, y1:line, x2:600, y2:line, stroke:'currentColor', opacity:0.14 });
	}
	cells.forEach((cell, index) => {
		const color = palette[index % palette.length];
		for (const segment of signalSegments(values[cell.id])) {
			const points = segment.map(point => [x(point[0]), y(point[1])]);
			if (points.length === 1) {
				draw('circle', { cx:points[0][0], cy:points[0][1], r:2.5, fill:color });
			} else if (points.length > 1) {
				draw('polyline', { points:points.map(point => point.join(',')).join(' '),
					stroke:color, 'stroke-width':2.5, 'stroke-linejoin':'round', fill:'none' });
			}
		}
	});
	const axis = E('div', { 'aria-hidden':'true', style:'display:flex;flex-direction:column;justify-content:space-between;align-items:flex-end;height:136px;font-size:13px;line-height:16px' },
		levels.map(level => E('span', {}, [String(level)])));
	const plot = E('div', { style:'display:grid;grid-template-columns:auto minmax(0,1fr);column-gap:8px;max-width:56rem;margin:auto' }, [axis, svg]);
	return E('div', {}, [plot, E('p', { 'style':'text-align:center' }, [
		cells.map(cell => cell.name).join(' · ')
	])]);
}

function seriesValues(samples, field, convert, valid) {
	return samples.map(sample => {
		const value = sample?.[field];
		return Number.isSafeInteger(sample.time) && valid(value) ? [sample.time, convert(value)] : null;
	});
}

function cellValue(cell, key, lo, hi) {
	const value = cell?.[key];
	return lo == null ? (value == null ? '—' : value) : (inRange(value, lo, hi) ? value : '—');
}

function radioTable(headings, records, columns) {
	const table = E('table', { 'class':'table', style:'display:table;white-space:nowrap' });
	function appendRow(tag, values) {
		const row = E('tr', { 'class':tag === 'th' ? 'tr table-titles' : 'tr', style:'display:table-row' });
		for (const value of values) {
			const cell = E(tag, { 'class':tag, style:'display:table-cell' });
			cell.textContent = value;
			row.appendChild(cell);
		}
		table.appendChild(row);
	}
	appendRow('th', headings);
	for (const record of records) appendRow('td', columns(record));
	return E('div', { style:'overflow-x:auto' }, [table]);
}

function cellTable(cells, carriers) {
	if (!Array.isArray(cells) || !cells.length) return E('p', {}, ['暂无小区采样']);
	return radioTable(['制式','角色','频段','ARFCN','PCI','RSRP (dBm)','RSRQ (dB)','SINR (dB)'], cells, cell => [
		cellValue(cell, 'rat'), roleName(cellRole(cell, carriers)) || '未确认',
		cellValue(cell, 'band'), cellValue(cell, 'arfcn'), cellValue(cell, 'pci'),
		cellValue(cell, 'rsrp', -156, -30), cellValue(cell, 'rsrq', -43, -1), cellValue(cell, 'sinr', -40, 60)
	]);
}

function carrierTable(snapshot) {
	if (!snapshot || !Array.isArray(snapshot.carriers)) return E('p', {}, ['暂未取得载波信息。']);
	if (!snapshot.carriers.length) return E('p', {}, ['当前未上报载波记录。']);
	const byKey = new Map();
	for (const cell of Array.isArray(snapshot.cells) ? snapshot.cells : []) {
		const key = cellKey(cell);
		if (key && !byKey.has(key)) byKey.set(key, cell);
	}
	const headings = ['制式','角色','频段','PCI','ARFCN','状态码','RSRP (dBm)','RSRQ (dB)','SINR (dB)'];
	return radioTable(headings, snapshot.carriers, carrier => {
		const cell = byKey.get(cellKey(carrier));
		const signal = (key, lo, hi) => cell ? cellValue(cell, key, lo, hi) : '未上报';
		return [
			cellValue(carrier, 'rat'), carrierName(carrier.role) || '未确认', cellValue(carrier, 'band'),
			cellValue(carrier, 'pci'), cellValue(carrier, 'arfcn'), String(cellValue(carrier, 'state')),
			signal('rsrp', -156, -30), signal('rsrq', -43, -1), signal('sinr', -40, 60)
		];
	});
}

function dailyTable(daily) {
	if (!Array.isArray(daily) || !daily.length) return E('p', {}, ['暂无按日观测记录。']);
	const table = E('table', { 'class':'table' }, [
		E('tr', { 'class':'tr table-titles' }, ['日期','接收','发送'].map(label => text('th', label)))
	]);
	for (const item of daily.slice(-31).reverse()) {
		table.appendChild(E('tr', { 'class':'tr' }, [
			text('td', item?.day ?? '—'),
			text('td', bytes(item?.rx)),
			text('td', bytes(item?.tx))
		]));
	}
	return E('div', { style:'overflow-x:auto' }, [table]);
}

function history(data) {
	if (data?.ready !== true || !Array.isArray(data.samples))
		return E('p', {}, ['暂无蜂窝历史数据']);
	const samples = data.samples.slice(-1440);
	const snapshot = latest(samples);
	const signals = series(samples);
	const coverage = data.period_from ?
		data.period_from + (data.period_start && data.period_from > data.period_start ?
			'（更早未保存）' : '') : '—';
	const output = [
		rows([['累计接收', bytes(data.rx)], ['累计发送', bytes(data.tx)],
			['今日接收', bytes(data.day_rx)], ['今日发送', bytes(data.day_tx)],
			['本账期接收', bytes(data.period_rx)], ['本账期发送', bytes(data.period_tx)],
			['账期', (data.period || '—') + (data.period_start ? '，自 ' + data.period_start : '')],
			['日记录覆盖', coverage],
			['保存状态', data.persistent ? '已保存过快照' : '仅内存，等待首次保存']]),
		E('p', {}, ['连续在线样本累计；未观测时段不补，用量以运营商账单为准。']),
		E('h4', {}, ['最近日用量']), dailyTable(data.daily),
		E('h4', {}, ['CSQ 信号']),
		E('p', {}, ['CSQ 为 2G/3G 指示，缺失不代表没有 NR/LTE 信号。']),
		chart(samples)
	];
	const cpu = seriesValues(samples, 'cpu', value => value,
		value => Number.isInteger(value) && value >= 0 && value <= 100);
	const temperatures = [
		{ id:'soc', name:'SoC', field:'soc_mc' },
		{ id:'md', name:'5G 基带', field:'md_5g_mc' }
	].map(item => ({ ...item, points: seriesValues(samples, item.field, value => value / 1000,
		value => Number.isInteger(value) && value >= -40000 && value <= 150000) }))
		.filter(item => item.points.some(Boolean));
	output.push(E('h4', {}, ['CPU 使用率（%）']));
	output.push(cpu.some(Boolean) ?
		metricChart(samples, 'CPU 使用率', 0, 100, { cpu }, [{ id:'cpu', name:'整机 CPU' }]) :
		E('p', {}, ['暂无有效 CPU 使用率采样；需要两次采样建立基线。']));
	output.push(E('h4', {}, ['温度（°C）']));
	if (temperatures.length) {
		const values = {};
		for (const item of temperatures) values[item.id] = item.points;
		output.push(metricChart(samples, '温度', -40, 150, values, temperatures));
	} else {
		output.push(E('p', {}, ['暂无有效温度采样。']));
	}
	output.push(E('h4', {}, ['小区信号']));
	if (!snapshot) {
		output.push(E('p', {}, ['暂无小区信号采样。']));
		return E('div', {}, output);
	}
	output.push(E('p', {}, ['最近采样 ' + timeText(snapshot.time) + '，缺失值不绘制。']));
	output.push(E('h4', {}, ['检测到的小区']), cellTable(snapshot.cells, snapshot.carriers));
	output.push(E('h4', {}, ['载波聚合']), carrierTable(snapshot));
	for (const [key, title, lo, hi] of SIGNALS) {
		const values = signals[key];
		const has = signals.cells.some(cell => Array.isArray(values[cell.id]) && values[cell.id].some(Boolean));
		output.push(E('h4', {}, [title]));
		output.push(has ? metricChart(samples, title, lo, hi, values, signals.cells) :
			E('p', {}, ['暂无有效 ' + title + ' 采样。']));
	}
	return E('div', {}, output);
}

return baseclass.extend({
	bytes, points, board, rows, series, latest, cellKey, cellRole, roleName, carrierName,
	cellTable, carrierTable, dailyTable, signalSegments, history,
	render() {
		const power = E('div', { 'class':'rg-sensors' });
		const usage = E('div', { 'class':'rg-history' });
		let active;
		function refresh() {
			if (!active) active = Promise.all([
				L.resolveDefault(sensors(), null).then(v => board(v, power)),
				L.resolveDefault(stats(), null).then(v => usage.replaceChildren(history(v)))
			]).finally(() => { active = null; });
			return active;
		}
		poll.add(refresh, 30);
		refresh();
		return E('section', { 'class':'cbi-section' }, [
			E('h3', {}, ['信号与流量']), usage, E('h3', {}, ['温度与供电']), power
		]);
	}
});
