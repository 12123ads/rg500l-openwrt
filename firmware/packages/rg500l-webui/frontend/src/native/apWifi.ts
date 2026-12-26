import { call, canCall } from '../rpc'
import { apWifiDetails, apWifiSnapshot, type ApReport, type ApConfig, type HostHint } from '../data/apWifi'
import { revision, type Fields } from './core'

async function control<T>(method: string, args: Fields, signal: AbortSignal) {
  const result = await call<T & { error?: string }>('rgapwifi', method, args, signal)
  if (!result || result.error) throw new Error(result?.error || '无法读取 AP 配置')
  return result
}

export function apWifiApi() {
  const stamp = revision()
  let latest: ReturnType<typeof apWifiSnapshot> | undefined
  let lastRead = 0, writable: boolean | undefined
  return async (method: string, params: Fields, signal: AbortSignal) => {
    if (method === 'wifi.password') return control('get_key', { payload: params }, signal)
    if (method === 'wifi.set') {
      if (!['access', 'band'].includes(params.kind)) throw new Error('此设备没有该频段')
      const { interface: iface, revision, values, access } = params
      latest = undefined
      const result = await control<{ status: string }>('set_config', { payload: { interface: iface, revision, values, access } }, signal)
      if (result.status !== 'applied') throw new Error('应用失败')
      return result
    }
    if (method !== 'wifi.index' && method !== 'wifi.get') throw new Error('无线设置值无效')
    if (method === 'wifi.index' || !latest || performance.now() - lastRead > 3000) {
      const [report, hints] = await Promise.all([
        call<ApReport>('luci.apstatus', 'get_status', {}, signal),
        call<Record<string, HostHint>>('luci-rpc', 'getHostHints', {}, signal).catch(() => ({})),
      ])
      let config: ApConfig | undefined, error: string | undefined
      if (report.control) {
        try {
          config = await control<ApConfig>('get_config', {}, signal)
          if (!Array.isArray(config.configs) || !config.revision) throw new Error('无法读取 AP 配置')
          writable ??= await canCall('rgapwifi', 'set_config')
        } catch (e) {
          config = undefined
          error = e instanceof Error ? e.message : '无法读取 AP 配置'
        }
      }
      signal.throwIfAborted()
      latest = apWifiSnapshot(report, hints, stamp, config, writable, error)
      lastRead = performance.now()
    }
    return method === 'wifi.index' ? latest.index : apWifiDetails(latest, params.scope ?? '')
  }
}
