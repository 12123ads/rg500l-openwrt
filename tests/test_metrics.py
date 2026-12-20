import subprocess
import unittest

from firmware import HERE


class Metrics(unittest.TestCase):
    def test_signal_gaps_and_counters(self):
        path = HERE / "packages/luci-app-rg500l/files/www/luci-static/resources/rg500l/metrics.js"
        subprocess.run(["node", "-", path], input=r"""
const assert = require('node:assert/strict');
const src = require('node:fs').readFileSync(process.argv[2], 'utf8');
const E = (tag, attrs, children) => ({ tag, children:children || [],
    appendChild(node) { this.children.push(node); }, replaceChildren(node) { this.children=[node]; } });
let requests=0, scheduled;
const metrics = new Function('baseclass','rpc','E','poll','L',src)(
    {extend:x=>x}, {declare:()=>()=>{ requests++; return Promise.resolve({}); }}, E,
    {add:fn=>{ scheduled=fn; }}, {resolveDefault:promise=>promise});
const card = metrics.render();
assert.equal(requests, 2);
scheduled().then(() => {
    assert.equal(requests, 2);
    assert.equal(card.children[1].children[0].children[0], '暂无蜂窝历史数据');
    assert.equal(card.children[3].children[0].children[0], '暂无有效温度或电压读数');
});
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
const modem=metrics.board({md_5g_mc:34690,md_4g_mc:33330,md_3g_mc:32670,gpu1_mc:32000}).children;
assert.deepEqual(modem.map(r=>r.children[1].textContent),['32.0 °C','34.7 °C','33.3 °C','32.7 °C']);
assert.equal(metrics.board({voltage_mv:0,pmic_mc:-273150}).tag,'p');
const rows=metrics.board({voltage_mv:3720,soc_mc:41200,board_mc:0}).children;
assert.deepEqual(rows.map(r=>r.children[1].textContent),['41.2 °C','0.0 °C','3.720 V']);
""", check=True, text=True)
