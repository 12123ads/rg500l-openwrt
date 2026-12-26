import type { MetricsSnapshot } from '../data/metrics'
import { operatorDisplay, operatorPlmn, operatorServing, type OperatorSource } from '../data/operator'
import { rows, number, type Fields } from './core'
import type { Observation } from './live'

export const boardId = 'cyber,rg500l-eu-aa'
export const ratCode = (raw: unknown) => ({'7':4, '11':18, '13':19} as Record<string, number>)[String(raw)]
const valid = (value: unknown, unit = '') => value == null ? undefined : {status:'valid', value, unit}
const rawValue = (value: unknown) => value == null ? undefined : {status:'unverified', reason:'vendor_scale_not_verified', native_value:value}
// Native measurements only. A field is published when the collector reports it;
// a missing value is never replaced with zero or inferred from another source.
const measuredUnits: Record<string, string> = {
  rsrp: 'dBm', rssi: 'dBm', rsrq: 'dB', sinr: 'dB',
  dl_bandwidth: 'MHz', ul_bandwidth: 'MHz', dl_bwp_bandwidth: 'MHz', ul_bwp_bandwidth: 'MHz', dl_tput: 'bps', ul_tput: 'bps',
  pucch_tx_pwr: 'dBm', pusch_tx_pwr: 'dBm',
  net_ambr_dl_mbps: 'Mbps', net_ambr_ul_mbps: 'Mbps', ims_ambr_dl_mbps: 'Mbps', ims_ambr_ul_mbps: 'Mbps',
  ssb_rsrp_avg: 'dBm', trs_rsrp_avg: 'dBm', serv_rsrp: 'dBm', serv_rssi: 'dBm',
  ssb_snr_avg: 'dB', trs_snr_avg: 'dB', serv_snr: 'dB', serv_rsrq: 'dB',
  snr: 'dB', rsrp_rx: 'dBm', rssi_rx: 'dBm', snr_rx: 'dB',
  ssb_rsrp_rx: 'dBm', ssb_snr_rx: 'dB', trs_rsrp_rx: 'dBm', trs_snr_rx: 'dB',
  dl_bler: '%', ul_bler: '%',
}
const measuredKeys = ['pci','arfcn','band','rsrp','rsrq','sinr','rssi','cell_id','tac','timing_advance',
  'broadcast_plmn','enodeb_id','type','ul_configured','dl_bandwidth','ul_bandwidth','dl_bandwidth_raw','ul_bandwidth_raw','dl_mimo','ul_mimo',
  'dl_modulation','ul_modulation','dl_rb','ul_rb','dl_mcs','ul_mcs','lte_dl_tm','lte_ul_tm','dl_tput','ul_tput',
  'dl_bwp_bandwidth','ul_bwp_bandwidth','dl_bwp_bandwidth_raw','ul_bwp_bandwidth_raw','cqi','ul_earfcn','ul_arfcn','point_a_arfcn','subcarrier_spacing','subcarrier_spacing_raw',
  'pucch_tx_pwr','pusch_tx_pwr','level','ssb_best_beam_id','brsrp','ssb_rsrp_avg','ssb_snr_avg',
  'trs_rsrp_avg','trs_snr_avg','path_loss','rank_indicator','serv_rsrp','serv_rsrq','serv_snr','serv_rssi',
  'rssi_raw','rsrq_raw','rsrp_raw','snr_raw','sinr_raw','brsrp_raw','path_loss_raw','serv_rsrp_raw','serv_rsrq_raw',
  'serv_snr_raw','serv_rssi_raw','rank_indicator_raw','ssb_snr_avg_raw','ssb_rsrp_avg_raw','trs_snr_avg_raw',
  'trs_rsrp_avg_raw','ssb_best_beam_id_raw']

function fields(raw: unknown, keys: string[]): Fields {
  const source = raw && typeof raw === 'object' ? raw as Fields : {}
  const out: Fields = {}
  for (const key of keys) {
    if (source[key] == null) continue
    const raw = key.endsWith('_raw'), base = raw ? key.slice(0, -4) : key
    if (raw && out[base] != null) continue
    out[base] = raw ? rawValue(source[key]) : valid(source[key], measuredUnits[key] ?? '')
  }
  return out
}

