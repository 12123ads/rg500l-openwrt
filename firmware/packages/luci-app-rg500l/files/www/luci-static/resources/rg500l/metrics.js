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

function board(data) {
	const readings = [];
	for (const [key, title] of [
		['soc', 'SoC'], ['board', '主板'], ['pmic', 'PMIC'], ['pmic_vcore', 'PMIC Vcore'],
		['pmic_vproc', 'PMIC Vproc'], ['pmic_vgpu', 'PMIC Vgpu'], ['nrpa_ntc', 'NR PA'],
		['ltepa_ntc', 'LTE PA'], ['rf_ntc', '射频'], ['cpu_little0', 'CPU 0'],
		['cpu_little1', 'CPU 1'], ['cpu_little2', 'CPU 2'], ['cpu_little3', 'CPU 3'],
		['gpu0', 'GPU 0'], ['gpu1', 'GPU 1'], ['dramc', 'DRAM 控制器'], ['mmsys', '多媒体'],
		['md_5g', '5G 基带'], ['md_4g', '4G 基带'], ['md_3g', '3G 基带']
	]) {
		const temp = data?.[key + '_mc'];
		if (Number.isInteger(temp) && temp >= -40000 && temp <= 150000)
			readings.push([title, (temp / 1000).toFixed(1) + ' °C']);
	}
	const voltage = data?.voltage_mv;
	if (Number.isInteger(voltage) && voltage >= 2500 && voltage <= 6000)
		readings.push(['供电电压', (voltage / 1000).toFixed(3) + ' V']);
	return readings.length ? rows(readings) : E('p', {}, ['暂无有效温度或电压读数']);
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
	if (!segments.length) return E('p', {}, ['等待有效信号采样']);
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

function history(data) {
	if (data?.ready !== true || !Array.isArray(data.samples))
		return E('p', {}, ['暂无蜂窝历史数据']);
	const samples = data.samples.slice(-120);
	return E('div', {}, [
		rows([['累计接收', bytes(data.rx)], ['累计发送', bytes(data.tx)],
			['保存状态', data.persistent ? '已保存过快照' : '仅内存，等待首次保存']]),
		E('p', {}, ['按连续在线样本统计，用量以运营商账单为准。']),
		E('h4', {}, ['信号强度 · CSQ']), chart(samples)
	]);
}

return baseclass.extend({
	bytes, points, board,
	render() {
		const power = E('div', { 'class':'rg-sensors' });
		const usage = E('div', { 'class':'rg-history' });
		let active;
		function refresh() {
			if (!active) active = Promise.all([
				L.resolveDefault(sensors(), null).then(v => power.replaceChildren(board(v))),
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
