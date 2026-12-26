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
  address: string; control?: boolean; available: boolean; stale: boolean; updated_at?: number; radios?: Radio[]
}
export interface HostHint { name?: string; ipaddrs?: string[]; ip6addrs?: string[] }
export interface ApView {
  address: string; reported: boolean; stale: boolean; updated?: number; error?: string
  stations: Record<string, (Station & { name?: string; addresses: string[] })[]>
}
export interface ApConfig {
  revision: string; configs: (WifiConfig & { runtime?: string })[]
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

function observedConfig(r: Radio): WifiConfig[] {
  const band = bands.find(b => b.low <= r.frequency && r.frequency < b.high)
  if (!band) return []
  const s = r.settings
  return [{
    observed: true, interface: r.device, band: band.id, ssid: r.ssid,
    enabled: true, ap_enabled: true, broadcast: s?.broadcast ?? null, isolation: s?.isolation ?? null,
    encryption: s?.encryption?.split('+')[0] ?? '', has_password: false, txpower: s?.power_dbm ?? null,
    channel: String(r.channel), channels: [{ channel: r.channel, frequency: r.frequency }],
    country: s?.country ?? '', access: access(s?.filter),
  }]
}

export function apWifiSnapshot(report: ApReport, hints: Record<string, HostHint>, stamp: (v: unknown) => number,
  control?: ApConfig, writable = false, error?: string) {
  const radios = report.available ? report.radios || [] : []
  const configs = control?.configs ?? radios.flatMap(observedConfig)
  const stations: ApView['stations'] = Object.create(null)
  const names = new Map(Object.entries(hints).map(([mac, hint]) => [mac.toUpperCase(), hint]))
  for (const cfg of configs) {
    const device = control ? ('runtime' in cfg ? cfg.runtime : null) : cfg.interface
    stations[cfg.interface] = (radios.find(r => r.device === device)?.stations || []).map(s => {
      const hint = names.get(s.mac.toUpperCase())
      return { ...s, name: hint?.name, addresses: [...hint?.ipaddrs || [], ...hint?.ip6addrs || []] }
    })
  }
  const visible = bands.flatMap(b => {
    const interfaces = configs.filter(c => c.band === b.id).map(c => c.interface)
    return interfaces.length ? [{ id: b.id, label: b.label, interfaces, primary: interfaces[0], configurable: !!control && writable }] : []
  })
  const countries = new Set(configs.map(c => c.country).filter(Boolean))
  const index: WifiIndex = {
    available: visible.length > 0, bands: visible, mode: 'independent', unified_supported: false, mlo_supported: false,
    conflict: false, country: countries.size === 1 ? [...countries][0] : '', country_consistent: countries.size === 1,
    revision: control?.revision ?? 'report-' + stamp([report.address, configs]), operation: { status: 'idle' },
    ap: { address: report.address, reported: report.available, stale: report.stale, updated: report.updated_at, stations, error },
  }
  return { index, configs }
}

export function apWifiDetails(snapshot: ReturnType<typeof apWifiSnapshot>, scope: string): WifiDetails {
  const { index, configs } = snapshot
  if (scope !== 'mode' && scope !== 'country' && !configs.some(c => c.interface === scope)) throw new Error('此设备没有该频段')
  return { index, configs: scope === 'mode' ? configs : configs.filter(c => c.interface === scope),
    countries: [...new Set(configs.map(c => c.country).filter(Boolean))].map(code => ({ id: code, label: code })) }
}

// Preserve native cipher suffixes and UCI defaults on unrelated edits.
export function apChanges(current: WifiConfig, original: WifiConfig) {
  const fields = ['ssid', 'broadcast', 'isolation', 'encryption', 'channel', 'enabled', 'txpower'] as const
  return {
    ...Object.fromEntries(fields.filter(k => current[k] !== original[k]).map(k => [k, current[k]])),
    ...(!['none', 'owe'].includes(current.encryption) && current.password ? { password: current.password } : {}),
  }
}
