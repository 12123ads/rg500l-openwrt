import type { WifiAccess } from './wifiAccess'
import { useDeviceCapabilities } from './useDeviceCapabilities'
import { computed, onBeforeUnmount, ref } from 'vue'
import { clearAllWifiDrafts } from './wifiDrafts'
import type { ApView } from '../data/apWifi'
import { navigation as baseNavigation } from '../navigation'
export type WifiMode = 'independent' | 'unified' | 'mlo'
export interface WifiOperation { id?: string; status: string; message?: string }
export interface WifiIndex {
  ap?: ApView
  hostapd?: Record<string, string>; available: boolean; bands: { id: string; label: string; interfaces: string[]; primary?: string; configurable: boolean }[]
  members?: string[]; mlo_eligible?: string[]; mode: WifiMode; unified_supported: boolean; mlo_supported: boolean; conflict: boolean
  country: string; country_consistent: boolean; revision: string; operation: WifiOperation
}
export interface WifiAccessTarget { interface: string; ssid: string; access?: WifiAccess }
export interface WifiConfig extends WifiAccessTarget {
  powers?: number[]; encryptions?: string[]; observed?: boolean
  compatibility?: boolean; restore_encryption?: 'sae' | 'sae-mixed'
  band: string; enabled: boolean; ap_enabled: boolean; broadcast: boolean | null
  encryption: string; has_password: boolean; password?: string; txpower: number | null; isolation: boolean | null; channel: string; country: string
  channels: { channel: number; frequency: number; dfs?: boolean }[]
}
export interface WifiDetails { index: WifiIndex; configs: WifiConfig[]; additional?: WifiAccessTarget[]; countries: { id: string; label: string }[] }
const index = ref<WifiIndex | null>(null), indexError = ref(''), applying = ref(false), saving = ref(false)
const busy = computed(() => applying.value || saving.value)
const cache = new Map<string, { value: WifiDetails; time: number }>()
const pending = new Map<string, Promise<WifiDetails>>()
let indexRequest: Promise<void> | undefined, indexTime = 0, installed = false, serial = 0, generation = 0
let busyPoll: ReturnType<typeof setTimeout> | undefined
export async function wifiRpc<T>(method: string, params: unknown = {}): Promise<T> {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 15000)
  try {
    const response = await fetch('/api/wifi', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method, params }), signal: controller.signal, cache: 'no-store' })
    if (!response.ok) throw new Error('暂时无法连接无线配置服务')
    const data = await response.json()
    if (data.error) throw new Error(data.error.message || '无线配置失败')
    return data.result as T
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new Error('读取超时')
    throw error
  } finally { clearTimeout(timeout) }
}
export async function readWifiPassword(iface: string, revision: string): Promise<string> {
  // Keep revealed credentials out of the configuration cache and saved drafts.
  const result = await wifiRpc<{ interface: string; password: string }>('wifi.password', { interface: iface, revision })
  if (result.interface !== iface || typeof result.password !== 'string') throw new Error('读取失败')
  return result.password
}
function accept(next: WifiIndex) {
  if (index.value?.revision !== next.revision) cache.clear()
  index.value = next; indexTime = Date.now(); indexError.value = ''
  applying.value = next.operation.status === 'applying'
  clearTimeout(busyPoll)
  if (applying.value) busyPoll = setTimeout(() => { void refreshWifi(true) }, 1500)
}
export function refreshWifi(force = false): Promise<void> {
  if (indexRequest) return indexRequest
  if (!force && index.value && Date.now() - indexTime < 30000) return Promise.resolve()
  const started = generation
  indexRequest = wifiRpc<WifiIndex>('wifi.index').then(next => { if (started === generation) accept(next) }).catch(error => {
    if (started !== generation) return
    indexError.value = String(error.message || error)
  }).finally(() => { if (started === generation) indexRequest = undefined })
  return indexRequest
}
export function installWifi() {
  if (installed) return; installed = true
  void refreshWifi()
  const refresh = () => { if (!document.hidden) void refreshWifi() }
  document.addEventListener('visibilitychange', refresh)
  window.addEventListener('focus', refresh)
  onBeforeUnmount(() => {
    installed=false;++generation;clearTimeout(busyPoll);index.value=null;indexError.value='';applying.value=false;saving.value=false
    indexRequest=undefined;indexTime=0;cache.clear();pending.clear();clearAllWifiDrafts()
    document.removeEventListener('visibilitychange',refresh);window.removeEventListener('focus',refresh)
  })
}
export async function wifiDetails(scope: string, force = false): Promise<WifiDetails> {
  const hit = cache.get(scope)
  if (!force && hit && Date.now() - hit.time < 60000 && hit.value.index.revision === index.value?.revision) return structuredClone(hit.value)
  let request = pending.get(scope)
  if (!request) {
    const started = generation
    request = wifiRpc<WifiDetails>('wifi.get', { scope }).then(value => {
      // luci.jsonc serializes empty Lua lists as objects on some releases.
      if (scope === 'country' && !Array.isArray(value.configs)) value.configs = []
      if (!Array.isArray(value.additional)) value.additional = []
      for (const { access } of [...value.configs, ...value.additional]) {
        if (!access || access.unsupported) continue
        for (const mode of ['allow', 'deny'] as const) {
          if (!Array.isArray(access[mode])) {
            if (!access[mode] || Object.keys(access[mode]).length) throw new Error('无效的接入规则')
            access[mode] = []
          }
        }
      }
      if (started === generation) {
          if (!value.index.ap || !index.value) accept(value.index)
          cache.set(scope, { value, time: Date.now() })
        }
      return value
    }).finally(() => { if (started === generation) pending.delete(scope) })
    pending.set(scope, request)
  }
  return structuredClone(await request)
}
export async function saveWifi(params: Record<string, unknown>, revision: string): Promise<void> {
  if (busy.value) throw new Error('正在应用')
  saving.value = true
  try {
    const job = await wifiRpc<WifiOperation>('wifi.set', { ...params, revision })
    if (job.status === 'applied') { cache.clear(); return }
    const deadline = Date.now() + 260000
    while (Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 1200))
      const state = await wifiRpc<WifiOperation>('wifi.status')
      if (state.id !== job.id) throw new Error('配置已变更，请刷新')
      if (state.status === 'failed') throw new Error(state.message || '应用失败')
      if (state.status === 'applied') { cache.clear(); await refreshWifi(true); return }
    }
    throw new Error('仍在应用，请刷新')
  } finally { saving.value = false }
}
const deviceCapabilities = useDeviceCapabilities()
export const wifiNavigation = computed(() => baseNavigation.flatMap(item => {
  if (item.id === 'system') return [{ ...item, children: item.children?.filter(id => id === 'auxiliary' ? !!deviceCapabilities.auxiliary.value : id === 'usb' ? !!deviceCapabilities.usb.value : true) }]
  if (item.id !== 'wifi') return [item]
  if (index.value?.ap) {
    if (!index.value.available) return [item]
    return [{ ...item, page: undefined, children: index.value.bands.map(b => 'wifi-' + b.id) }]
  }
  if (import.meta.env.MODE === 'wired' || !index.value?.available) return []
  if (index.value.mode === 'unified') return [item]
  if (index.value.mode === 'mlo') return [{ ...item, page: undefined, children: ['wifi-mode', ...index.value.bands.filter(b => !b.primary || !index.value?.members?.includes(b.primary)).map(b => 'wifi-' + b.id)] }]
  return [{ ...item, page: undefined, children: [...index.value.bands.map(b => 'wifi-' + b.id), 'wifi-mode'] }]
}))
export function useWifi() { return { index, indexError, busy } }
