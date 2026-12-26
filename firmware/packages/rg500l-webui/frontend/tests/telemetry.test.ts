import assert from 'node:assert/strict'
import test, { after } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

interface MetricView { text: string; unit: string }
interface FieldView { key: string; label: string; value: MetricView }
interface CarrierView {
  key: string; slot: number; active: boolean | null; configured: boolean; state: string
  fields: { key: string; value?: MetricView }[]
}
interface TableView { rows: { key: string; values: Record<string, MetricView> }[] }
interface View {
  carriers: CarrierView[]; carrierSlots: CarrierView[]; configuredCarriers: CarrierView[]
  inactiveCarrierCount: number; connectionSummary: FieldView[]
  signals: { key: string; title: string; fields: FieldView[] }[]
  serving: { rows: unknown[] }
  rx: { key: string; title: string; rows: { key: string; values: Record<string, MetricView> }[] }[]
  measurements: { key: string; title: string; fields: FieldView[] }[]
  tddTable: TableView; macTable: TableView; countersTable: TableView
  csi: FieldView[]
  neighbors: TableView
}

// The frontend sources use extensionless imports, so Node alone cannot load
// them. Vite's SSR loader runs the same modules the browser builds.
const server = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false, appType: 'custom', logLevel: 'silent',
  server: { middlewareMode: true },
})
// One unchecked cast at Vite's untyped module boundary; the assertions below
// are the runtime checks.
const { cellularMetrics } = await server.ssrLoadModule('/src/native/telemetry.ts') as {
  cellularMetrics: (radio: unknown, registration: unknown, context?: unknown) => unknown
}
const { metricsView } = await server.ssrLoadModule('/src/data/metrics.ts') as {
  metricsView: (snapshot: unknown, elapsed?: number) => View
}
const { connectionLayout } = await server.ssrLoadModule('/src/data/metricsLayout.ts') as {
  connectionLayout: (fields: FieldView[]) => { groups: { key: string; fields: FieldView[] }[] }
}
interface WanQosView { qci: number | null; qciLabel: string; down: number | null; up: number | null; visible: boolean }
const { wanQos, sameEpoch } = await server.ssrLoadModule('/src/data/liveQos.ts') as {
  wanQos: (context: unknown, system: unknown, link: unknown, rat: number | undefined) => WanQosView
  sameEpoch: (reference: unknown, candidate: unknown) => boolean
}
interface OperatorView { name?: unknown; plmn?: unknown; mcc?: unknown; mnc?: unknown; generation?: string | null; stamp?: number }
const { operatorDisplay, operatorPlmn, operatorServing, resetOperatorNames } = await server.ssrLoadModule('/src/data/operator.ts') as {
  operatorDisplay: (serving: OperatorView | null, ...candidates: (OperatorView | null)[]) => string
  operatorPlmn: (source: OperatorView | null) => string | null
  operatorServing: (sources: (OperatorView | null)[]) => OperatorView | null
  resetOperatorNames: () => void
}
const { quotaData } = await server.ssrLoadModule('/src/native/quota.ts') as {
  quotaData: (q: Record<string, unknown> | null, s: Record<string, unknown> | null) => Record<string, any> | null
}
interface SlotObservation { boot: string; generation: string; stamp: number; ttl: number; fresh?: number; data: Record<string, unknown> }
interface SlotView {
  value: { value: SlotObservation | null }
  recent: { value: boolean }
  age: { value: number }
  accept: (next: SlotObservation | null, deviceNow: number, started: number) => void
  clear: () => void
}
interface FakeClock {
  time: number
  now(): number
  schedule(fn: () => void, ms: number): number
  cancel(id: number): void
  advance(ms: number): void
}
const { createObservation } = await server.ssrLoadModule('/src/native/live.ts') as {
  createObservation: (clock: FakeClock) => SlotView
}
class TestClock implements FakeClock {
  time = 0
  private next = 1
  private timers: { id: number; at: number; fn: () => void }[] = []
  now() { return this.time }
  schedule(fn: () => void, ms: number) {
    const id = this.next++
    this.timers.push({ id, at: this.time + ms, fn })
    return id
  }
  cancel(id: number) {
    const index = this.timers.findIndex(timer => timer.id === id)
    if (index >= 0) this.timers.splice(index, 1)
  }
  advance(ms: number) {
    const target = this.time + ms
    for (;;) {
      const due = this.timers.filter(timer => timer.at <= target).sort((a, b) => a.at - b.at)[0]
      if (!due) break
      this.timers.splice(this.timers.indexOf(due), 1)
      this.time = due.at
      due.fn()
    }
    this.time = target
  }
}
after(() => server.close())

const observation = (data: Record<string, unknown>, stamp = 1000, ttl = 5000) =>
  ({ boot: 'boot', generation: 'gen', stamp, ttl, data })
