import subprocess
import unittest

from firmware import HERE


class Metrics(unittest.TestCase):
    def test_signal_gaps_and_counters(self):
        path = HERE / "packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/metrics.js"
        subprocess.run(["node", "-", path], input=r"""
const assert = require('node:assert/strict');
const src = require('node:fs').readFileSync(process.argv[2], 'utf8');
const E = (tag, attrs, children) => ({ tag, children:children || [], open:false,
    appendChild(node) { this.children.push(node); }, replaceChildren(...nodes) { this.children=nodes; } });
const document = { createElementNS(ns, tag) {
    return { tag, namespaceURI:ns, attrs:{}, children:[], textContent:'',
        setAttribute(key, value) { this.attrs[key] = value; },
        appendChild(node) { this.children.push(node); } };
} };
let requests=0, scheduled, sensorData=null;
const metrics = new Function('baseclass','rpc','E','poll','L','document',src)(
    {extend:x=>x}, {declare:spec=>()=>{ requests++; return Promise.resolve(spec.method==='sensors' ? sensorData : {}); }}, E,
    {add:fn=>{ scheduled=fn; }}, {resolveDefault:promise=>promise}, document);
const card = metrics.render();
assert.equal(requests, 2);
const tablePairs = table => table.children.map(row => [row.children[0].children[0], row.children[1].textContent]);
async function checkSensorPoll() {
    await scheduled();
    assert.equal(requests, 2);
    assert.equal(card.children[1].children[0].children[0], '暂无蜂窝历史数据');
    const power = card.children[3];
    const [main, details] = power.children;
    const [summary, extra] = details.children;
    assert.equal(details.tag, 'details');
    assert.equal(summary.tag, 'summary');
    assert.equal(main.children[0].children[0], '暂无有效温度或电压读数');
    assert.equal(details.hidden, true);
    sensorData = { soc_mc:41000, board_mc:0, pmic_mc:42500, nrpa_ntc_mc:31000, ltepa_ntc_mc:32000,
        rf_ntc_mc:33000, pmic_vcore_mc:40100, pmic_vproc_mc:40200, pmic_vgpu_mc:40300,
        cpu_little0_mc:41000, cpu_little1_mc:42000, cpu_little2_mc:43000, cpu_little3_mc:44000,
        gpu0_mc:39000, gpu1_mc:39100, dramc_mc:40000, mmsys_mc:41000,
        md_5g_mc:34690, md_4g_mc:33330, md_3g_mc:32670, voltage_mv:3720 };
    await scheduled();
    assert.equal(details.open, false);
    assert.equal(details.hidden, false);
    assert.equal(summary.textContent, '更多温度（14项）');
    assert.deepEqual(tablePairs(main.children[0]), [
        ['SoC','41.0 °C'],['NTC1（SoC/DRAM）','0.0 °C'],['PMIC','42.5 °C'],['NTC2（NR PA）','31.0 °C'],
        ['NTC3（LTE PA）','32.0 °C'],['NTC4（RF）','33.0 °C'],['供电电压','3.720 V']
    ]);
    assert.deepEqual(tablePairs(extra.children[0]), [
        ['PMIC Vcore','40.1 °C'],['PMIC Vproc','40.2 °C'],['PMIC Vgpu','40.3 °C'],['CPU 0','41.0 °C'],
        ['CPU 1','42.0 °C'],['CPU 2','43.0 °C'],['CPU 3','44.0 °C'],['GPU 0','39.0 °C'],['GPU 1','39.1 °C'],
        ['DRAM 控制器','40.0 °C'],['多媒体','41.0 °C'],['5G 基带','34.7 °C'],['4G 基带','33.3 °C'],['3G 基带','32.7 °C']
    ]);
    details.open = true;
    sensorData = { voltage_mv:3710, gpu1_mc:38800, aux_mc:-1250, pmic_mc:-273150, bad_mc:'NA' };
    await scheduled();
    assert.equal(power.children[1].open, true);
    assert.equal(summary.textContent, '更多温度（2项）');
    assert.deepEqual(tablePairs(main.children[0]), [['供电电压','3.710 V']]);
    assert.deepEqual(tablePairs(extra.children[0]), [['GPU 1','38.8 °C'],['aux','-1.3 °C']]);
    sensorData = { voltage_mv:0 };
    await scheduled();
    assert.equal(details.hidden, true);
    assert.equal(main.children[0].children[0], '暂无有效温度或电压读数');
    sensorData = { gpu1_mc:39400 };
    await scheduled();
    assert.equal(power.children[1].open, true);
    assert.equal(main.children.length, 0);
    details.open = false;
    await scheduled();
    assert.equal(power.children[1].open, false);
}
checkSensorPoll().catch(error => { console.error(error); process.exitCode = 1; });
assert.equal(metrics.bytes('0'),'0 B');
assert.equal(metrics.bytes('18446744073709551615'),'16384.00 PiB');
assert.equal(metrics.bytes('1048576'),'1.00 MiB');
for (const raw of ['',-1,undefined,'NaN','-5','x']) assert.equal(metrics.bytes(raw),'—');
const sample=(time,csq,valid=true,rat='11')=>({ time,csq,valid,rat });
const segments=metrics.points([sample(10,0,false),sample(40,31),sample(70,-1),
    sample(100,8),sample(130,15,false),sample(160,12,true,'7'),sample(250,8,true,'7')]);
assert.deepEqual(segments.map(s=>s.length),[2,1,1,1,1]);
assert.equal(segments[0][0][1],124);
assert.equal(segments[0][1][1],0);

const samples = [
 { time:1000, cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:-100, rsrq:-10, sinr:0 }] },
 { time:1300, cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:-110 }] },
 { time:1600, cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:0, rsrq:0, sinr:0 }] }
];
const sig = metrics.series(samples);
assert.deepEqual(sig.cells.map(c=>c.name), ['LTE PCI 1 @100']);
assert.deepEqual(sig.rsrp['LTE:1:100'], [[1000,-100],[1300,-110],null]);
assert.deepEqual(sig.rsrq['LTE:1:100'], [[1000,-10],null,null]);
assert.deepEqual(sig.sinr['LTE:1:100'], [[1000,0],null,[1600,0]]);
assert.equal(metrics.latest(samples).time, 1600);

const ca = metrics.series([
 { time:10, cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:-90 },
                   { rat:'NR', pci:2, arfcn:200, rsrp:-80 }],
   carriers:[{ rat:'LTE', role:'PCC', band:3, pci:1, arfcn:100 },
             { rat:'NR', role:'SCC', band:78, pci:2, arfcn:200 }] }
]);
assert.deepEqual(ca.cells.map(c=>c.name), ['LTE 服务小区 PCI 1 @100']);
assert.deepEqual(ca.rsrp['LTE:1:100'], [[10,-90]]);
const noCA = metrics.series([{ time:10, cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:-90 }], carriers:[] }]);
assert.deepEqual(noCA.cells.map(c=>c.name), ['LTE PCI 1 @100']);

const switched = metrics.series([
 { time:0, cells:[{ rat:'LTE', pci:1, arfcn:100, role:'serving', rsrp:-90 }] },
 { time:300, cells:[{ rat:'LTE', pci:2, arfcn:200, role:'serving', rsrp:-80 }] },
 { time:600, cells:[{ rat:'LTE', pci:2, arfcn:200, role:'serving', rsrp:-85 }] }
]);
assert.deepEqual(switched.cells.map(c=>c.name),
    ['LTE 服务小区 PCI 1 @100', 'LTE 服务小区 PCI 2 @200']);
assert.deepEqual(switched.rsrp['LTE:1:100'], [[0,-90], null, null]);
assert.deepEqual(switched.rsrp['LTE:2:200'], [[300,-80],[600,-85]]);
const samePci = metrics.series([
 { time:0, cells:[{ rat:'LTE', pci:1, arfcn:100, role:'serving', rsrp:-90 }] },
 { time:300, cells:[{ rat:'LTE', pci:1, arfcn:200, role:'serving', rsrp:-80 }] }
]);
assert.deepEqual(samePci.cells.map(c=>c.id), ['LTE:1:100', 'LTE:1:200']);
assert.equal(metrics.cellKey({ rat:'LTE', pci:1, arfcn:0 }), 'LTE:1:0');
assert.equal(metrics.cellKey({ rat:'LTE', pci:1 }), null);
const zeroArfcn = metrics.series([{ time:0,
    cells:[{ rat:'LTE', pci:1, arfcn:0, role:'serving', rsrp:-90 }] }]);
assert.deepEqual(zeroArfcn.cells.map(c=>c.name), ['LTE 服务小区 PCI 1 @0']);
const zeroTable = metrics.cellTable([{ rat:'LTE', pci:1, arfcn:0, rsrp:-90 }]);
assert.equal(zeroTable.children[0].children[1].children[3].textContent, 0);
const missingTable = metrics.cellTable([{ rat:'LTE', pci:1, rsrp:-90 }],
    [{ rat:'LTE', role:'PCC', pci:1, arfcn:0 }]);
assert.equal(missingTable.children[0].children[1].children[3].textContent, '—');
assert.equal(missingTable.children[0].children[1].children[1].textContent, '未确认');
assert.deepEqual(metrics.series([{ time:0,
    cells:[{ rat:'LTE', pci:1, rsrp:-90 }],
    carriers:[{ rat:'LTE', role:'PCC', pci:1, arfcn:0 }] }]).cells, []);
assert.deepEqual(metrics.signalSegments([[0,1],[300,2],[1000,3],[900,4],[1200,5]]),
    [[[0,1],[300,2]], [[1000,3]], [[900,4],[1200,5]]]);
assert.deepEqual(metrics.signalSegments([[0,1],null,[300,2]]), [[[0,1]], [[300,2]]]);

const table = metrics.cellTable([{ rat:'LTE', pci:1, arfcn:100, rsrp:0, rsrq:-5, sinr:7 }]);
assert.deepEqual(table.children[0].children[1].children.map(c=>c.textContent),
    ['LTE','未确认','—',100,1,'—',-5,7]);
const withRole = metrics.cellTable([{ rat:'LTE', pci:1, arfcn:100, rsrp:-90 }],
    [{ rat:'LTE', role:'PCC', pci:1, arfcn:100 }]);
assert.equal(withRole.children[0].children[1].children[1].textContent, '服务小区');
const carriers = metrics.carrierTable({
 cells:[{ rat:'LTE', pci:1, arfcn:100, rsrp:-90 }],
 carriers:[{ rat:'LTE', role:'PCC', band:3, pci:1, arfcn:100, state:1 }]
});
assert.deepEqual(carriers.children[0].children[1].children.map(c=>c.textContent),
    ['LTE','主载波（PCC）',3,1,100,'1',-90,'—','—']);
assert.equal(metrics.carrierTable({cells:[], carriers:[]}).children[0], '当前未上报载波记录。');
assert.equal(metrics.carrierTable({cells:[]}).children[0], '暂未取得载波信息。');
const carrierOnly = [
 { time:0, cells:[{ rat:'NR', pci:677, arfcn:620640, role:'serving', rsrp:-90 }] },
 { time:300, cells:[], carriers:[
   { rat:'NR', role:'PCC', band:78, pci:677, arfcn:620640, state:1 },
   { rat:'NR', role:'SCC', band:78, pci:677, arfcn:627264, state:1 } ] }
];
const carrierSnapshot = metrics.latest(carrierOnly.concat([{ time:600, csq:0 }]));
assert.deepEqual(carrierSnapshot.cells, []);
assert.equal(carrierSnapshot.time, 300);
assert.equal(carrierSnapshot.carriers.length, 2);
const carrierRows = metrics.carrierTable(carrierSnapshot);
assert.equal(carrierRows.children[0].children.length, 3);
assert.equal(carrierRows.children[0].children[0].children[5].textContent, '状态码');
assert.deepEqual(carrierRows.children[0].children[1].children.map(c=>c.textContent),
    ['NR','主载波（PCC）',78,677,620640,'1','未上报','未上报','未上报']);
const unmatched = metrics.carrierTable({
    cells:[{ rat:'NR', pci:677, arfcn:620640, rsrp:-90 }],
    carriers:[{ rat:'NR', role:'PCC', band:78, pci:677, arfcn:620640 },
              { rat:'NR', role:'SCC', band:78, pci:677, arfcn:627264, state:2 }]
});
const unmatchedRows = unmatched.children[0].children.slice(1)
    .map(row => row.children.map(cell => cell.textContent));
assert.deepEqual(unmatchedRows[1].slice(6), ['未上报','未上报','未上报']);
assert.equal(unmatchedRows[1][1], '辅载波（SCC）');
assert.equal(unmatchedRows[1][5], '2');
const unknown = metrics.cellTable([{ rat:'NR', pci:44, arfcn:200, rsrp:-119 }],
    [{ rat:'NR', role:'PCC', pci:677, arfcn:620640 }]);
assert.equal(unknown.children[0].children[1].children[1].textContent, '未确认');
assert(!unknown.children[0].children[1].children.some(cell => cell.textContent === '邻区'));
assert.equal(metrics.roleName('serving'), '服务小区');
assert.equal(metrics.roleName('secondary'), '辅载波');
const neighbor = { rat:'NR', pci:44, arfcn:627264, role:'neighbor', rsrp:-109 };
const unclassified = { rat:'NR', pci:44, arfcn:200, rsrp:-119 };
assert.equal(metrics.roleName(metrics.cellRole(neighbor)), '邻区');
assert.equal(metrics.cellRole({ ...neighbor, rat:'LTE' }, []), null);
assert.equal(metrics.cellRole({ ...neighbor, arfcn:undefined }, []), null);
for (const [caRole, expected] of [['PCC','serving'], ['SCC','secondary']])
    assert.equal(metrics.cellRole(neighbor, [{ ...neighbor, role:caRole }]), expected);
const neighborSample = { time:10, cells:[unclassified, neighbor], carriers:[] };
const measured = metrics.series([neighborSample]);
assert.deepEqual(measured.cells.map(c=>c.name), ['NR PCI 44 @200', 'NR 邻区 PCI 44 @627264']);
assert.deepEqual(measured.rsrp['NR:44:200'], [[10,-119]]);
assert.deepEqual(measured.rsrp['NR:44:627264'], [[10,-109]]);
const later = metrics.series([neighborSample, { time:20, cells:[{ ...neighbor, role:undefined }] }]);
assert.equal(later.cells.find(c=>c.id==='NR:44:627264').name, 'NR PCI 44 @627264');
assert.equal(metrics.carrierName('SCC'), '辅载波（SCC）');
assert.equal(metrics.carrierTable({ cells:[], carriers:[{ rat:'NR', role:'x', pci:1, arfcn:2 }] })
    .children[0].children[1].children[1].textContent, '未确认');
const carrierSeries = metrics.series(carrierOnly);
assert.deepEqual(carrierSeries.rsrp['NR:677:620640'], [[0,-90], null]);
const daily = metrics.dailyTable([{ day:'2026-12-23', rx:'1024', tx:'2048' }]);
assert.deepEqual(daily.children[0].children[1].children.map(c=>c.textContent),
    ['2026-12-23','1.00 KiB','2.00 KiB']);
const ready = metrics.history({ ready:true, rx:'0', tx:'0', day:'2026-12-23',
    day_rx:'0', day_tx:'0', period:'2026-12', period_rx:'0', period_tx:'0',
    billing:31, persistent:false, daily:[], samples:[] });
assert.equal(ready.children[0].tag, 'table');
const texts = node => typeof node === 'string' ? [node] : [
    ...(node.textContent != null ? [node.textContent] : []),
    ...(node.children || []).flatMap(texts)
];
assert(texts(ready).includes('CSQ 为 2G/3G 指示，缺失不代表没有 NR/LTE 信号。'));
const usageRows = [
 { time:1000, csq:20, rat:'11', valid:true, cpu:50, soc_mc:41000, md_5g_mc:35000 },
 { time:1030, csq:20, rat:'11', valid:true, cpu:75, soc_mc:42000, md_5g_mc:null },
 { time:1060, csq:20, rat:'11', valid:true, cpu:null, soc_mc:null, md_5g_mc:null }
];
const usage = metrics.history({ ready:true, rx:'0', tx:'0', day:'2026-12-23',
    day_rx:'0', day_tx:'0', period:'2026-12', period_rx:'0', period_tx:'0',
    billing:31, persistent:true, daily:[], samples:usageRows });
const usageTexts = texts(usage);
assert(usageTexts.includes('CPU 使用率（%）'));
assert(usageTexts.some(value => String(value).includes('整机 CPU')));
assert(usageTexts.includes('温度（°C）'));
assert(usageTexts.some(value => String(value).includes('SoC') && String(value).includes('5G 基带')));
const emptyUsage = metrics.history({ ready:true, rx:'0', tx:'0', day:'2026-12-23',
    day_rx:'0', day_tx:'0', period:'2026-12', period_rx:'0', period_tx:'0',
    billing:31, persistent:true, daily:[], samples:[{ time:1, csq:20, rat:'11', valid:true }] });
assert(texts(emptyUsage).includes('暂无有效 CPU 使用率采样；需要两次采样建立基线。'));
assert(texts(emptyUsage).includes('暂无有效温度采样。'));
""", check=True, text=True)