function objects(value: unknown): Fields[] {
  return Array.isArray(value) ? value.filter((item): item is Fields => !!item && typeof item === 'object' && !Array.isArray(item)) : []
}

function deepFields(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(deepFields)
  if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, deepFields(item)]))
  return valid(value)
}

// Slow topics arrive raw; the presentation layer expects metric envelopes.
// Each topic keeps its own observation stamp and TTL.
function adaptExtra(name: string, raw: Fields): Fields | null {
  switch (name) {
  case 'network.registration': {
    const data = fields(raw, ['reg_state', 'radio_tech', 'roaming', 'mcc', 'mnc', 'plmn', 'cid', 'tac', 'deny_reason', 'display_name'])
    return Object.keys(data).length ? data : null
  }
  case 'network.rrc': {
    const connections = objects(raw.connections).map(row => fields(row, ['mode', 'state', 'access', 'core_network']))
    const con = fields(raw.con_status, ['mode', 'state', 'access', 'core_network'])
    const status = Object.keys(con).length ? con : connections[0] ?? {}
    if (!Object.keys(status).length) return null
    return { con_status: status, ...(connections.length ? { connections } : {}) }
  }
  case 'network.endc': {
    const data = fields(raw, ['endc_available', 'dcnr_restricted'])
    return Object.keys(data).length ? data : null
  }
  case 'radio.band': {
    const out: Fields = {}
    for (const rat of ['lte', 'nr', 'wcdma']) {
      const group = fields(raw[rat], ['band', 'cqi', 'dl_bandwidth', 'ul_bandwidth', 'dl_bandwidth_raw', 'ul_bandwidth_raw', 'dl_earfcn', 'dl_arfcn', 'ul_earfcn', 'ul_arfcn', 'point_a_arfcn', 'subcarrier_spacing', 'subcarrier_spacing_raw'])
      if (Object.keys(group).length) out[rat] = group
    }
    return Object.keys(out).length ? out : null
  }
  case 'radio.signal': {
    const out = fields(raw, ['level'])
    for (const rat of ['lte', 'nr', 'wcdma']) {
      const source = raw[rat]
      if (!source || typeof source !== 'object') continue
      const group = fields(source, ['rssi', 'rsrq', 'rsrp', 'snr', 'sinr', 'rssi_raw', 'rsrq_raw', 'rsrp_raw', 'snr_raw'])
      if (Array.isArray(source.carriers)) {
        const carriers = objects(source.carriers).map(carrier => {
          const item: Fields = {}
          if (carrier.cc_type != null) item.cc_type = valid(carrier.cc_type)
          if (carrier.carrier_slot != null) item.carrier_slot = carrier.carrier_slot
          for (const key of ['rsrp_rx', 'rssi_rx', 'snr_rx', 'ssb_snr_rx', 'ssb_rsrp_rx', 'trs_snr_rx', 'trs_rsrp_rx']) {
            if (!Array.isArray(carrier[key])) continue
            item[key] = objects(carrier[key])
              .map(path => ({ rx: path.rx, measurement: valid(path.value, measuredUnits[key] ?? '') }))
          }
          return item
        })
        if (carriers.length) group.carriers = carriers
      }
      if (Object.keys(group).length) out[rat] = group
    }
    return Object.keys(out).length ? out : null
  }
  case 'radio.measurements': {
    const carriers = objects(raw.carriers).map(carrier => {
      const item = fields(carrier, ['path_loss', 'rank_indicator', 'serv_rsrp', 'serv_rsrq', 'serv_snr', 'serv_rssi',
        'brsrp', 'ssb_best_beam_id', 'ssb_snr_avg', 'ssb_rsrp_avg', 'trs_snr_avg', 'trs_rsrp_avg',
        'path_loss_raw', 'rank_indicator_raw', 'serv_rsrp_raw', 'serv_rsrq_raw', 'serv_snr_raw', 'serv_rssi_raw',
        'brsrp_raw', 'ssb_best_beam_id_raw', 'ssb_snr_avg_raw', 'ssb_rsrp_avg_raw', 'trs_snr_avg_raw', 'trs_rsrp_avg_raw'])
      if (carrier.cc_type != null) item.cc_type = valid(carrier.cc_type)
      for (const key of ['rat', 'role', 'rat_index']) if (carrier[key] != null) item[key] = carrier[key]
      // A verified association carries the original CA key verbatim; never
      // rebuild it from the native rat_index.
      if (typeof carrier.carrier_key === 'string' && carrier.carrier_key.trim()) item.carrier_key = carrier.carrier_key
      return item
    })
    return carriers.length ? { carriers } : null
  }
  case 'radio.nr_neighbors': {
    const neighbors = objects(raw.neighbors).map(cell => {
      const item = fields(cell, ['pci', 'arfcn', 'rsrp', 'rsrq', 'sinr'])
      for (const [rawKey, key] of [['ss_rsrp_raw', 'rsrp'], ['ss_rsrq_raw', 'rsrq'], ['ss_sinr_raw', 'sinr']] as const)
        if (cell[rawKey] != null) item[key] = rawValue(cell[rawKey])
      return item
    })
    return neighbors.length ? { neighbors } : null
  }
  case 'diagnostics.tdd': {
    const patterns = objects(raw.patterns).map(pattern => fields(pattern, ['valid', 'transmission_period', 'transmission_period_ms', 'number_of_dl_slot',
      'number_of_ul_slot', 'number_of_dl_symbol', 'number_of_ul_symbol']))
    return patterns.length ? { patterns } : null
  }
  case 'diagnostics.csi': {
    const out: Fields = {}
    const lte = fields(raw.lte, ['valid_config', 'periodicity'])
    if (Object.keys(lte).length) out.lte = lte
    const nr = objects(raw.nr).map(config => fields(config, ['valid_config', 'config_type', 'periodicity']))
    if (nr.length) out.nr = nr
    return Object.keys(out).length ? out : null
  }
  case 'data.ambr': {
    const data = fields(raw, ['net_ambr_dl_mbps', 'net_ambr_ul_mbps', 'ims_ambr_dl_mbps', 'ims_ambr_ul_mbps'])
    return Object.keys(data).length ? data : null
  }
  case 'data.throughput.lte':
  case 'data.throughput.nr': {
    const data = fields(raw, ['downlink_bps', 'uplink_bps', 'dl_bler', 'ul_bler', 'dl_grant', 'ul_grant'])
    return Object.keys(data).length ? data : null
  }
  case 'network.rejection': {
    const data = fields(raw, ['auth_rej_cause', 'mm_lu_rej_cause', 'attach_rej_cause', 'reg_update_rej_cause', 'service_rej_cause', 'esm_rej_cause'])
    return Object.keys(data).length ? data : null
  }
  case 'diagnostics.bsr.lte':
  case 'diagnostics.bsr.nr': {
    const out = fields(raw, ['bsr_type'])
    if (Array.isArray(raw.bsr_mac_ce)) out.bsr_mac_ce = raw.bsr_mac_ce.map(value => valid(value))
    return Object.keys(out).length ? out : null
  }
  case 'diagnostics.counters':
    return raw && typeof raw === 'object' ? deepFields(raw) as Fields : null
  default:
    return null
  }
}