const registration = observation({ rat: '13', operator: 'Test Operator', mcc: '460', mnc: '01' })
const cells = [
  { rat: 'LTE', role: 'serving', band: 1, pci: 100, arfcn: 100, rsrp: -90, rsrq: -10, sinr: 10 },
  { rat: 'NR', role: 'serving', band: 78, pci: 300, arfcn: 620640, rsrp: -85, rsrq: -11, sinr: 20 },
]
const carriers = [
  { rat: 'LTE', role: 'PCC', band: 1, pci: 100, arfcn: 100, carrier_key: 'lte:pcc:1:100:100', rat_index: 0 },
  { rat: 'LTE', role: 'SCC', band: 3, pci: 200, arfcn: 1300, state: 1, carrier_key: 'lte:scc:3:1300:200', rat_index: 1 },
  { rat: 'NR', role: 'PCC', band: 78, pci: 300, arfcn: 620640, carrier_key: 'nr:pcc:78:620640:300', rat_index: 0 },
  { rat: 'NR', role: 'SCC', band: 78, pci: 301, arfcn: 627264, state: 2, dl_bandwidth: 100,
    carrier_key: 'nr:scc:78:627264:301', rat_index: 1 },
  { rat: 'NR', role: 'SCC', band: 78, pci: 302, arfcn: 630000, carrier_key: 'nr:scc:78:630000:302', rat_index: 2 },
]
const radio = observation({ cells, carriers })
const onePcc = () => observation({ cells: [], carriers: [
  { rat: 'NR', role: 'PCC', band: 78, pci: 300, arfcn: 620640, carrier_key: 'nr:pcc:78:620640:300', rat_index: 0 },
] })
const view = metricsView(cellularMetrics(radio, registration), 0)
const carrier = (snapshot: View, key: string) => snapshot.carriers.find(item => item.key === key)

test('SCC state 1/2 is shown, missing state stays unknown and never active', () => {
  const pcc = carrier(view, 'lte:pcc:1:100:100')!
  assert.equal(pcc.active, null)
  assert.equal(pcc.state, '已配置')
  const inactive = carrier(view, 'lte:scc:3:1300:200')!
  assert.equal(inactive.active, false)
  assert.equal(inactive.configured, true)
  assert.equal(inactive.state, '未激活')
  const active = carrier(view, 'nr:scc:78:627264:301')!
  assert.equal(active.active, true)
  assert.equal(active.configured, true)
  assert.equal(active.state, '已激活')
  const unknown = carrier(view, 'nr:scc:78:630000:302')!
  assert.equal(unknown.active, null)
  assert.equal(unknown.configured, false)
  assert.equal(unknown.state, '状态未知')
  assert.equal(view.inactiveCarrierCount, 1)
  assert.deepEqual(view.configuredCarriers.map(item => item.key).sort(),
    ['lte:pcc:1:100:100', 'lte:scc:3:1300:200', 'nr:pcc:78:620640:300', 'nr:scc:78:627264:301'].sort())
  assert.equal(view.carrierSlots.some(item => item.key === 'lte:scc:3:1300:200'), false)
  assert.equal(view.carrierSlots.some(item => item.key === 'nr:scc:78:627264:301'), true)
})

test('per-RAT slots and carrier keys survive array reordering', () => {
  const reordered = metricsView(cellularMetrics(observation({ cells, carriers: [...carriers].reverse() }), registration), 0)
  for (const key of carriers.map(item => item.carrier_key)) {
    const before = carrier(view, key), after = carrier(reordered, key)
    assert.ok(before && after, key)
    assert.equal(after.key, before.key)
    assert.equal(after.slot, before.slot)
  }
  assert.equal(carrier(view, 'lte:scc:3:1300:200')!.slot, 1)
  assert.equal(carrier(view, 'nr:scc:78:627264:301')!.slot, 1)
})

test('missing carrier fields remain missing while measured fields and units are kept', () => {
  const field = (key: string, name: string) => carrier(view, key)!.fields.find(item => item.key === name)?.value
  assert.equal(field('nr:scc:78:627264:301', 'dl_bandwidth')?.text, '100')
  assert.equal(field('nr:scc:78:627264:301', 'dl_bandwidth')?.unit, 'MHz')
  assert.equal(field('nr:scc:78:627264:301', 'dl_mimo')?.text, '—')
  assert.equal(field('nr:scc:78:630000:302', 'rsrp')?.text, '—')
})

