// Data contracts for the external AP's read-only snapshot and the stock Wi-Fi view.
import type { WifiConfig, WifiDetails, WifiIndex } from '../composables/useWifi'
import type { WifiAccess } from '../composables/wifiAccess'

interface Station {
  mac: string
  signal: number | null
  rx_kbps: number | null
  tx_kbps: number | null
  connected_seconds: number | null
}
interface Settings {
  power_dbm?: number | null
  country?: string | null
  encryption?: string | null
  broadcast?: boolean | null
  isolation?: boolean | null
  filter?: { policy: 'disable' | 'allow' | 'deny'; macs: string[] }
}
interface Radio {
  device: string; ssid: string; channel: number; frequency: number
  stations: Station[]; settings?: Settings | null
}
export interface ApReport {
  address: string; available: boolean; stale: boolean; updated_at?: number; radios?: Radio[]
}
export interface HostHint { name?: string; ipaddrs?: string[]; ip6addrs?: string[] }
export interface ApView {
  address: string; reported: boolean; stale: boolean; updated?: number
  stations: Record<string, (Station & { name?: string; addresses: string[] })[]>
}

const bands = [
  { id: '2g', label: '2.4 GHz', low: 2400, high: 2500 },
  { id: '5g', label: '5 GHz', low: 4900, high: 5925 },
  { id: '6g', label: '6 GHz', low: 5925, high: 7126 },
]

function access(filter: Settings['filter']): WifiAccess | undefined {
  if (!filter) return undefined
  const entries = filter.macs.map(mac => ({ mac, note: '' }))
  return {
    enabled: filter.policy !== 'disable', mode: filter.policy === 'allow' ? 'allow' : 'deny',
    allow: filter.policy === 'allow' ? entries : [], deny: filter.policy === 'deny' ? entries : [],
  }
}

export function apWifiSnapshot(report: ApReport, hints: Record<string, HostHint>, stamp: (value: unknown) => number) {
  const configs: WifiConfig[] = []
  const visible: WifiIndex['bands'] = []
  const stations: ApView['stations'] = Object.create(null)
  const countries = new Set<string>()
  const names = new Map(Object.entries(hints).map(([mac, hint]) => [mac.toUpperCase(), hint]))
  for (const band of bands) {
    const interfaces: string[] = []
    for (const r of (report.available && report.radios) || []) {
      if (r.frequency < band.low || r.frequency >= band.high) continue
      const settings = r.settings
      if (settings?.country) countries.add(settings.country)
      configs.push({
        observed: true, interface: r.device, band: band.id, ssid: r.ssid,
        enabled: true, ap_enabled: true, broadcast: settings?.broadcast ?? null,
        isolation: settings?.isolation ?? null, encryption: settings?.encryption?.split('+')[0] ?? '',
        has_password: false, txpower: settings?.power_dbm ?? null, channel: String(r.channel),
        channels: [{ channel: r.channel, frequency: r.frequency }], country: settings?.country ?? '',
        access: access(settings?.filter),
      })
      interfaces.push(r.device)
      stations[r.device] = r.stations.map(s => {
        const hint = names.get(s.mac.toUpperCase())
        return { ...s, name: hint?.name, addresses: [...hint?.ipaddrs || [], ...hint?.ip6addrs || []] }
      })
    }
    if (interfaces.length) visible.push({ id: band.id, label: band.label, interfaces, primary: interfaces[0], configurable: false })
  }
  const index: WifiIndex = {
    available: visible.length > 0, bands: visible, mode: 'independent', unified_supported: false, mlo_supported: false,
    conflict: false, country: countries.size === 1 ? [...countries][0] : '', country_consistent: countries.size === 1,
    revision: 'ap-' + stamp([report.address, configs]), operation: { status: 'idle' },
    ap: { address: report.address, reported: report.available, stale: report.stale, updated: report.updated_at, stations },
  }
  return { index, configs }
}

export function apWifiDetails(snapshot: ReturnType<typeof apWifiSnapshot>, scope: string): WifiDetails {
  const { index, configs } = snapshot
  if (scope !== 'mode' && scope !== 'country' && !configs.some(c => c.interface === scope)) throw new Error('此设备没有该频段')
  return { index, configs: scope === 'mode' ? configs : configs.filter(c => c.interface === scope),
    countries: [...new Set(configs.map(c => c.country).filter(Boolean))].map(code => ({ id: code, label: code })) }
}

type Translate = (key: string, values?: Record<string, string | number>) => string

// The original runtime-status paragraph is also the readout for associated stations.
export function apStatusText(view: ApView, iface: string | undefined, t: Translate, time: (ms: number) => string) {
  if (!view.address) return t('尚未设置 AP 上报地址')
  if (!view.reported) return t('等待 AP 首次上报')
  const lines = [t(view.stale ? 'AP 数据已过期，以下为上次记录' : '外接 AP（只读）')]
  if (view.updated) lines.push(t('上次上报') + ' ' + time(view.updated * 1000))
  if (!Object.keys(view.stations).length) return [...lines, t('AP 未报告无线接口')].join(' · ')
  const clients = iface ? view.stations[iface] || [] : Object.values(view.stations).flat()
  lines.push(t('{count} 台关联设备', { count: clients.length }))
  for (const s of clients) {
    const fields = [s.name, s.mac, ...s.addresses]
    if (s.signal != null) fields.push(s.signal + ' dBm')
    if (s.rx_kbps != null || s.tx_kbps != null) {
      const rate = (v: number | null) => v == null ? '—' : (v / 1000).toFixed(1)
      fields.push(t('AP 收/发') + ' ' + rate(s.rx_kbps) + ' / ' + rate(s.tx_kbps) + ' Mbps')
    }
    if (s.connected_seconds != null) fields.push(t('{count} 分钟', { count: Math.floor(s.connected_seconds / 60) }))
    lines.push(fields.filter(Boolean).join(' / '))
  }
  return lines.join(' · ')
}
