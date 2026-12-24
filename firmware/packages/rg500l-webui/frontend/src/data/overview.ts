import { displayIPv6 } from './ipv6.ts'
import { quotaSummary } from './quota.ts'
// Read-only presentation of validated signal-service values. No modem queries.
export type RecordValue = Record<string, any>
export interface OverviewSnapshot extends RecordValue {
  sequence: number
  sample_monotonic_ms: number
  valid_for_ms: number
  topics: Record<string, RecordValue>
  system: RecordValue
  uplink: RecordValue
}
export interface RateSample { time: number; down: number | null; up: number | null; key: string }
export function field(data: RecordValue | undefined, key: string): any {
  const value = data?.[key]
  return value?.status === 'valid' ? value.value : null
}
export function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}
export function topic(snapshot: OverviewSnapshot | null, name: string, elapsed = 0): RecordValue | undefined {
  const value = snapshot?.topics?.[`cellular.${name}`]
  return value && ['ok', 'partial'].includes(value.status) && value.expires_in_ms > elapsed ? value.data ?? undefined : undefined
}
export function display(value: unknown, digits = 0): string {
  const n = finite(value)
  return n === null ? '—' : n.toLocaleString('en-US', { maximumFractionDigits: digits, useGrouping: false })
}
export function rateMbps(bps: unknown): string {
  const n = finite(bps)
  if (n === null || n < 0) return '—'
  return (n / 1e6).toFixed(2)
}
export function present(snapshot: OverviewSnapshot | null, elapsed = 0) {
  if (!snapshot || elapsed >= snapshot.valid_for_ms) snapshot = null
  const presentation = topic(snapshot, 'radio.presentation', elapsed)
  const operator = topic(snapshot, 'network.operator', elapsed)
  const carriers = topic(snapshot, 'radio.carriers', elapsed)
  const signal = topic(snapshot, 'radio.signal', elapsed)
  const bands = topic(snapshot, 'radio.band', elapsed)
  const reg = topic(snapshot, 'network.registration', elapsed)
  const registered = [2, 6, 9, 10].includes(field(reg, 'reg_state'))
  const mode = registered ? presentation?.radio_tech ?? snapshot?.radio_tech ?? field(reg, 'radio_tech') : null
  const aggregation = presentation?.aggregation ?? carriers?.aggregation
  const nr = mode === 18 || mode === 19
  const primary = [...(carriers?.primary ?? [])] as RecordValue[]
  const secondary = (carriers?.secondary ?? []) as RecordValue[]
  const bandLabels = [...primary.sort((a, b) => a.index - b.index), ...secondary.filter(c => c.active === true).sort((a, b) => a.index - b.index)]
    .map(c => { const band = field(c, 'band'); return band === null ? '' : `${c.rat === 'nr' ? 'n' : 'B'}${band}` }).filter(Boolean)
  if (!bandLabels.length && registered) {
    for (const rat of mode === 19 ? ['lte', 'nr'] : [nr ? 'nr' : 'lte']) {
      const band = field(bands?.[rat], 'band')
      if (band !== null) bandLabels.push(`${rat === 'nr' ? 'n' : 'B'}${band}`)
    }
  }
  const cells = (topic(snapshot, 'radio.cells', elapsed)?.cells ?? []) as RecordValue[]
  const rat = nr && (signal?.nr || cells.some(c => c.rat === 'nr')) ? 'nr' : 'lte'
  const serving = cells.find(c => c.role === 'primary' && c.rat === rat)
  const measurement = (key: string) => field(serving, key) ?? (key === 'sinr' ? null : field(signal?.[rat], key))
  const sessionData = topic(snapshot, 'data.sessions', elapsed)
  const sessions = (sessionData?.sessions ?? []) as RecordValue[]
  const connected = (c: RecordValue) => [4, 5, 6].includes(field(c, 'connection_state')) && /^ccmni\d+$/.test(c.device)
  const connectedSessions = sessions.filter(connected)
  const session = connectedSessions.find(c => c.device === snapshot?.uplink?.interface)
    ?? connectedSessions.find(c => field(c, 'ipv4') || field(c, 'ipv6'))
  const qos = (topic(snapshot, 'data.qos', elapsed)?.sessions as RecordValue[] | undefined)?.find(c => connected(c) && c.device === session?.device)
  // A missing/expired topic is not evidence of a different session. A confirmed
  // network/session change can reset the optional row; an outage only expires
  // its values and must not repeatedly collapse and expand both overview cards.
  const qosContext = finite(field(reg, 'reg_state')) !== null && (!registered || sessionData)
    ? JSON.stringify([snapshot?.signal_boot_id, mode, session?.device ?? '', field(session, 'ipv4'), field(session, 'ipv6')]) : null
  const uplink = snapshot?.uplink
  const mac = topic(snapshot, 'data.throughput', elapsed)
  const rateValue = (value: unknown) => { const n = finite(value); return n !== null && n >= 0 ? n : null }
  const down = uplink?.kind === 'cellular' ? rateValue(field(mac, 'downlink_bps')) : rateValue(uplink?.downlink_bps)
  const up = uplink?.kind === 'cellular' ? rateValue(field(mac, 'uplink_bps')) : rateValue(uplink?.uplink_bps)
  const envelope = snapshot?.topics?.['cellular.data.throughput']
  const stamp = snapshot?.sample_monotonic_ms ?? 0
  // A temporarily unavailable radio registration is not a different uplink.
  const identity = uplink?.interface ? `${snapshot?.signal_boot_id}:${uplink.interface}` : ''
  return {
    quota: quotaSummary(topic(snapshot, 'data.quota', elapsed)),
    system: snapshot && snapshot.system_age_ms + elapsed < 3000 ? snapshot.system : {},
    operator: registered ? field(operator, 'display_name') ?? field(operator, 'plmn') ?? '—' : '—',
    bands: bandLabels.join(' + ') || '—', rat: mode === 19 || mode === 18 ? '5G' : mode === 4 ? '4G' : '—', nsa: mode === 19,
    context: snapshot?.signal_boot_id && snapshot?.radio_epoch ? `${snapshot.signal_boot_id}:${snapshot.radio_epoch}` : null,
    configured: aggregation?.configured === true, active: aggregation?.active === true,
    aggregationKnown: typeof aggregation?.configured === 'boolean', aggregationActiveKnown: typeof aggregation?.active === 'boolean',
    signal: ['sinr', 'rsrq', 'rssi', 'rsrp'].map(measurement),
    ipv4: field(session, 'ipv4') || '—', ipv6: displayIPv6(field(session, 'ipv6')),
    nr, qosContext, qci: finite(field(qos, 'qci')), ambrDown: finite(field(qos, 'ambr_downlink_mbps')), ambrUp: finite(field(qos, 'ambr_uplink_mbps')),
    down, up, uplink: uplink?.kind === 'cellular' ? '蜂窝上行' : uplink?.kind === 'ethernet' ? '以太网上行' : uplink?.kind === 'other' ? uplink.interface : '未连接',
    identity, trafficInterface: uplink?.interface || '', trafficBoot: snapshot?.signal_boot_id || '',
    sample: { time: uplink?.kind === 'cellular' ? stamp - (envelope?.age_ms ?? 0) : stamp, down, up,
      key: `${identity}:${uplink?.kind === 'cellular' ? envelope?.revision : snapshot?.sequence}:${down === null}:${up === null}` } as RateSample,
  }
}
// Fixed piecewise scale requested for the overview. Values remain Mbps, with
// 700+ visually capped; numeric labels always retain the actual measured rate.
export function chartLevel(bps: number): number {
  const scale = [0, 15, 50, 300, 450, 700], value = Math.max(0, bps / 1e6)
  for (let i = 1; i < scale.length; i++) if (value <= scale[i]) return (i - 1 + (value - scale[i-1]) / (scale[i] - scale[i-1])) / 5
  return 1
}