test('native cell and carrier details reach the card without inventing values', () => {
  const richCell = { rat: 'LTE', role: 'serving', band: 3, pci: 100, arfcn: 1300,
    rsrp: -90, rsrq: -10, sinr: 12, rssi: -70, level: 3, cell_id: 12345, tac: 7,
    broadcast_plmn: '46001', enodeb_id: 42, timing_advance: 3, cqi: 12, ul_earfcn: 19300 }
  const richCarrier = { rat: 'LTE', role: 'PCC', band: 3, pci: 100, arfcn: 1300,
    carrier_key: 'lte:pcc:3:1300:100', rat_index: 0, type: 'LTE', ul_configured: 1,
    dl_bandwidth: 20, ul_bandwidth: 20, dl_mimo: 4, ul_mimo: 2, dl_modulation: 3, ul_modulation: 2,
    dl_rb: 100, ul_rb: 50, dl_mcs: 20, ul_mcs: 10, lte_dl_tm: 4, lte_ul_tm: 1,
    dl_tput: 123.4, ul_tput: 56.7, pucch_tx_pwr: -10, pusch_tx_pwr: 20 }
  const rich = metricsView(cellularMetrics(observation({ cells: [richCell], carriers: [richCarrier] }), null), 0)
  const item = carrier(rich, 'lte:pcc:3:1300:100')!
  const field = (name: string) => item.fields.find(entry => entry.key === name)?.value
  assert.equal(field('dl_bandwidth')?.text, '20')
  assert.equal(field('dl_bandwidth')?.unit, 'MHz')
  assert.equal(field('dl_mimo')?.text, '4')
  assert.equal(field('dl_modulation')?.text, '64QAM')
  assert.equal(field('dl_mcs')?.text, '20')
  assert.equal(field('dl_rb')?.text, '100')
  assert.equal(field('lte_dl_tm')?.text, '4')
  assert.equal(field('dl_tput')?.text, '123.4')
  assert.equal(field('type')?.text, 'LTE')
  assert.equal(field('ul_configured')?.text, '开启')
  assert.equal(field('cell_id')?.text, '12345')
  assert.equal(field('broadcast_plmn')?.text, '46001')
  assert.equal(field('enodeb_id')?.text, '42')
  assert.equal(field('cqi')?.text, '12')
  assert.equal(field('ul_earfcn')?.text, '19300')
  const lte = rich.signals.find(group => group.key === 'lte')!
  assert.equal(lte.fields.find(entry => entry.key === 'rssi')?.value.text, '-70')
  assert.equal(lte.fields.find(entry => entry.key === 'level')?.value.text, '3')
})

test('unknown bandwidth codes and unproven signal units stay raw in their original fields', () => {
  const rawCarrier = { rat: 'NR', role: 'PCC', band: 78, pci: 1, arfcn: 620640,
    carrier_key: 'nr:pcc:78:620640:1', rat_index: 0, dl_bandwidth_raw: 15, ul_bandwidth_raw: 16 }
  const carrierView = metricsView(cellularMetrics(observation({ cells: [], carriers: [rawCarrier] }), null), 0)
  const bandwidth = (key: string) => carrierView.carriers[0]!.fields.find(field => field.key === key)!.value
  assert.deepEqual([bandwidth('dl_bandwidth').text, bandwidth('dl_bandwidth').unit], ['15', ''])
  assert.deepEqual([bandwidth('ul_bandwidth').text, bandwidth('ul_bandwidth').unit], ['16', ''])
  const textView = metricsView(cellularMetrics(observation({ cells: [], carriers: [
    { ...rawCarrier, dl_bandwidth_raw: 'UNKNOWN_BW' },
  ] }), null), 0)
  const textBandwidth = textView.carriers[0]!.fields.find(field => field.key === 'dl_bandwidth')!.value
  assert.deepEqual([textBandwidth.text, textBandwidth.unit], ['UNKNOWN_BW', ''])
  const slow = { 'radio.measurements': observation({ carriers: [
    { rat: 'nr', role: 'primary', cc_type: 'NR', path_loss_raw: 80, brsrp_raw: -90 },
  ] }) }
  const measurement = metricsView(cellularMetrics(radio, registration, null, slow), 0).measurements[0]!
  const field = (key: string) => measurement.fields.find(item => item.key === key)!.value
  assert.deepEqual([field('path_loss').text, field('path_loss').unit], ['80', ''])
  assert.deepEqual([field('brsrp').text, field('brsrp').unit], ['-90', ''])
})

test('QoS flows stay separate by CID, QCI and 5QI are not merged, AMBR is not subscription', () => {
  const context = observation({ qos: [
    { cid: 1, qci: 9 },
    { cid: 1, qci: 7 },
    { cid: 2, five_qi: 1, ambr_downlink_mbps: 100, ambr_uplink_mbps: 50 },
  ] })
  const snapshot = cellularMetrics(radio, registration, context)
  const summary = metricsView(snapshot, 0).connectionSummary
  const qos = summary.filter(field => field.key.startsWith('qos:'))
  assert.deepEqual(qos.map(field => field.label), [
    'CID 1: QCI', 'CID 1: QCI', 'CID 2: 5QI', 'CID 2: AMBR 下行', 'CID 2: AMBR 上行',
  ])
  assert.deepEqual(qos.map(field => field.value.text), ['9', '7', '1', '100', '50'])
  assert.equal(qos[3]!.value.unit, 'Mbps')
  const group = connectionLayout(summary).groups.find(item => item.key === 'qos')!
  assert.equal(group.fields.length, 5)
  assert.equal(qos.some(field => field.label.includes('签约')), false)
  assert.equal(metricsView(snapshot, 5001).connectionSummary.some(field => field.key.startsWith('qos:')), false)
  assert.equal(metricsView(cellularMetrics(radio, registration), 0).connectionSummary
    .some(field => field.key.startsWith('qos:')), false)
})

test('registration state 9/10 keep their CSFB qualifier and MNC leading zero', () => {
  const csfb = observation({ rat: '13', operator: 'Test Operator', mcc: '460', mnc: '01', reg_state: 9, roaming: 1 })
  const state = metricsView(cellularMetrics(onePcc(), csfb), 0).connectionSummary.find(field => field.key === 'registration')!
  assert.equal(state.value.text, '已注册（CSFB 非优先）')
  const roaming = metricsView(cellularMetrics(onePcc(), csfb), 0).connectionSummary.find(field => field.key === 'roaming')!
  assert.equal(roaming.value.text, '漫游中')
  const mnc = metricsView(cellularMetrics(onePcc(), csfb), 0).connectionSummary.find(field => field.key === 'mnc')!
  assert.equal(mnc.value.text, '01')
})

