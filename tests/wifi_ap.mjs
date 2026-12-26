import assert from 'node:assert/strict'
import { apWifiDetails, apWifiSnapshot, apStatusText } from '../firmware/packages/rg500l-webui/frontend/src/data/apWifi.ts'

let previous, sequence = 0
const stamp = data => {
  const next = JSON.stringify(data)
  if (next !== previous) { previous = next; sequence++ }
  return sequence
}
const t = (key, values = {}) => key.replace(/\{(\w+)\}/g, (_, k) => String(values[k]))
const time = () => '12:34:56'
const four = { device: 'phy0-ap0', ssid: 'test-2g', channel: 7, frequency: 2442, stations: [] }
const five = { device: 'phy1-ap0', ssid: 'test-5g', channel: 36, frequency: 5180,
  settings: { power_dbm: 23, encryption: 'psk2+ccmp', isolation: false, broadcast: true, country: 'AU',
    filter: { policy: 'allow', macs: ['02:00:00:00:00:22'] } },
  stations: [{ mac: '02:00:00:00:00:AA', signal: -56, connected_seconds: 360, rx_kbps: 6000, tx_kbps: 24000 }] }
const incoming = { address: '192.0.2.1', available: true, stale: false, updated_at: 100, radios: [five, four] }
const hints = { '02:00:00:00:00:aa': { name: 'test-client', ipaddrs: ['192.0.2.2'] } }
const snap = apWifiSnapshot(incoming, hints, stamp)
assert.deepEqual(snap.index.bands.map(b => [b.id, b.configurable]), [['2g', false], ['5g', false]])
const config = apWifiDetails(snap, five.device).configs[0]
assert.equal(config.ssid, five.ssid)
assert.equal(config.channel, '36')
assert.equal(config.txpower, 23)
assert.equal(config.encryption, 'psk2')
assert.equal(config.broadcast, true)
assert.equal(config.isolation, false)
assert.equal(config.has_password, false)
assert.deepEqual(config.access.allow, [{ mac: '02:00:00:00:00:22', note: '' }])
const original = apWifiDetails(snap, four.device).configs[0]
assert.equal(original.broadcast, null)
assert.equal(original.isolation, null)
assert.equal(original.txpower, null)
assert.equal(original.encryption, '')
assert.equal(original.access, undefined)
assert.throws(() => apWifiDetails(snap, 'missing'))
const status = apStatusText(snap.index.ap, five.device, t, time)
for (const v of ['1 台关联设备','test-client','192.0.2.2','02:00:00:00:00:AA','-56 dBm','6.0 / 24.0 Mbps','6 分钟']) assert.ok(status.includes(v), v)
assert.ok(!apStatusText(snap.index.ap, four.device, t, time).includes('test-client'))
const second = apWifiSnapshot({ ...incoming, stale: true, radios: [{ ...five, stations: [] },four] }, hints, stamp)
assert.equal(second.index.revision, snap.index.revision)
assert.match(apStatusText(second.index.ap, five.device, t, time), /已过期/)
assert.match(apStatusText(second.index.ap, five.device, t, time), /0 台/)
const multiple = apWifiSnapshot({ ...incoming, radios: [four,{...four, device:'phy0-ap1', ssid:'guest'}] }, {}, stamp)
assert.deepEqual(multiple.index.bands[0].interfaces,['phy0-ap0','phy0-ap1'])
const empty = apWifiSnapshot({ ...incoming, radios: [] }, {}, stamp)
assert.equal(empty.index.available, false)
assert.match(apStatusText(empty.index.ap, '', t, time), /未报告无线接口/)
const waiting = apWifiSnapshot({ ...incoming, available: false }, {}, stamp)
assert.match(apStatusText(waiting.index.ap, '', t, time), /等待/)
assert.equal(waiting.configs.length, 0)
console.log('PASS original Wi-Fi adapter — bands, interfaces, fields, per-radio clients, ACL separation, legacy, empty and stale reports')
