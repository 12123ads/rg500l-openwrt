import test from 'node:test'
import assert from 'node:assert/strict'
import { deviceName, overview, rates } from '../src/data/overview.ts'

test('device name is plain text with a model fallback', () => {
  for (const value of [undefined, null, 42, {}, '   '])
    assert.equal(deviceName(value), 'RG500L-EU')
  for (const value of ['RG500L', 'my-router', 'a'.repeat(240), '<b>device</b>'])
    assert.equal(deviceName(' ' + value + ' '), value)
})

test('load, memory, signal and radio use board units', () => {
  const info = { load: [65535], memory: { total: 100, available: 25 }, uptime: 0 }
  const data = overview({ kernel: '6.18.67' }, info, { rat: 11, csq: '0' }, { up: true })
  assert.equal(data.load, '1.00')
  assert.equal(data.memory, '75%')
  assert.equal(data.rat, '5G NR')
  assert.equal(data.csq, '0')
  assert.equal(data.online, false)
  for (const csq of ['', ' ', 99, null, undefined, -1, 32, false])
    assert.equal(overview({}, {}, { csq }, {}).csq, '—')
  for (const available of [-1, 101, undefined, null])
    assert.equal(overview({}, { memory: { total: 100, available } }, {}, {}).memory, '—')
  assert.equal(overview({}, { memory: { total: 0, available: 0 } }, {}, {}).memory, '—')
  assert.equal(overview({}, {}, {}, {}).load, '—')
})

const base = 2n ** 60n
const first = { online: true, device: 'ccmni3', uptime: 10, time: 5000, rx: String(base), tx: '5' }
const next = { ...first, uptime: 15, time: 10000, rx: String(base + 625000n), tx: '125005' }
const gap = { down: null, up: null }

test('interface rates use exact deltas, bits and real elapsed time', () => {
  assert.deepEqual(rates(first, next), { down: 1000000, up: 200000 })
  assert.deepEqual(rates(first, { ...next, time: 7500 }), { down: 2000000, up: 400000 })
  assert.deepEqual(rates(first, { ...first, time: 10000 }), { down: 0, up: 0 })
})

test('a discontinuity never bridges two samples', () => {
  assert.deepEqual(rates(null, next), gap)
  for (const change of [{ device: '' }, { device: 'ccmni5' }, { online: false },
    { uptime: 0 }, { rx: '0' }, { tx: '4' }, { rx: '' }, { tx: '-1' },
    { rx: '0xff' }, { time: 5000 }, { time: 4000 }, { time: NaN }])
    assert.deepEqual(rates(first, { ...next, ...change }), gap)
  for (const change of [{ online: false }, { rx: '' }, { uptime: NaN }])
    assert.deepEqual(rates({ ...first, ...change }, next), gap)
})