test('registration strings and operator are read without inventing registration state', () => {
  const summary = view.connectionSummary
  assert.equal(summary.find(field => field.key === 'operator')!.value.text, 'Test Operator')
  assert.equal(summary.find(field => field.key === 'mcc')!.value.text, '460')
  assert.equal(summary.find(field => field.key === 'mnc')!.value.text, '01')
  assert.equal(summary.find(field => field.key === 'registration')!.value.text, '—')
})

test('identity-free native fallback is displayed alone, not as a serving cell', () => {
  const fallback = metricsView(cellularMetrics(observation({ cells: [], carriers: [], signal: { rat: 'NR', rsrp: -100 } }), null), 0)
  const group = fallback.signals.find(item => item.key === 'fallback')!
  assert.equal(group.title, '无小区身份')
  assert.deepEqual(group.fields.map(item => [item.key, item.value.text]), [['rsrp', '-100']])
  assert.equal(fallback.signals.some(item => item.key === 'nr'), false)
  assert.equal(fallback.serving.rows.length, 0)
})

test('slow extras keep their own stamp and TTL and are adapted per topic', () => {
  const slow = {
    'radio.signal': observation({ level: 3, lte: { rssi: -70, rsrq: -10, rsrp: -90, snr: 12, carriers: [
      { cc_type: 'LTE', carrier_slot: 1, rsrp_rx: [{ rx: 0, value: -91 }, { rx: 1, value: -93 }] },
    ] } }, 1000, 4000),
    'radio.measurements': observation({ carriers: [
      { rat: 'lte', role: 'primary', rat_index: 0, cc_type: 'LTE', path_loss: 80, rank_indicator: 2, serv_rsrp: -90 },
    ] }, 1000, 4000),
    'diagnostics.tdd': observation({ patterns: [{ valid: 1, transmission_period: 5, number_of_dl_slot: 7 }] }, 1000, 4000),
    'diagnostics.csi': observation({ lte: { valid_config: 1, periodicity: 20 } }, 1000, 4000),
    'diagnostics.counters': observation({ lte_rach_attempt: { rach_attempt_count: 5 } }, 1000, 4000),
  }
  const snapshot = cellularMetrics(radio, registration, null, slow)
  const adapted = metricsView(snapshot, 0)
  const lte = adapted.signals.find(group => group.key === 'lte')!
  assert.equal(lte.fields.find(field => field.key === 'rssi')?.value.text, '-70')
  assert.equal(lte.fields.find(field => field.key === 'level')?.value.text, '3')
  const rx = adapted.rx.find(table => table.key === 'lte:1')!
  assert.equal(rx.rows.find(row => row.key === 'rsrp_rx')!.values.RX0!.text, '-91')
  assert.equal(rx.rows.find(row => row.key === 'rsrp_rx')!.values.RX1!.text, '-93')
  assert.equal(adapted.measurements[0]!.fields.find(field => field.key === 'path_loss')!.value.text, '80')
  assert.equal(adapted.tddTable.rows[0]!.values.number_of_dl_slot!.text, '7')
  assert.equal(adapted.csi.find(field => field.key === 'lte')!.value.text, '20')
  assert.equal(adapted.countersTable.rows.find(row => row.key === 'lte')!.values.rach_attempt!.text, '5')
  const expired = metricsView(snapshot, 4001)
  assert.equal(expired.signals.find(group => group.key === 'lte')?.fields.find(field => field.key === 'rssi')?.value.text, '—')
  assert.equal(expired.measurements.length, 0)
  assert.equal(expired.tddTable.rows.length, 0)
})

test('registration, RRC and EN-DC extras use native semantics', () => {
  const slow = {
    'network.registration': observation({ reg_state: 9, roaming: 1, mcc: '460', mnc: '01', display_name: 'Carrier' }),
    'network.rrc': observation({ con_status: { mode: 0, state: 9, access: 4, core_network: 0 } }),
    'network.endc': observation({ endc_available: 1, dcnr_restricted: 0 }),
  }
  const summary = metricsView(cellularMetrics(radio, null, null, slow), 0).connectionSummary
  const field = (key: string) => summary.find(item => item.key === key)!.value.text
  assert.equal(field('operator'), 'Carrier')
  assert.equal(field('registration'), '已注册（CSFB 非优先）')
  assert.equal(field('roaming'), '漫游中')
  assert.equal(field('mcc'), '460')
  assert.equal(field('mnc'), '01')
  assert.equal(field('rrc'), '非活动')
  assert.equal(field('rrc_state'), '5G 非活动')
  assert.equal(field('access'), 'LTE FDD')
  assert.equal(field('core'), 'EPC')
  assert.equal(field('endc'), '支持')
  assert.equal(field('dcnr'), '未受限')
})