// Vendor SCC state: 1 = configured/deactivated, 2 = configured/activated.
// Anything else stays unknown; a missing state is never treated as active.
export function carrierActive(state: unknown): boolean | null {
  const value = number(state)
  return value === 2 ? true : value === 1 ? false : null
}

function mergeFields(base: Fields, next: Fields): Fields {
  const out: Fields = {...base}
  for (const [key, value] of Object.entries(next)) {
    const prior = out[key]
    out[key] = prior && typeof prior === 'object' && !Array.isArray(prior) && value && typeof value === 'object' && !Array.isArray(value)
      ? mergeFields(prior as Fields, value as Fields) : value
  }
  return out
}

export function cellularMetrics(radio: Observation | null, registration: Observation | null,
  context?: Observation | null, extras?: Record<string, Observation>): MetricsSnapshot | null {
  const extraTopics = Object.entries(extras ?? {}).map(([name, observation]) => [name.replace(/^cellular\./, ''), observation] as const)
  const registrationExtra = extraTopics.find(([name]) => name === 'network.registration')?.[1]
  const source = radio ?? registration ?? context ?? extraTopics[0]?.[1] ?? null
  if (!source) return null
  const detail = radio?.data ?? {}, status = registration?.data ?? {}
  const extraTech = number(registrationExtra?.data.radio_tech)
  const snapshot: MetricsSnapshot = { schema_version: 1, boot_id: source.boot, radio_epoch: source.generation ?? '',
    radio_tech: ratCode(status.rat) ?? extraTech ?? 0, topics: {} }
  function topic(name: string, data: Fields, observation = radio) {
    if (observation && observation.boot === source!.boot && observation.generation === source!.generation)
      snapshot.topics['cellular.' + name] = { status: 'partial', radio_epoch: snapshot.radio_epoch,
        expires_in_ms: observation.ttl, observed_at_ms: observation.stamp,
        fresh_ms: observation.fresh ?? observation.ttl, age_ms: observation.age ?? 0,
        recent: observation.recent === true, data }
  }
  function measurement(raw: Fields, index: number) {
    const rat = String(raw.rat).toLowerCase()
    // Native roles stay distinguishable; an unlabeled cell is not promoted.
    const role = raw.role === 'serving' || raw.role === 'PCC' ? 'primary'
      : raw.role === 'SCC' || raw.role === 'secondary' ? 'secondary' : raw.role
    const out: Fields = { rat, index, role }
    for (const key of measuredKeys) {
      if (raw[key] == null) continue
      const isRaw = key.endsWith('_raw'), base = isRaw ? key.slice(0, -4) : key
      if (isRaw && out[base] != null) continue
      out[base] = isRaw ? rawValue(raw[key]) : valid(raw[key], measuredUnits[key] ?? '')
    }
    // Carrier identity and slot are published by the collector. The UI never
    // rebuilds them from array order.
    if (typeof raw.carrier_key === 'string' && raw.carrier_key.trim()) out.carrier_key = raw.carrier_key
    if (number(raw.rat_index) !== null) out.rat_index = number(raw.rat_index)
    if (raw.state != null) out.state = valid(number(raw.state))
    if (role === 'secondary') {
      if (raw.state != null) {
        const active = carrierActive(raw.state)
        if (active !== null) out.active = active
      } else if (typeof raw.active === 'boolean') out.active = raw.active
    }
    return out
  }
  const cells = rows(detail.cells).map(measurement), carriers = rows(detail.carriers).map(measurement)
  const primary = carriers.filter(c => c.role === 'primary'), secondary = carriers.filter(c => c.role === 'secondary')
  for (const carrier of carriers) carrier.cell = cells.find(c => c.rat === carrier.rat && carrier.pci && c.pci?.value === carrier.pci.value && carrier.arfcn && c.arfcn?.value === carrier.arfcn.value)
  topic('radio.cells', {cells})
  topic('radio.carriers', {primary,secondary})
  const signals: Fields = {}, bands: Fields = {}
  for (const cell of cells.filter(c => c.role === 'primary')) {
    signals[cell.rat] = {...cell, snr:cell.sinr}
    if (signals.level == null && cell.level != null) signals.level = cell.level
    bands[cell.rat] = {...cell, [cell.rat === 'nr' ? 'dl_arfcn' : 'dl_earfcn']:cell.arfcn}
  }
  topic('radio.signal', signals); topic('radio.band', bands)
  // The native signal fallback has no cell identity. Keep it separate so it is
  // never shown as a PCC or joined to an identified carrier.
  const fallback = detail.signal && typeof detail.signal === 'object' ? detail.signal as Fields : null
  if (fallback) {
    const data: Fields = {}
    for (const key of ['rsrp','rsrq','sinr','rssi']) {
      if (fallback[key] == null) continue
      data[key] = valid(fallback[key], measuredUnits[key] ?? '')
    }
    if (Object.keys(data).length) {
      if (typeof fallback.rat === 'string' && fallback.rat.trim()) data.rat = fallback.rat.toLowerCase()
      topic('radio.signal.fallback', data)
    }
  }
  const registrationFields: Fields = {}
  if (status.rat != null) registrationFields.radio_tech = valid(ratCode(status.rat))
  for (const key of ['plmn','mcc','mnc']) if (status[key] != null) registrationFields[key] = valid(status[key])
  if (status.reg_state != null) registrationFields.reg_state = valid(number(status.reg_state))
  if (status.roaming != null) registrationFields.roaming = valid(number(status.roaming))
  if (Object.keys(registrationFields).length) topic('network.registration', registrationFields, registration)
  // Operator names are metadata for the serving PLMN, not a cached
  // registration state. The RIL publishes display_name only after checking its
  // MCC/MNC against registration; the COPS cache may still be numeric.
  const current = (observation: Observation | null | undefined) =>
    observation && observation.boot === source!.boot && observation.generation === source!.generation ? observation : null
  const operatorEntries: { source: OperatorSource; observation: Observation }[] = []
  const observe = (observation: Observation | null, name: unknown) => {
    if (observation) operatorEntries.push({ observation, source: {
      name, plmn: observation.data.plmn, mcc: observation.data.mcc, mnc: observation.data.mnc,
      generation: observation.generation, stamp: observation.stamp,
    } })
  }
  const extraRegistration = current(registrationExtra)
  observe(extraRegistration, extraRegistration?.data.display_name)
  observe(current(registration), status.operator)
  const operatorServingSource = operatorServing(operatorEntries.map(entry => entry.source))
  const servingOperator = operatorEntries.find(entry => entry.source === operatorServingSource)
  if (servingOperator) {
    const operator: Fields = {}
    const display = operatorDisplay(servingOperator.source, ...operatorEntries.map(entry => entry.source))
    if (display !== '—') operator.display_name = valid(display)
    const plmn = operatorPlmn(servingOperator.source)
    if (plmn) operator.plmn = valid(plmn)
    topic('network.operator', operator, servingOperator.observation)
  }
  if (status.rat == null && registrationExtra && extraTech !== null)
    topic('radio.presentation', {radio_tech:extraTech}, registrationExtra)
  else
    topic('radio.presentation', {radio_tech:ratCode(status.rat)}, registration)
  // QoS is a separate slow observation. Each native flow stays a row; a CID can
  // repeat with different values, so no flow is collapsed into a default.
  if (context) {
    const sessions = rows(context.data?.qos).map((flow, index) => {
      const out: Fields = {index}
      for (const [key, value] of Object.entries(flow)) {
        if (key === 'cid' || key === 'index' || value == null) continue
        const unit = measuredUnits[key] ?? (key.endsWith('_mbps') ? 'Mbps' : '')
        out[key] = valid(number(value) ?? value, unit)
      }
      const cid = number(flow.cid)
      if (cid !== null) out.cid = cid
      return out
    })
    if (sessions.length) topic('data.qos', {sessions}, context)
  }
  for (const [rawName, observation] of Object.entries(extras ?? {})) {
    if (!observation || observation.boot !== source.boot || observation.generation !== source.generation) continue
    const name = rawName.replace(/^cellular\./, '')
    const data = adaptExtra(name, observation.data)
    if (!data) continue
    const previous = snapshot.topics['cellular.' + name]
    const merged = previous && previous.radio_epoch === snapshot.radio_epoch ? mergeFields(previous.data, data) : data
    topic(name, merged, observation)
  }
  return snapshot
}
