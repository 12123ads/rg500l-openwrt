import { t } from '../i18n'
// Presentation only. Collection, RAT interpretation and physical normalization
// belong to quectel-rg620-singal. Never join separate APIs by array position.
export type Data = Record<string, any>
export type Metric = { text: string; unit: string; raw?: boolean }
export type Column = { key: string; label: string }
export type Row = { key: string; values: Record<string, Metric> }
export type Table = { key: string; title: string; columns: Column[]; rows: Row[] }
export interface MetricsSnapshot {
  schema_version: number; boot_id: string; radio_epoch: number | string
  radio_tech: number; topics: Record<string, Data>; sequence?: number
}
export const metricsTopics = ['network.registration', 'radio.presentation', 'radio.cells', 'radio.band',
  'radio.carriers', 'radio.signal', 'radio.measurements', 'radio.nr_neighbors',
  'network.rrc', 'network.endc', 'data.qos', 'diagnostics.csi', 'diagnostics.tdd',
  'network.operator', 'network.rejection', 'data.throughput', 'data.throughput.lte',
  'data.throughput.nr', 'diagnostics.counters', 'diagnostics.bsr.lte', 'diagnostics.bsr.nr'].map(t => `cellular.${t}`)
const units = new Set(['dBm', 'dB', 'MHz', 'kHz', 'ms', 'Mbps', 'Kbytes/s', 'bit/s'])
const rawReasons = new Set(['vendor_scale_not_verified', 'vendor_unit_not_verified', 'bandwidth_unit_not_verified'])
export const blank = (): Metric => ({ text: '—', unit: '' })
export function literal(value: unknown): Metric {
  return { text: typeof value === 'number' && Number.isFinite(value) ? String(value)
    : typeof value === 'string' && value.trim() ? value : typeof value === 'boolean' ? String(Number(value)) : '—', unit: '' }
}
export function metric(field: unknown): Metric {
  const f = field as Data | undefined
  if (!f || typeof f !== 'object') return blank()
  if (f.status === 'unverified' && rawReasons.has(f.reason)) {
    const value = literal(f.native_value)
    return value.text === '—' ? value : { ...value, raw: true }
  }
  if (f.status !== 'valid') return blank()
  const value = literal(f.value)
  return { ...value, unit: value.text !== '—' && units.has(f.unit) ? f.unit : '' }
}
export const value = (f: any) => f?.status === 'valid' ? f.value : null
const list = (v: any): Data[] => Array.isArray(v) ? v.filter(x => x && typeof x === 'object') : []
const names = (keys: string[]): Column[] => keys.map(key => ({ key, label: key }))
export function envelope(snapshot: MetricsSnapshot | null, name: string, elapsed: number): Data | undefined {
  const topic = snapshot?.topics?.[`cellular.${name}`]
  if (!topic || topic.radio_epoch !== snapshot?.radio_epoch) return undefined
  return !['ok', 'partial'].includes(topic.status) || topic.expires_in_ms > Math.max(0, elapsed) ? topic : { ...topic, status: 'stale', data: null }
}
export function metricsView(snapshot: MetricsSnapshot | null, elapsed = 0) {
  const env = (name: string) => envelope(snapshot, name, elapsed)
  const data = (name: string): Data => {
    const t = env(name); return t && ['ok', 'partial'].includes(t.status) && t.data && typeof t.data === 'object' ? t.data : {}
  }
  const status = (name: string) => {
    const t = env(name)
    return ({ ok: '实时', partial: '部分', stale: '过期', not_applicable: 'N/A', invalid: '无效', unavailable: '未上报' } as Record<string, string>)[t?.status] ?? '等待数据'
  }
  const reg = data('network.registration'), presentation = data('radio.presentation')
  // A camped radio can report 5G before network registration succeeds.
  const registered = [2, 6, 9, 10].includes(value(reg.reg_state))
  const rat = presentation.radio_tech ?? (registered ? value(reg.radio_tech) : null)
  const ratName = rat === 4 ? '4G' : rat === 18 ? '5G SA' : rat === 19 ? '5G NSA' : rat == null ? '—' : String(rat)
  const labels: Record<string, string> = {
    rsrp: 'RSRP', rsrq: 'RSRQ', rssi: 'RSSI', snr: 'SINR', band: '频段',
    dl_bandwidth: '下行带宽', ul_bandwidth: '上行带宽', cqi: 'CQI',
    dl_earfcn: '下行 EARFCN', ul_earfcn: '上行 EARFCN',
    dl_arfcn: '下行 ARFCN', ul_arfcn: '上行 ARFCN', point_a_arfcn: 'Point A ARFCN', subcarrier_spacing: '子载波间隔',
    level: '信号等级', ssb_best_beam_id: 'SSB 最佳波束', brsrp: '最佳波束 RSRP',
    ssb_rsrp_avg: 'SSB 平均 RSRP', ssb_snr_avg: 'SSB 平均 SINR', trs_rsrp_avg: 'TRS 平均 RSRP', trs_snr_avg: 'TRS 平均 SINR',
    path_loss: '路径损耗', rank_indicator: '秩指示', serv_rsrp: '服务小区 RSRP',
    serv_rsrq: '服务小区 RSRQ', serv_snr: '服务小区 SINR', serv_rssi: '服务小区 RSSI',
    connection_state: '连接状态', qci: 'QCI', ambr_downlink_mbps: '签约下行', ambr_uplink_mbps: '签约上行',
  }
  const fieldRows = (d: Data, keys: string[]) => keys.map(key => ({ key, label: labels[key] ?? key, value: metric(d[key]) }))
  const summary = [
    { key: 'network', label: '网络类型', value: literal(ratName) },
    { key: 'registration', label: '网络注册', value: literal(value(reg.reg_state) == null ? null : registered ? '已注册' : '未注册') },
    { key: 'roaming', label: '漫游', value: literal(value(reg.roaming) === 1 ? '漫游中' : value(reg.roaming) === 0 ? '未漫游' : null) },
  ]
  const carrierTitle = (text: string) => text.replace(/["']+$/g, '').replace(/^LTE\b/, '4G').replace(/^NR\b/, '5G')
  const registration = fieldRows(reg, ['radio_tech', 'reg_state', 'mcc', 'mnc', 'cid', 'tac', 'roaming', 'deny_reason'])
  const rrc = data('network.rrc').con_status ?? {}
  const rrcFields = fieldRows(rrc, ['mode', 'state', 'access', 'core_network'])
  const endc = fieldRows(data('network.endc'), ['endc_available', 'dcnr_restricted'])
  const cells = list(data('radio.cells').cells)
  function cellTable(rows: Data[], key: string): Table {
    const columns = names(['RAT', 'PCI', 'ARFCN', 'RSRP', 'RSRQ', 'RSSI', 'SINR', ...(key === 'serving' ? ['CID', 'TAC', 'TA', 'PLMN', 'eNodeB_id'] : [])])
    const map: Record<string, string> = { PCI: 'pci', ARFCN: 'arfcn', RSRP: 'rsrp', RSRQ: 'rsrq', RSSI: 'rssi', SINR: 'sinr', CID: 'cell_id', TAC: 'tac', TA: 'timing_advance', PLMN: 'broadcast_plmn', eNodeB_id: 'enodeb_id' }
    return { key, title: '', columns, rows: rows.map(c => ({ key: `${c.rat}:${c.index}`, values: Object.fromEntries(columns.map(col => [col.key,
      col.key === 'RAT' ? literal(c.rat === 'lte' ? '4G' : c.rat === 'nr' ? '5G' : String(c.rat).toUpperCase()) : metric(c[map[col.key]])])) })) }
  }
  const serving = cellTable(cells.filter(c => c.role === 'primary'), 'serving')
  // Both passive neighbor sources share identity tracks. Never collapse LTE
  // and NR, or anonymous samples, just because their PCI happens to match.
  const neighborRows = cells.filter(c => c.role !== 'primary').map(c => ({ ...c }))
  for (const n of list(data('radio.nr_neighbors').neighbors)) {
    const pci = value(n.pci), arfcn = value(n.arfcn)
    const duplicate = pci != null && arfcn != null && neighborRows.some(c => c.rat === 'nr' && value(c.pci) === pci && value(c.arfcn) === arfcn)
    if (!duplicate) neighborRows.push({ ...n, rat: 'nr', index: `nr:${neighborRows.length}` })
  }
  const neighbors = cellTable(neighborRows, 'neighbors')
  neighbors.columns[0]!.label = '网络'
  neighbors.rows.forEach((row, i) => {
    const c = neighborRows[i]!, pci = value(c.pci), arfcn = value(c.arfcn)
    row.key = pci != null && arfcn != null ? `${c.rat}:${arfcn}:${pci}` : `${c.rat}:anonymous:${i}`
  })
  // Deduplicate only fully identified cells; retain the complete first sample.
  neighbors.rows = neighbors.rows.filter((row, i, rows) => rows.findIndex(r => r.key === row.key) === i)
  // Report order may fluctuate between scans. Keep identified cells in the
  // same order while their current values continue to refresh.
  neighbors.rows.sort((a, b) => a.key.localeCompare(b.key, 'en', { numeric: true }))
  const bands = data('radio.band')
  const signal = data('radio.signal')
  const signals = ['lte', 'nr', 'wcdma'].filter(r => signal[r] || bands[r]).map(r => ({ key: r, title: r === 'lte' ? '4G' : r === 'nr' ? '5G' : r.toUpperCase(), fields: [
    ...fieldRows(signal[r] ?? {}, ['rsrp', 'rsrq', 'rssi', 'snr']),
    ...fieldRows(signal, ['level']),
    ...fieldRows(bands[r] ?? {}, ['band', 'dl_bandwidth', 'ul_bandwidth', 'cqi', ...(r === 'lte' ? ['dl_earfcn', 'ul_earfcn'] : r === 'nr' ? ['dl_arfcn', 'ul_arfcn', 'point_a_arfcn', 'subcarrier_spacing'] : [])]),
  ] }))
  const ca = data('radio.carriers')
  const carrierKeys = ['band', 'pci', 'arfcn', 'dl_bandwidth', 'ul_bandwidth', 'dl_mimo', 'ul_mimo', 'dl_modulation', 'ul_modulation', 'dl_rb', 'ul_rb', 'dl_mcs', 'ul_mcs', 'pucch_tx_pwr', 'pusch_tx_pwr', 'lte_dl_tm', 'lte_ul_tm', 'dl_tput', 'ul_tput', 'dl_bwp_bandwidth', 'ul_bwp_bandwidth']
  const fieldLabels: Record<string, string> = {
    band: '频段', pci: 'PCI', arfcn: 'ARFCN', rsrp: 'RSRP', rsrq: 'RSRQ', rssi: 'RSSI', sinr: 'SINR',
    cell_id: 'CID', tac: 'TAC', timing_advance: 'TA', broadcast_plmn: 'PLMN', enodeb_id: 'eNodeB ID',
    dl_bandwidth: '下行带宽', ul_bandwidth: '上行带宽', dl_mimo: '下行 MIMO 层数', ul_mimo: '上行 MIMO 层数',
    dl_modulation: '下行调制', ul_modulation: '上行调制', dl_rb: '下行 RB', ul_rb: '上行 RB', dl_mcs: '下行 MCS', ul_mcs: '上行 MCS',
    pucch_tx_pwr: 'PUCCH 发射功率', pusch_tx_pwr: 'PUSCH 发射功率', lte_dl_tm: '下行传输模式', lte_ul_tm: '上行传输模式',
    dl_tput: '下行吞吐量', ul_tput: '上行吞吐量', dl_bwp_bandwidth: '下行 BWP 带宽', ul_bwp_bandwidth: '上行 BWP 带宽',
    cqi: 'CQI', ul_earfcn: '上行 EARFCN', ul_arfcn: '上行 ARFCN', point_a_arfcn: 'Point A ARFCN', subcarrier_spacing: '子载波间隔',
    state: '载波状态', ul_configured: '上行启用',
  }
  const carrierField = (d: Data, key: string) => {
    let v = metric(d[key])
    const code = value(d[key])
    if (key.endsWith('_modulation') && Number.isInteger(code) && code >= 0 && code <= 4) v = literal(['BPSK', 'QPSK', '16QAM', '64QAM', '256QAM'][code])
    if (key === 'state') v = literal(code === 2 ? '已激活' : code === 1 ? '未激活' : null)
    if (key === 'ul_configured') v = literal(code === 1 ? '开启' : code === 0 ? '关闭' : null)
    return { key, label: fieldLabels[key] ?? key, value: v }
  }
  const orderedCarriers = [...list(ca.primary).sort((a, b) => a.index - b.index), ...list(ca.secondary).sort((a, b) => a.index - b.index)]
  // CA may return only the LTE anchor while cell information already reports
  // the NSA NR primary. Fill each missing primary family independently.
  // A fallback is not an active CA claim. Join only fresh samples from the
  // same radio epoch and identified primary frequency; ECELL may omit NR ARFCN.
  const freshPair = (a: Data | undefined, b: Data | undefined) => !!a && !!b
    && a.radio_epoch === b.radio_epoch && Number.isFinite(a.observed_at_ms) && Number.isFinite(b.observed_at_ms)
    && a.observed_at_ms > 0 && b.observed_at_ms > 0 && Math.abs(a.observed_at_ms - b.observed_at_ms) <= 1500
  const fallbackBand = (cell: Data): Data => {
    const b = bands[cell.rat], frequency = value(b?.[cell.rat === 'nr' ? 'dl_arfcn' : 'dl_earfcn'])
    if (!b || value(b.band) == null || !freshPair(env('radio.cells'), env('radio.band'))) return {}
    const cellFrequency = value(cell.arfcn)
    const omittedNrFrequency = cell.rat === 'nr' && cell.arfcn?.native_value === 0
      && value(cell.pci) != null && value(cell.cell_id) != null && value(cell.broadcast_plmn) != null
      && cells.filter(c => c.rat === cell.rat && c.role === 'primary').length === 1
    return frequency != null && (cellFrequency === frequency || omittedNrFrequency) ? b : {}
  }
  const fallbackPrimaries = cells.filter(c => c.role === 'primary'
    && !orderedCarriers.some(p => p.role === 'primary' && p.rat === c.rat))
    .map((c, i) => {
      const band = fallbackBand(c)
      return { ...c, cell: c, band: band.band, dl_bandwidth: band.dl_bandwidth, ul_bandwidth: band.ul_bandwidth,
        band_info: band, index: i, rat_index: 0 }
    })
  const displayCarriers: Data[] = [...orderedCarriers, ...fallbackPrimaries]
  const carriers = displayCarriers.map(c => {
    const secondary = c.role === 'secondary'
    const generation = c.rat === 'lte' ? '4G' : c.rat === 'nr' ? '5G' : String(c.rat).toUpperCase()
    const bandNumber = value(c.band)
    // Context is published by the collector service after identity/time checks.
    // Never join RX/MEAS or another topic using an array index in the UI.
    const cell = c.cell ?? {}, band = c.band_info ?? {}
    // The same RAT uses identical field tracks, including absent values.
    // Preserve native details independently of visibility and activation.
    const keys = carrierKeys.filter(k => !['band', 'pci', 'arfcn'].includes(k)
      && !(c.rat === 'lte' && k.includes('bwp_bandwidth'))
      && !(c.rat === 'nr' && k.startsWith('lte_')))
    const cellKeys = ['rsrp', 'rsrq', 'rssi', 'sinr', 'cell_id', 'tac', 'timing_advance', 'broadcast_plmn', ...(c.rat === 'nr' ? [] : ['enodeb_id'])]
    const bandKeys = c.rat === 'lte' ? ['cqi', 'ul_earfcn'] : ['cqi', 'ul_arfcn', 'point_a_arfcn', 'subcarrier_spacing']
    const primaryKnown = list(ca.primary).some(p => p.rat === c.rat && typeof p.carrier_key === 'string')
    const identityKnown = typeof c.carrier_key === 'string'
    // Vendor SCC state 1 = configured/deactivated, 2 = configured/activated.
    // A missing state or serving-cell fallback must not imply active CA.
    const configured = identityKnown && primaryKnown && (!secondary || typeof c.active === 'boolean')
    const active = configured ? (secondary ? c.active : true) : null
    const slot = secondary ? c.rat_index ?? c.index : 0
    const firstFields = ['rsrp', 'sinr', 'dl_bandwidth', 'ul_bandwidth', 'rsrq', 'rssi', 'dl_mimo', 'ul_mimo', 'dl_modulation', 'ul_modulation', 'dl_mcs', 'ul_mcs']
    const details = [...cellKeys.map(k => carrierField(cell, k)), ...keys.map(k => carrierField(c, k)),
      ...bandKeys.map(k => carrierField(band, k)), carrierField(c, 'ul_configured')]
    const priority = (key: string) => firstFields.includes(key) ? firstFields.indexOf(key) : firstFields.length
    return {
      key: `${c.rat}:${c.role}:${c.rat_index ?? c.index}`,
      title: secondary ? `SCC${slot}` : 'PCC', description: secondary ? t('辅载波 {slot}', { slot }) : '主载波',
      rat: c.rat, slot, primary: !secondary, generation, band: bandNumber == null ? '—' : `${c.rat === 'nr' ? 'n' : 'B'}${bandNumber}`,
      configured, active, configuration: configured ? '已配置' : '配置未知',
      activation: active === true ? '已激活' : active === false ? '未激活' : '状态未知',
      state: active === true ? '已激活' : configured ? '已配置' : '状态未知',
      stateDescription: active === true ? '已激活' : configured ? '已配置，当前未激活' : '载波状态未上报',
      identity: ['pci', 'arfcn'].map(k => carrierField(c, k)),
      fields: details.sort((a, b) => priority(a.key) - priority(b.key)),
    }
  })
  // Only activated secondary carriers occupy the display. Keep native slot
  // identities: if SCC1 disappears, SCC2 must remain SCC2 with the same key.
  const visibleCarriers = carriers.filter(c => c.primary || (c.configured && c.active === true))
  // NSA has independent primary carriers for its 4G and 5G families.
  const carrierRats = [...new Set(visibleCarriers.map(c => c.rat))]
  const carrierGroups = (carrierRats.length ? carrierRats : [rat === 18 ? 'nr' : 'lte']).map(r => {
    const entries = visibleCarriers.filter(c => c.rat === r).sort((a, b) => a.slot - b.slot)
    return { key: r, title: r === 'nr' ? '5G' : r === 'lte' ? '4G' : String(r).toUpperCase(),
      columns: Math.max(1, Math.min(4, entries.length)), slots: entries }
  })
  const carrierTable: Table = { key: 'ca', title: '', columns: names(['type', 'band', 'pci', 'arfcn', 'dl_bandwidth', 'ul_bandwidth', 'scc_state']),
    rows: [...list(ca.primary), ...list(ca.secondary)].map(c => ({ key: `${c.rat}:${c.role}:${c.index}`, values: {
      ...Object.fromEntries(['type', 'band', 'pci', 'arfcn', 'dl_bandwidth', 'ul_bandwidth'].map(k => [k, metric(c[k])])), scc_state: metric(c.state),
    } })) }
  const rx: Table[] = []
  for (const r of ['lte', 'nr']) for (const c of list(signal[r]?.carriers)) {
    const keys = (r === 'nr' ? ['rssi_rx', 'ssb_snr_rx', 'ssb_rsrp_rx', 'trs_snr_rx', 'trs_rsrp_rx'] : ['rsrp_rx', 'rssi_rx', 'snr_rx']).filter(k => Array.isArray(c[k]))
    if (!keys.length) continue
    const paths = [...new Set(keys.flatMap(k => list(c[k]).map(p => p.rx)))].sort((a, b) => a - b)
    rx.push({ key: `${r}:${c.carrier_slot}`, title: carrierTitle(metric(c.cc_type).text), columns: [{ key: 'field', label: '指标' }, ...names(paths.map(n => `RX${n}`))], rows: keys.map(k => ({ key: k, values: {
      field: literal(({ rsrp_rx: 'RSRP', rsrq_rx: 'RSRQ', rssi_rx: 'RSSI', snr_rx: 'SINR', ssb_snr_rx: 'SSB SINR', ssb_rsrp_rx: 'SSB RSRP', trs_rsrp_rx: 'TRS RSRP', trs_snr_rx: 'TRS SINR' } as Record<string, string>)[k] ?? k.replace(/_rx$/, '').replaceAll('_', ' ').toUpperCase()), ...Object.fromEntries(paths.map(n => [`RX${n}`, metric(list(c[k]).find(p => p.rx === n)?.measurement)])),
    } })) })
  }
  const measurements = list(data('radio.measurements').carriers).map(c => ({ key: `${c.rat}:${c.role}:${c.rat_index}`, title: carrierTitle(metric(c.cc_type).text),
    fields: fieldRows(c, Object.keys(labels).filter(k => k in c && c[k]?.status !== 'not_applicable')) }))
  const nrNeighbors: Table = { key: 'nr-neighbors', title: '', columns: names(['narfcn', 'pci', 'ss_rsrp', 'ss_rsrq', 'ss_sinr']), rows: list(data('radio.nr_neighbors').neighbors).map((n, i) => ({ key: String(i), values: {
    narfcn: metric(n.arfcn), pci: metric(n.pci), ss_rsrp: metric(n.rsrp), ss_rsrq: metric(n.rsrq), ss_sinr: metric(n.sinr),
  } })) }
  const sessions = list(data('data.qos').sessions).map(c => ({ key: String(c.call_id), title: t('数据连接 {id} · {device}', { id: c.call_id, device: c.device }), fields: fieldRows(c, ['connection_state', 'qci', 'ambr_downlink_mbps', 'ambr_uplink_mbps']) }))
  const activeRats = rat === 19 ? ['lte', 'nr'] : rat === 18 ? ['nr'] : rat === 4 ? ['lte'] : []
  const ratLabel = (r: string) => r === 'nr' ? '5G' : '4G'
  const enumMetric = (field: Data | undefined, map: Record<number, string>, max = 254): Metric => {
    const n = value(field)
    return Number.isInteger(n) && n >= 0 && n <= max ? literal(map[n] ?? n) : blank()
  }
  const yesNo = (field: Data | undefined, yes = '支持', no = '不支持') => enumMetric(field, { 0: no, 1: yes }, 1)
  const qos = list(data('data.qos').sessions).find(c => [4, 5, 6].includes(value(c.connection_state)) && value(c.qci) != null)
  const connectionSummary = [
    { key: 'network', label: '网络类型', value: literal(ratName) },
    { key: 'operator', label: '运营商', value: metric(data('network.operator').display_name) },
    { key: 'registration', label: '网络注册', value: enumMetric(reg.reg_state, { 0: '无服务', 1: '受限服务', 2: '已注册', 3: '正在搜索', 4: '服务拒绝', 5: '未知', 6: '漫游服务', 7: '仅短信', 8: '漫游仅短信', 9: '已注册', 10: '漫游服务' }, 10) },
    { key: 'rrc', label: 'RRC 状态', value: enumMetric(rrc.mode, { 0: '空闲态', 1: '连接态' }, 1) },
    { key: 'rrc_state', label: 'RRC 阶段', value: value(rrc.mode) === 1 || value(rrc.mode) === 0 && value(rrc.state) === 9 ? enumMetric(rrc.state, { 7: '4G 连接态', 8: '5G 连接态', 9: '5G 空闲态' }) : blank() },
    { key: 'access', label: '双工接入', value: enumMetric(rrc.access, { 3: 'LTE TDD', 4: 'LTE FDD', 5: 'NR5G' }) },
    { key: 'core', label: '核心网', value: enumMetric(rrc.core_network, { 0: 'EPC', 1: '5GC' }, 1) },
    { key: 'endc', label: 'EN-DC 支持', value: yesNo(data('network.endc').endc_available) },
    { key: 'dcnr', label: 'DCNR 限制', value: yesNo(data('network.endc').dcnr_restricted, '受限', '未受限') },
    { key: 'roaming', label: '漫游', value: yesNo(reg.roaming, '漫游中', '未漫游') },
    ...['mcc', 'mnc'].map(k => ({ key: k, label: k.toUpperCase(), value: metric(reg[k]) })),
    { key: 'qci', label: 'QCI', value: metric(qos?.qci) },
    { key: 'ambr_dl', label: '签约下行', value: metric(value(qos?.ambr_downlink_mbps) != null ? qos?.ambr_downlink_mbps : bands.net_ambr_dl_mbps) },
    { key: 'ambr_ul', label: '签约上行', value: metric(value(qos?.ambr_uplink_mbps) != null ? qos?.ambr_uplink_mbps : bands.net_ambr_ul_mbps) },
    ...['dl', 'ul'].filter(k => value(bands[`ims_ambr_${k}_mbps`]) != null).map(k => ({ key: `ims_${k}`, label: k === 'dl' ? 'IMS 签约下行' : 'IMS 签约上行', value: metric(bands[`ims_ambr_${k}_mbps`]) })),
  ]
  const throughput = (r: string) => data(`data.throughput.${r}`)
  const rate = (n: any): Metric => typeof n === 'number' && Number.isFinite(n) && n >= 0 ? { text: String(Math.round(n / 10000) / 100), unit: 'Mbps' } : blank()
  const macKeys: Record<string, string> = { link: '链路', downlink_bps: 'MAC 下行', uplink_bps: 'MAC 上行', dl_bler: '下行 BLER', ul_bler: '上行 BLER', dl_grant: '下行调度', ul_grant: '上行调度' }
  const macTable: Table = { key: 'mac', title: '', columns: Object.entries(macKeys).map(([key, label]) => ({ key, label })), rows: activeRats.map(r => ({ key: r, values: {
    link: literal(ratLabel(r)), ...Object.fromEntries(Object.keys(macKeys).filter(k => k !== 'link').map(k => [k, k.endsWith('_bps') ? rate(value(throughput(r)[k])) : metric(throughput(r)[k])])),
  } })) }
  if (rat === 19) {
    const sum = (key: string) => {
      const a = value(throughput('lte')[key]), b = value(throughput('nr')[key])
      return a != null && b != null && freshPair(env('data.throughput.lte'), env('data.throughput.nr')) ? rate(a + b) : blank()
    }
    macTable.rows.unshift({ key: 'total', values: { link: literal('合计'), downlink_bps: sum('downlink_bps'), uplink_bps: sum('uplink_bps') } })
  }
  const tddKeys: Record<string, string> = { transmission_period_ms: '周期', transmission_period: '周期代码', number_of_dl_slot: '下行时隙', number_of_ul_slot: '上行时隙', number_of_dl_symbol: '下行符号', number_of_ul_symbol: '上行符号' }
  const tddTable: Table = { key: 'tdd', title: 'TDD', columns: [{ key: 'pattern', label: '配置' }, ...Object.entries(tddKeys).map(([key, label]) => ({ key, label }))],
    rows: list(data('diagnostics.tdd').patterns).flatMap((pattern, i) => value(pattern.valid) === 1 ? [{ key: String(i), values: { pattern: literal(i + 1), ...Object.fromEntries(Object.keys(tddKeys).map(key => [key, metric(pattern[key])])) } }] : []) }
  // Only named fields are user-facing; future internal JSON keys remain in the API.
  const csiData = data('diagnostics.csi')
  const csi = [
    ...(['lte'] as const).flatMap(r => value(csiData[r]?.valid_config) === 1 ? [{ key: r, label: 'LTE CSI 周期', value: metric(csiData[r].periodicity) }] : []),
    ...list(csiData.nr).flatMap((v, i) => value(v.valid_config) === 1 ? [
      { key: `nr_type_${i}`, label: t('NR CSI {slot} 类型', { slot: i + 1 }), value: metric(v.config_type) },
      { key: `nr_period_${i}`, label: t('NR CSI {slot} 周期', { slot: i + 1 }), value: metric(v.periodicity) },
    ] : []),
  ]
  const bsr = activeRats.flatMap(r => {
    const b = data(`diagnostics.bsr.${r}`)
    if (!Object.keys(b).length) return []
    const bytes = list(b.bsr_mac_ce).map(v => value(v))
    return [{ key: `${r}_type`, label: t('{network} BSR 类型', { network: ratLabel(r) }), value: metric(b.bsr_type) },
      { key: `${r}_value`, label: t('{network} MAC BSR', { network: ratLabel(r) }), value: bytes.length && bytes.every(v => v != null) ? literal(bytes.join(' · ')) : blank() }]
  })
  const counterColumns = [
    ['rach_attempt', 'RACH 尝试', 'rach_attempt', 'rach_attempt_count'], ['rach_failure', 'RACH 失败', 'rach_attempt', 'rach_failure_count'],
    ['ho_attempt', '切换尝试', 'ho_attempt', 'ho_attempt_count'], ['ho_failure', '切换失败次数', 'ho_attempt', 'ho_failure_count'],
    ['rrc_attempt', 'RRC 尝试', 'rrc_connect_attempt', 'rrc_connect_attempt_count'], ['rrc_failure', 'RRC 失败', 'rrc_connect_attempt', 'rrc_connect_failure_count'],
    ['rlf', '无线链路故障', 'rrc_connect_attempt', 'rrc_radio_link_failure_count'], ['rrc_time', 'RRC 时长', 'rrc_connect_attempt', 'rrc_connect_time'],
  ]
  const counters = data('diagnostics.counters')
  const countersTable: Table = { key: 'counters', title: '', columns: [{ key: 'network', label: '网络' }, ...counterColumns.map(c => ({ key: c[0]!, label: c[1]! }))],
    rows: activeRats.map(r => ({ key: r, values: { network: literal(ratLabel(r)), ...Object.fromEntries(counterColumns.map(c => [c[0]!, metric(counters[`${r}_${c[2]}`]?.[c[3]!])])) } })) }
  const scg = activeRats.includes('nr') ? [['nr_scg_change_count', 'SCG 变更次数'], ['nr_scg_change_failure_count', 'SCG 变更失败'], ['nr_scg_failure_count', 'SCG 故障']].map(([key, label]) => ({ key: key!, label: label!, value: metric(counters.nr_scg_change?.[key!]) })) : []
  const rejectionKeys: Record<string, string> = { auth_rej_cause: '鉴权拒绝码', mm_lu_rej_cause: '位置更新拒绝码', attach_rej_cause: '附着拒绝码', reg_update_rej_cause: '注册更新拒绝码', service_rej_cause: '服务拒绝码', esm_rej_cause: '会话拒绝码' }
  const rejections = Object.entries(rejectionKeys).filter(([key]) => { const n = value(data('network.rejection')[key]); return n != null && n > 0 && n < 255 }).map(([key, label]) => ({ key, label, value: metric(data('network.rejection')[key]) }))
  const configuredCarriers = carriers.filter(c => c.primary || c.configured)
  const inactiveCarrierCount = carriers.filter(c => !c.primary && c.configured && c.active === false).length
  const caConfigured = carriers.filter(c => !c.primary && c.configured).length
  const caActive = carriers.filter(c => !c.primary && c.configured && c.active === true).length
  const aggregationLabel = caConfigured ? t('CA · 已激活 {active} / 已配置 {configured}', { active: caActive, configured: caConfigured }) : ''
  const aggregation = ['lte', 'nr'].filter(r => [...list(ca.primary), ...list(ca.secondary)].some(c => c.rat === r)).map(r => ({ key: r, title: r === 'lte' ? '4G' : r === 'nr' ? '5G' : r.toUpperCase(), fields: ['configured', 'active', 'reported_secondary_count', 'configured_secondary_count', 'active_secondary_count'].map(k => ({ key: k, label: k, value: literal(ca.aggregation?.[r]?.[k]) })) }))
  const neighborCount = Array.isArray(data('radio.cells').cells) || Array.isArray(data('radio.nr_neighbors').neighbors) ? String(neighbors.rows.length) : '—'
  return { ratName, summary, status, registration, rrcFields, endc, serving, neighbors, neighborCount, signals, carrierTable, carriers, carrierGroups, aggregation, rx, measurements, nrNeighbors, sessions, csi, bsr, tddTable, connectionSummary, macTable, countersTable, scg, rejections, configuredCarriers, inactiveCarrierCount, aggregationLabel, carrierSlots: [...visibleCarriers].sort((a, b) => Number(b.primary) - Number(a.primary) || a.rat.localeCompare(b.rat) || a.slot - b.slot) }
}
