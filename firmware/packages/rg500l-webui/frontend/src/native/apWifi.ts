import { call } from '../rpc'
import { apWifiDetails, apWifiSnapshot, type ApReport, type HostHint } from '../data/apWifi'
import { revision } from './core'

export function apWifiApi() {
  const stamp = revision()
  let latest: ReturnType<typeof apWifiSnapshot> | undefined
  let lastRead = 0
  return async (method: string, scope: string | undefined, signal: AbortSignal) => {
    if (method !== 'wifi.index' && method !== 'wifi.get') throw new Error('外接 AP 仅支持读取')
    // Reuse the snapshot between the stock page's index and immediately following get.
    if (method === 'wifi.index' || !latest || performance.now() - lastRead > 3000) {
      const [report, hints] = await Promise.all([
        call<ApReport>('luci.apstatus', 'get_status', {}, signal),
        call<Record<string, HostHint>>('luci-rpc', 'getHostHints', {}, signal).catch(() => ({})),
      ])
      signal.throwIfAborted()
      latest = apWifiSnapshot(report, hints, stamp)
      lastRead = performance.now()
    }
    return method === 'wifi.index' ? latest.index : apWifiDetails(latest, scope ?? '')
  }
}
