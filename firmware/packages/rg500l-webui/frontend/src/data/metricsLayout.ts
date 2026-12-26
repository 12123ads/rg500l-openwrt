import type { metricsView } from './metrics'

type View = ReturnType<typeof metricsView>
export type MetricField = View['connectionSummary'][number]
export type Carrier = View['carrierSlots'][number]
type Group = { key: string; title: string; fields: MetricField[] }

const pick = (fields: MetricField[], keys: string[]) => keys.flatMap(key => fields.filter(field => field.key === key))
const group = (fields: MetricField[], key: string, title: string, keys: string[]): Group => ({ key, title, fields: pick(fields, keys) })

// Presentation groups partition the original fields. Never synthesize a value
// or discard a missing field: its place stays stable as fresh samples arrive.
export function connectionLayout(fields: MetricField[]) {
  return {
    summary: pick(fields, ['network', 'operator', 'registration', 'rrc']),
    groups: [
      group(fields, 'network', '网络标识', ['mcc', 'mnc', 'roaming']),
      group(fields, 'protocol', '协议状态', ['rrc_state', 'access', 'core', 'endc', 'dcnr']),
      { key: 'qos', title: 'QoS 与 AMBR', fields: fields.filter(field => field.key.startsWith('qos:') || field.key.startsWith('ambr:') || field.key === 'ims_dl' || field.key === 'ims_ul') },
    ],
  }
}

export function carrierLayout(carrier: Carrier) {
  const summary = pick(carrier.fields, ['rsrp', 'rsrq', 'sinr', 'dl_bandwidth'])
  const pairs = [
    ['bandwidth', '带宽'], ['bwp_bandwidth', 'BWP 带宽'], ['modulation', '调制'],
    ['mcs', 'MCS'], ['mimo', 'MIMO'], ['rb', 'RB'], ['tm', '传输模式'], ['tput', '吞吐量'],
  ].flatMap(([key, label]) => {
    const prefix = key === 'tm' ? 'lte_' : ''
    const downlink = carrier.fields.find(field => field.key === `${prefix}dl_${key}`)
    const uplink = carrier.fields.find(field => field.key === `${prefix}ul_${key}`)
    return downlink || uplink ? [{ key: key!, label: label!, downlink, uplink }] : []
  })
  const groups = [
    group(carrier.fields, 'cell', '小区与频点', ['cell_id', 'tac', 'broadcast_plmn', 'enodeb_id', 'timing_advance', 'ul_earfcn', 'ul_arfcn', 'point_a_arfcn', 'subcarrier_spacing', 'ul_configured']),
    group(carrier.fields, 'radio', '信号与功率', ['rssi', 'cqi', 'pucch_tx_pwr', 'pusch_tx_pwr']),
  ].filter(group => group.fields.length)
  // Future collector fields remain reachable until explicitly assigned a group.
  const assigned = new Set([...summary, ...groups.flatMap(group => group.fields),
    ...pairs.flatMap(pair => [pair.downlink, pair.uplink]).filter((field): field is MetricField => !!field),
  ].map(field => field.key))
  const other = carrier.fields.filter(field => !assigned.has(field.key))
  if (other.length) groups.push({ key: 'other', title: '其他指标', fields: other })
  return { summary, groups, pairs }
}