test('MAC percentages keep true zero when the other direction has activity', () => {
  const slow = {
    'data.throughput.lte': observation({ downlink_bps: 1000, uplink_bps: 2000, dl_bler: 0, ul_bler: 5, dl_grant: 0, ul_grant: 3 }),
    'data.throughput.nr': observation({ downlink_bps: 0, uplink_bps: 0, dl_bler: 0, ul_bler: 0, dl_grant: 0, ul_grant: 0 }),
  }
  const view = metricsView(cellularMetrics(radio, registration, null, slow), 0)
  const lte = view.macTable.rows.find(row => row.key === 'lte')!
  assert.equal(lte.values.dl_bler!.text, '0')
  assert.equal(lte.values.dl_bler!.unit, '%')
  assert.equal(lte.values.ul_bler!.text, '5')
  assert.equal(lte.values.dl_grant!.text, '0')
  assert.equal(lte.values.ul_grant!.text, '3')
  const nr = view.macTable.rows.find(row => row.key === 'nr')!
  assert.equal(nr.values.dl_bler!.text, '—')
  assert.equal(nr.values.ul_grant!.text, '—')
})

test('extra-only registration still yields a raw RAT enum for the metrics page', () => {
  const extra = { 'network.registration': observation({ radio_tech: 18, reg_state: 2 }) }
  const view = metricsView(cellularMetrics(null, null, null, extra), 0)
  assert.equal(view.ratName, '5G SA')
  assert.equal(view.connectionSummary.find(field => field.key === 'network')!.value.text, '5G SA')
})

test('epoch guard rejects stale registration and extra observations', () => {
  assert.equal(sameEpoch({ boot: 'b', generation: 'g' }, { boot: 'b', generation: 'g' }), true)
  assert.equal(sameEpoch({ boot: 'b', generation: 'g' }, { boot: 'b', generation: 'h' }), false)
  assert.equal(sameEpoch({ boot: 'b', generation: 'g' }, { boot: 'c', generation: 'g' }), false)
  assert.equal(sameEpoch(null, { boot: 'b', generation: 'g' }), false)
})

test('overview QoS requires the same WAN session and never picks a first flow', () => {
  const system = { boot: 'boot', generation: 'gen' }
  const link = { device: 'ccmni1', ifindex: '7', observed_at_ms: 1_000_000_000, wan_uptime: 999000 }
  const wan = { cid: 1, device: 'ccmni1', ifindex: 7, wan_start_s: 1000 }
  const context = (qos: unknown[], binding: unknown = wan) => ({ boot: 'boot', generation: 'gen', data: { wan: binding, qos } })
  const one = wanQos(context([{ cid: 1, qci: 9, ambr_downlink_mbps: 100, ambr_uplink_mbps: 50 }]), system, link, 4)
  assert.deepEqual(one, { qci: 9, qciLabel: 'QCI', down: 100, up: 50, visible: true })
  const mixed = wanQos(context([{ cid: 1, qci: 9 }, { cid: 1, qci: 7 }]), system, link, 4)
  assert.equal(mixed.qci, null)
  assert.equal(mixed.visible, false)
  const nr = wanQos(context([{ cid: 1, qci: 9, five_qi: 1 }]), system, link, 18)
  assert.deepEqual({ qci: nr.qci, label: nr.qciLabel }, { qci: 1, label: '5QI' })
  assert.equal(wanQos(context([{ cid: 1, qci: 9, five_qi: 1 }]), system, link, 4).qci, 9)
  const unknownRat = wanQos(context([{ cid: 1, five_qi: 1, ambr_downlink_mbps: 100 }]), system, link, undefined)
  assert.deepEqual({ qci: unknownRat.qci, label: unknownRat.qciLabel, down: unknownRat.down }, { qci: 1, label: '5QI', down: 100 })
  const category = wanQos(context([{ cid: 1, qci: 9, ambr_downlink_mbps: 100 }, { cid: 1, five_qi: 1, ambr_downlink_mbps: 200 }]), system, link, 18)
  assert.equal(category.down, 200)
  assert.equal(wanQos(context([{ cid: 1, qci: 9, ambr_downlink_mbps: 100 }, { cid: 1, five_qi: 1, ambr_downlink_mbps: 200 }]), system, link, 4).down, 100)
  const multiFive = wanQos(context([{ cid: 1, five_qi: 1, ambr_downlink_mbps: 100 }, { cid: 1, five_qi: 2, ambr_downlink_mbps: 100 }]), system, link, 18)
  assert.deepEqual({ qci: multiFive.qci, label: multiFive.qciLabel, down: multiFive.down }, { qci: null, label: '5QI', down: 100 })
  assert.equal(wanQos(context([{ cid: 1, qci: 9 }], { ...wan, ifindex: 8 }), system, link, 4).visible, false)
  assert.equal(wanQos(context([{ cid: 1, qci: 9 }], { ...wan, wan_start_s: 990 }), system, link, 4).visible, false)
  assert.equal(wanQos(context([{ cid: 1, qci: 9 }], null), system, link, 4).visible, false)
  assert.equal(wanQos({ boot: 'boot', generation: 'other', data: { wan, qos: [{ cid: 1, qci: 9 }] } }, system, link, 4).visible, false)
})

