import { computed, onBeforeUnmount, onMounted, readonly, ref, shallowRef } from 'vue'

type Choice = { id: string; label: string }
export type AuxiliaryButtonTemplate = {
  owner: 'rg_panel' | '39wrt-fwa-webui'
  stage: 'template' | 'ready'
  runtime_enabled: boolean
  event_name: string
  gestures: Choice[]
  actions: Choice[]
  wifi_mode_blacklist?: Record<string, string[]>
  default_bindings: Record<string, string>
  fan_cycle?: (Choice & { duty_percent: number | null })[]
}
type Capabilities = {
  schema_version: 1
  board: { id: string | null; model: string | null; matched: boolean; status: string }
  capabilities: { wired_only?: boolean; cellular_antenna?: { owner: string; modes: string[] }; auxiliary_button?: AuxiliaryButtonTemplate; usb?: { owner: string; modes: string[]; roles?: string[] } }
}
const snapshot = shallowRef<Capabilities | null>(null)
const status = ref<'loading' | 'ready' | 'unavailable'>('loading')
const usb = computed(() => {
  const value = snapshot.value, feature = value?.capabilities.usb
  if (value?.board.matched && value.board.id === 'cyber,rg500l-eu-aa' && feature?.owner === 'rgusb')
    return { ...feature, boardId: value.board.id, roleSwitch: false }
  if (!value?.board.matched || feature?.owner !== 'usb_init' || !Array.isArray(feature.modes) ||
      !['rndis', 'ecm', 'ncm'].every(mode => feature.modes.includes(mode))) return null
  if (value.board.id && ['tozed,zlt-x300-max', 'tozed,zlt-x300-gt', 'fiberhome,lg6151m', 'fiberhome,lg6851f', 'cyber,rg620t-cpe'].includes(value.board.id))
    return { ...feature, boardId: value.board.id, roleSwitch: false }
  if (value.board.id === 'softbank,air6-a775' && Array.isArray(feature.roles) &&
      ['rc', 'ep'].every(role => feature.roles!.includes(role))) return { ...feature, boardId: value.board.id, roleSwitch: true }
  return null
})
const cellularAntenna = computed(() => {
  const value = snapshot.value, feature = value?.capabilities.cellular_antenna
  const modes = value?.board.id === 'fiberhome,lg6851f' ? ['auto', 'internal', 'external']
    : value?.board.id === 'tozed,zlt-x300-max' ? ['auto', 'front', 'rear', 'combined'] : null
  return value?.board.matched === true && modes !== null &&
    feature?.owner === 'quectel-rg620-singal' && Array.isArray(feature.modes) &&
    feature.modes.length === modes.length && modes.every(mode => feature.modes.includes(mode))
})
const pro1Antenna = computed(() => cellularAntenna.value && snapshot.value?.board.id === 'fiberhome,lg6851f')
const auxiliary = computed(() => snapshot.value?.board.matched ? snapshot.value.capabilities.auxiliary_button ?? null : null)

function valid(value: Capabilities): boolean {
  if (value?.schema_version !== 1 || !value.board || typeof value.board.matched !== 'boolean' || !value.capabilities) return false
  const template = value.capabilities.auxiliary_button
  if (!template) return !value.board.matched ||
    (['cyber,rg500l-eu-aa','cyber,rg620t-cpe'].includes(value.board.id ?? '') && value.capabilities.wired_only === true)
  const choices = (list: Choice[]) => Array.isArray(list) && list.length > 0 &&
    list.every(item => item && typeof item.id === 'string' && item.id.length > 0 && typeof item.label === 'string' && item.label.length > 0) &&
    new Set(list.map(item => item.id)).size === list.length
  return value.board.matched && typeof value.board.id === 'string' && value.board.id.length > 0 &&
    typeof value.board.model === 'string' && value.board.model.length > 0 &&
    ['rg_panel','39wrt-fwa-webui'].includes(template.owner) && ['template', 'ready'].includes(template.stage) && typeof template.runtime_enabled === 'boolean' &&
    choices(template.gestures) && choices(template.actions) &&
    template.gestures.every(item => template.actions.some(action => action.id === template.default_bindings?.[item.id])) &&
    (!template.actions.some(action => action.id === 'fan.cycle') ||
      (choices(template.fan_cycle!) && template.fan_cycle!.every(item => item.duty_percent === null ||
        (Number.isFinite(item.duty_percent) && item.duty_percent >= 0 && item.duty_percent <= 100))))
}

// One request shared by both navigation variants and the page. No browser storage.
export function installDeviceCapabilities() {
  let active = false, attempts = 0, sequence = 0
  let request: AbortController | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  async function load() {
    if (!active || request || document.hidden || !navigator.onLine) return
    clearTimeout(retry)
    const controller = new AbortController(); request = controller
    const id = ++sequence, timeout = setTimeout(() => controller.abort(), 4000)
    try {
      const response = await fetch(new URL('api/device', document.baseURI), {
        method: 'POST', cache: 'no-store', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id, method: 'device.capabilities.get' }),
      })
      if (!response.ok) throw new Error('Unavailable')
      const message = await response.json()
      if (message.jsonrpc !== '2.0' || message.id !== id || !valid(message.result)) throw new Error('Invalid capabilities')
      snapshot.value = message.result; status.value = 'ready'; attempts = 0
      // Board detection can briefly be unavailable early in boot. Keep retrying.
      if (message.result.board.status === 'board_unavailable') retry = setTimeout(load, 3000)
    } catch {
      status.value = 'unavailable'
      if (active) retry = setTimeout(load, Math.min(30000, 1000 * 2 ** Math.min(attempts++, 5)))
    } finally { clearTimeout(timeout); request = null }
  }
  function resume() { if (status.value !== 'ready' || snapshot.value?.board.status === 'board_unavailable') void load() }
  onMounted(() => {
    active = true; void load()
    window.addEventListener('online', resume)
    document.addEventListener('visibilitychange', resume)
  })
  onBeforeUnmount(() => {
    active = false; request?.abort(); clearTimeout(retry)
    window.removeEventListener('online', resume)
    document.removeEventListener('visibilitychange', resume)
  })
}

export function useDeviceCapabilities() {
  return { snapshot: readonly(snapshot), status: readonly(status), auxiliary, usb, cellularAntenna, pro1Antenna }
}
