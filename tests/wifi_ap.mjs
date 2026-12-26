import assert from 'node:assert/strict'
import { apChanges, apWifiDetails, apWifiSnapshot } from '../firmware/packages/rg500l-webui/frontend/src/data/apWifi.ts'

const station = { mac: '02:00:00:00:00:AA', signal: -56, connected_seconds: 360, rx_kbps: 6000, tx_kbps: 24000 }
const radio = { device: 'phy1-ap0', ssid: 'five', channel: 36, frequency: 5180,
  settings: { power_dbm: 23, encryption: 'psk2+ccmp', isolation: false, broadcast: true, country: 'AU' }, stations: [station] }
const report = { address: '192.0.2.1', available: true, stale: false, updated_at: 100, radios: [radio] }
const hints = { '02:00:00:00:00:aa': { name: 'test-client', ipaddrs: ['192.0.2.2'] } }
const snapshot = (r, cfg, writable) => apWifiSnapshot(r, hints, () => 1, cfg, writable)
const observed = snapshot(report)
assert.equal(observed.index.bands[0].configurable, false)
const original = apWifiDetails(observed, radio.device).configs[0]
assert.equal(original.encryption, 'psk2')
assert.equal(original.txpower, 23)
assert.equal(original.has_password, false)

const cfg = { ...original, observed: false, interface: 'five', runtime: radio.device, txpower: null, channel: 'auto' }
const disabled = { ...cfg, interface: 'two', band: '2g', runtime: null, enabled: false }
const config = { revision: 'first', configs: [disabled, cfg] }
const current = snapshot(report, config, true)
assert.deepEqual(current.index.bands.map(b => [b.id, b.configurable]), [['2g', true], ['5g', true]])
assert.deepEqual(current.index.ap.stations.five, [{ ...station, name: 'test-client', addresses: ['192.0.2.2'] }])
assert.deepEqual(current.index.ap.stations.two, [])
assert.equal(apWifiDetails(current, 'two').configs[0].enabled, false)
assert.deepEqual(apChanges({ ...cfg, ssid: 'new' }, cfg), { ssid: 'new' })
assert.deepEqual(apChanges({ ...cfg, encryption: 'none', password: 'discard' }, cfg), { encryption: 'none' })
assert.deepEqual(apChanges({ ...cfg, txpower: null }, { ...cfg, txpower: 23 }), { txpower: null })
assert.equal(snapshot(report, config, false).index.bands[0].configurable, false)
const stale = snapshot({ ...report, stale: true, radios: [{ ...radio, stations: [] }] }, config, true)
assert.equal(stale.index.revision, current.index.revision)
assert.equal(stale.index.ap.stale, true)
assert.deepEqual(stale.index.ap.stations.five, [])
assert.equal(snapshot({ ...report, available: false }, config, true).index.available, true)
assert.equal(snapshot({ ...report, available: false }).index.available, false)
assert.throws(() => apWifiDetails(current, 'missing'))
console.log('PASS Wi-Fi settings, changed fields, disabled radios, permissions and per-interface clients')