test('ERRC raw neighbors reach the rendered neighbors table without physical units', () => {
  const slow = { 'radio.nr_neighbors': observation({ neighbors: [
    { pci: 77, arfcn: 627264, ss_rsrp_raw: -110, ss_rsrq_raw: -12, ss_sinr_raw: 3 },
  ] }) }
  const view = metricsView(cellularMetrics(radio, registration, null, slow), 0)
  const row = view.neighbors.rows.find(item => item.values.PCI!.text === '77')!
  assert.deepEqual([row.values.RSRP!.text, row.values.RSRQ!.text, row.values.SINR!.text], ['-110', '-12', '3'])
  assert.deepEqual([row.values.RSRP!.unit, row.values.RSRQ!.unit, row.values.SINR!.unit], ['', '', ''])
})

test('NET and IMS AMBR keep their source labels', () => {
  const slow = { 'data.ambr': observation({ net_ambr_dl_mbps: 100, net_ambr_ul_mbps: 50, ims_ambr_dl_mbps: 2, ims_ambr_ul_mbps: 1 }) }
  const summary = metricsView(cellularMetrics(radio, registration, null, slow), 0).connectionSummary
  const row = (key: string) => summary.find(field => field.key === `ambr:${key}`)!
  assert.deepEqual(['net_ambr_dl_mbps', 'net_ambr_ul_mbps', 'ims_ambr_dl_mbps', 'ims_ambr_ul_mbps']
    .map(key => row(key).label), ['NET AMBR 下行', 'NET AMBR 上行', 'IMS AMBR 下行', 'IMS AMBR 上行'])
  assert.deepEqual(['net_ambr_dl_mbps', 'net_ambr_ul_mbps', 'ims_ambr_dl_mbps', 'ims_ambr_ul_mbps']
    .map(key => row(key).value.text), ['100', '50', '2', '1'])
  assert.equal(row('net_ambr_dl_mbps').value.unit, 'Mbps')
  assert.equal(summary.some(field => field.label.includes('签约') && field.key.startsWith('ambr:')), false)
})

const operatorText = (snapshot: View) => snapshot.connectionSummary.find(field => field.key === 'operator')!.value.text
const nrServing = (arfcn = 620640) => observation({ cells: [{ rat: 'NR', role: 'serving', band: 78, pci: 300, arfcn, rsrp: -90, rsrq: -10, sinr: 20 }] })
const nrPcc = (arfcn = 620640) => ({
  rat: 'NR', role: 'PCC', band: 78, pci: 300, arfcn, carrier_key: `nr:pcc:78:${arfcn}:300`, rat_index: 0,
  dl_bandwidth: 100, ul_bandwidth: 100,
})

test('the verified name of the current PLMN wins; unknown PLMNs keep their code', () => {
  resetOperatorNames()
  const host = observation({ rat: '13', operator: '46001', mcc: '460', mnc: '01' })
  const named = { 'network.registration': observation({ reg_state: 2, radio_tech: 18, mcc: '460', mnc: '01', display_name: '中国联通' }) }
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), host, null, named), 0)), '中国联通')
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), host, null, { 'network.registration': observation({ reg_state: 2, mcc: '460', mnc: '01' }) }), 0)), '中国联通')
  resetOperatorNames()
  const unknown = observation({ rat: '13', operator: '46000', mcc: '460', mnc: '00' })
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), unknown), 0)), '46000')
  const other = observation({ rat: '13', operator: '46000', mcc: '460', mnc: '00' })
  const otherName = { 'network.registration': observation({ reg_state: 2, radio_tech: 18, mcc: '460', mnc: '00', display_name: 'Test Operator' }) }
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), other, null, otherName), 0)), 'Test Operator')
})

test('a name from another PLMN or an older generation is never reused', () => {
  resetOperatorNames()
  const changed = observation({ rat: '13', operator: '46000', mcc: '460', mnc: '00' }, 2000)
  const staleName = { 'network.registration': observation({ reg_state: 2, radio_tech: 18, mcc: '460', mnc: '01', display_name: '中国联通' }, 1000) }
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), changed, null, staleName), 0)), '46000')
  const currentHost = observation({ rat: '13', operator: '46000', mcc: '460', mnc: '00' })
  const nextGeneration = { 'network.registration': { ...observation({ reg_state: 2, radio_tech: 18, mcc: '460', mnc: '01', display_name: '中国联通' }), generation: 'next' } }
  assert.equal(operatorText(metricsView(cellularMetrics(onePcc(), currentHost, null, nextGeneration), 0)), '46000')
})

