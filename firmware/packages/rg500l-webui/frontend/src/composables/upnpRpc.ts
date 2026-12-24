export interface UpnpSettings {
  enabled: boolean; enable_upnp: boolean; enable_natpmp: boolean; secure_mode: boolean
  igdv1: boolean; log_output: boolean; system_uptime: boolean; use_stun: boolean; ipv6_disable: boolean
  download: string; upload: string; port: string; uuid: string; serial_number: string; model_number: string
  notify_interval: string; clean_ruleset_threshold: string; clean_ruleset_interval: string; presentation_url: string
  upnp_lease_file: string; stun_host: string; stun_port: string; external_iface: string; external_iface6: string
  external_zone: string; external_ip: string; internal_iface: string
}
export interface UpnpRule { id: string; comment: string; ext_ports: string; int_addr: string; int_ports: string; action: string }
export interface UpnpMapping { id: string; proto: string; extport: number; intaddr: string; intport: number; host: string; description: string; expires: number; deletable: boolean }
export interface UpnpRuntime { available: boolean; running: boolean; backend: string; mappings: UpnpMapping[]; mappings_readable: boolean; upnp: boolean; natpmp: boolean; pcp: string; custom_config: string; warning?: string }
export interface UpnpData { settings: UpnpSettings; rules: UpnpRule[]; interfaces: string[]; zones: string[]; revision: string; runtime: UpnpRuntime }
export class UpnpError extends Error { constructor(message: string, public code = 0) { super(message) } }
let serial = 0
export async function upnpRpc<T>(method: string, params: unknown = {}): Promise<T> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 60000)
  try {
    const response = await fetch('/api/upnp', { method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'upnp.' + method, params }) })
    if (!response.ok) throw new UpnpError('暂时无法连接 UPnP 服务')
    const value = await response.json()
    if (value.error) throw new UpnpError(value.error.message || 'UPnP 操作失败', value.error.code)
    return value.result as T
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw new UpnpError('请求超时，请刷新')
    throw cause
  } finally { clearTimeout(timer) }
}
export function normalizeUpnp(data: UpnpData): UpnpData {
  return { ...data, rules: Array.isArray(data.rules) ? data.rules : [], interfaces: Array.isArray(data.interfaces) ? data.interfaces : [],
    zones: Array.isArray(data.zones) ? data.zones : [], runtime: normalizeRuntime(data.runtime) }
}
export function normalizeRuntime(state: UpnpRuntime): UpnpRuntime { return { ...state, mappings: Array.isArray(state.mappings) ? state.mappings : [] } }