test('operator names stay dynamic per PLMN', () => {
  resetOperatorNames()
  assert.equal(operatorPlmn({ plmn: '46001' }), '46001')
  assert.equal(operatorPlmn({ mcc: '460', mnc: '00' }), '46000')
  assert.equal(operatorServing([{ name: 'Old', plmn: '46001', stamp: 1 }, { name: 'Newer', stamp: 2 }])?.plmn, '46001')
  assert.equal(operatorServing([{ plmn: '46001', stamp: 1 }, { plmn: '46000', stamp: 2 }])?.plmn, '46000')
  assert.equal(operatorServing([{ name: 'Only name', stamp: 3 }])?.name, 'Only name')
  assert.equal(operatorDisplay({ name: '46001', plmn: '46001', generation: 'g1' },
    { name: '中国联通', mcc: '460', mnc: '01', generation: 'g1' }), '中国联通')
  assert.equal(operatorDisplay({ plmn: '46001', generation: 'g1' }), '中国联通')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g1' }), '46000')
  assert.equal(operatorDisplay({ plmn: '310260', generation: 'g1' },
    { name: 'T-Mobile', mcc: '310', mnc: '260', generation: 'g1' }), 'T-Mobile')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g1' },
    { name: '中国联通', mcc: '460', mnc: '01', generation: 'g1' }), '46000')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g2' },
    { name: 'Old Name', mcc: '460', mnc: '00', generation: 'g1' }), '46000')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g2' }), '46000')
  assert.equal(operatorDisplay({ name: 'Test Operator', generation: 'g3' },
    { name: '中国联通', mcc: '460', mnc: '01', generation: 'g3' }), 'Test Operator')
  assert.equal(operatorDisplay({ name: '46001', generation: 'g3' },
    { name: '中国联通', mcc: '460', mnc: '01', generation: 'g3' }), '中国联通')
  // A generation change clears remembered names; returning to the old one does
  // not resurrect the stale name.
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g4' },
    { name: 'Cached name', mcc: '460', mnc: '00', generation: 'g4' }), 'Cached name')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g5' }), '46000')
  assert.equal(operatorDisplay({ plmn: '46000', generation: 'g4' }), '46000')
})

test('an identified PCC bandwidth fills its own RAT and channel fields only', () => {
  const same = observation({ cells: nrServing().data.cells, carriers: [nrPcc()] })
  const filled = metricsView(cellularMetrics(same, registration), 0).signals.find(group => group.key === 'nr')!
  const field = (key: string) => filled.fields.find(item => item.key === key)!.value
  assert.equal(field('dl_bandwidth').text, '100')
  assert.equal(field('dl_bandwidth').unit, 'MHz')
  assert.equal(field('ul_bandwidth').text, '100')
  assert.equal(field('dl_bandwidth').recent, undefined)

  // Same RAT but a different serving frequency: the PCC value must not join.
  const otherChannel = observation({ cells: nrServing(630000).data.cells, carriers: [nrPcc()] })
  const band = { 'radio.band': observation({ nr: { band: 78, dl_arfcn: 630000, dl_bandwidth_raw: '80M' } }) }
  const crossChannel = metricsView(cellularMetrics(otherChannel, registration, null, band), 0).signals.find(group => group.key === 'nr')!
  const crossField = (key: string) => crossChannel.fields.find(item => item.key === key)!.value
  assert.deepEqual([crossField('dl_bandwidth').text, crossField('dl_bandwidth').raw, crossField('dl_bandwidth').unit], ['80M', true, ''])
  assert.equal(crossField('ul_bandwidth').text, '—')

  // A different RAT never receives the NR PCC bandwidth.
  const lteCell = observation({ cells: [{ rat: 'LTE', role: 'serving', band: 1, pci: 100, arfcn: 100, rsrp: -90 }],
    carriers: [nrPcc()] })
  const lte = metricsView(cellularMetrics(lteCell, registration), 0).signals.find(group => group.key === 'lte')!
  assert.equal(lte.fields.find(item => item.key === 'dl_bandwidth')!.value.text, '—')
})

test('SCC signal comes only from a measurement with its verified carrier key', () => {
  const radio = observation({ cells: nrServing().data.cells, carriers: [
    nrPcc(),
    { rat: 'NR', role: 'SCC', band: 78, pci: 301, arfcn: 627264, state: 2,
      carrier_key: 'nr:scc:78:627264:301', rat_index: 1, dl_bandwidth: 100 },
  ] })
  const measured = { 'radio.measurements': observation({ carriers: [
    { rat: 'nr', role: 'primary', cc_type: 'NR PCC', rat_index: 0, carrier_key: 'nr:pcc:78:620640:300', serv_rsrp: -80, serv_snr: 25 },
    { rat: 'nr', role: 'secondary', cc_type: 'NR SCC 1', rat_index: 1, carrier_key: 'nr:scc:78:627264:301', serv_rssi: -91, ssb_rsrp_avg: -108 },
  ] }) }
  const view = metricsView(cellularMetrics(radio, registration, null, measured), 0)
  const pcc = carrier(view, 'nr:pcc:78:620640:300')!
  assert.equal(pcc.fields.find(item => item.key === 'rsrp')!.value.text, '-90')
  const scc = carrier(view, 'nr:scc:78:627264:301')!
  assert.equal(scc.fields.find(item => item.key === 'rsrp')!.value.text, '—')
  const rssi = scc.fields.find(item => item.key === 'rssi')!.value
  assert.deepEqual([rssi.text, rssi.unit], ['-91', 'dBm'])
  const measurement = view.measurements.find(item => item.title === '5G SCC 1')!
  const ssb = measurement.fields.find(item => item.key === 'ssb_rsrp_avg')!
  assert.deepEqual([ssb.label, ssb.value.text], ['SSB 平均 RSRP', '-108'])

  // The native rat_index alone is not a carrier identity.
  const wrongKey = { 'radio.measurements': observation({ carriers: [
    { rat: 'nr', role: 'secondary', rat_index: 1, carrier_key: 'nr:scc:78:630000:302', serv_rssi: -70 },
  ] }) }
  const unmatched = metricsView(cellularMetrics(radio, registration, null, wrongKey), 0)
  assert.equal(carrier(unmatched, 'nr:scc:78:627264:301')!.fields.find(item => item.key === 'rssi')!.value.text, '—')
})

test('a slow field past fresh_ms is marked with its stamp and finite ttl', () => {
  const slow = observation({ downlink_bps: 1_000_000, uplink_bps: 2_000_000, dl_grant: 133, ul_grant: 164 }, 1000, 10000)
  const aged = { 'data.throughput.nr': { ...slow, fresh: 5000, age: 12000, recent: true } }
  const view = metricsView(cellularMetrics(radio, registration, null, aged), 0)
  const row = view.macTable.rows.find(item => item.key === 'nr')!
  assert.equal(row.values.downlink_bps!.text, '1')
  assert.deepEqual(row.values.downlink_bps!.recent, { observedAt: 1000, age: 12000, expiresIn: 10000 })
  const fresh = metricsView(cellularMetrics(radio, registration, null,
    { 'data.throughput.nr': observation({ downlink_bps: 1_000_000, dl_grant: 1 }) }), 0)
  assert.equal(fresh.macTable.rows.find(item => item.key === 'nr')!.values.downlink_bps!.recent, undefined)
})

test('a missing frame cannot keep a slow observation fresh past its local deadline', () => {
  const clock = new TestClock(), slot = createObservation(clock)
  clock.time = 100
  slot.accept({ boot: 'b', generation: 'g', stamp: 1000, ttl: 10000, fresh: 5000, data: {} }, 2000, clock.time)
  assert.equal(slot.value.value?.stamp, 1000)
  assert.equal(slot.recent.value, false)
  assert.equal(slot.age.value, 1000)
  clock.advance(3999)
  assert.equal(slot.recent.value, false)
  clock.advance(1)
  assert.equal(slot.recent.value, true)
  assert.equal(slot.value.value?.stamp, 1000)
  assert.equal(slot.age.value, 5000)
  clock.advance(4999)
  assert.equal(slot.value.value?.boot, 'b')
  clock.advance(1)
  assert.equal(slot.value.value, null)
})

test('a repeated stamp cannot extend the observation lifetime', () => {
  const clock = new TestClock(), slot = createObservation(clock)
  const observation = { boot: 'b', generation: 'g', stamp: 1000, ttl: 10000, fresh: 5000, data: {} }
  slot.accept(observation, 2000, 0)
  clock.time = 5000
  slot.accept(observation, 2000, 5000)
  assert.equal(slot.recent.value, true)
  clock.advance(4000)
  assert.equal(slot.value.value, null)
})

test('a new boot with a smaller device uptime is still fresh', () => {
  const clock = new TestClock(), slot = createObservation(clock)
  slot.accept({ boot: 'b1', generation: 'g1', stamp: 100000, ttl: 10000, fresh: 5000, data: {} }, 101000, 0)
  clock.advance(5000)
  assert.equal(slot.recent.value, true)
  clock.time = 6000
  slot.accept({ boot: 'b2', generation: 'g2', stamp: 1000, ttl: 10000, fresh: 5000, data: {} }, 2000, 6000)
  assert.equal(slot.value.value?.boot, 'b2')
  assert.equal(slot.recent.value, false)
  assert.equal(slot.age.value, 1000)
  clock.advance(3999)
  assert.equal(slot.recent.value, false)
  clock.advance(1)
  assert.equal(slot.recent.value, true)
  clock.advance(5999)
  assert.equal(slot.value.value, null)
})

test('month usage survives a failed quota RPC and boot usage needs boot counters', () => {
  const month = quotaData(null, { ready: true, period: '2026-12-01', period_rx: '100', period_tx: '50' })
  assert.equal(month?.month_used_bytes, 150)
  assert.equal(month?.boot_used_bytes, undefined)
  assert.equal(month?.enabled, false)
  assert.equal(quotaData(null, { ready: true, rx: '900', tx: '900', period_rx: '1', period_tx: '2' })?.boot_used_bytes, undefined)
  assert.equal(quotaData(null, { ready: true, boot_rx: '10', boot_tx: '20' })?.boot_used_bytes, 30)
  assert.equal(quotaData(null, { ready: true, boot_rx: '0', boot_tx: '0' })?.boot_used_bytes, 0)
  assert.equal(quotaData(null, { ready: true, period: '2026-12-01', period_rx: '0', period_tx: '0' })?.month_used_bytes, 0)
  assert.equal(quotaData(null, { ready: true, period_rx: '100', period_tx: '50' })?.month_used_bytes, undefined)
  assert.equal(quotaData(null, { ready: false, boot_rx: '10', boot_tx: '20' }), null)
  const plan = quotaData({ enabled: true, mode: 'monthly', used: '123', bytes: '1000', remaining: '877',
    warn_bytes: '900', gate: 'open', quota_gate: 'open', over: false, warning: false }, null)
  assert.deepEqual([plan?.enabled, plan?.used_bytes, plan?.limit_bytes, plan?.remaining_bytes],
    [true, 123, 1000, 877])
  assert.equal(plan?.month_used_bytes, undefined)
  assert.equal(plan?.boot_used_bytes, undefined)
})
