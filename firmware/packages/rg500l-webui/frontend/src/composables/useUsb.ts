import { onBeforeUnmount, onMounted, readonly, ref, shallowRef } from 'vue'

export type UsbDevice = { id: string; vid: string; pid: string; name: string; speed_mbps: number }
export type UsbState = {
  schema_version: 1; board_id: string
  role?: 'rc' | 'ep' | 'none'; configured_role?: 'rc' | 'ep'; role_switch_available?: boolean; devices?: UsbDevice[]
  adb_enabled: boolean; at_enabled?: boolean; tethering_enabled: boolean; mode: 'rndis' | 'ecm' | 'ncm'
  applied: boolean; busy: boolean
}
export type UsbField = 'adb_enabled' | 'at_enabled' | 'tethering_enabled' | 'mode' | 'role'
export function useUsb(boardId: string) {
  const snapshot = shallowRef<UsbState | null>(null), saving = ref(false), error = ref('')
  const devicesFresh = ref(false)
  let active = false, sequence = 0, generation = 0, loading = false
  let timer: ReturnType<typeof setTimeout> | undefined
  const requests = new Set<AbortController>()
  async function request(method: string, params: Record<string, unknown>) {
    const controller = new AbortController(), id = ++sequence
    requests.add(controller)
    const timeout = setTimeout(() => controller.abort(), method === 'usb.set' ? 30000 : 5000)
    try {
      const response = await fetch(new URL('api/usb', document.baseURI), {
        method: 'POST', cache: 'no-store', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id, method, params }),
      })
      const message = await response.json(), value = message.result as UsbState
      if(message.error)throw new Error(message.error.message || 'USB 接口不可用')
      if (!response.ok || message.jsonrpc !== '2.0' || message.id !== id || message.error ||
          value?.schema_version !== 1 || value.board_id !== boardId ||
          typeof value.adb_enabled !== 'boolean' || typeof value.tethering_enabled !== 'boolean' ||
          (value.at_enabled !== undefined && typeof value.at_enabled !== 'boolean') ||
          !['rndis', 'ecm', 'ncm'].includes(value.mode) || typeof value.applied !== 'boolean' || typeof value.busy !== 'boolean') throw new Error('USB request failed')
      if (boardId === 'softbank,air6-a775' && (
          !['rc', 'ep', 'none'].includes(value.role ?? '') || !['rc', 'ep'].includes(value.configured_role ?? '') ||
          typeof value.role_switch_available !== 'boolean' || !Array.isArray(value.devices) || value.devices.length > 64 ||
          !value.devices.every(device => typeof device.id === 'string' && /^[0-9]+-[0-9.]+$/.test(device.id) &&
            /^[0-9a-f]{4}$/i.test(device.vid) && /^[0-9a-f]{4}$/i.test(device.pid) && typeof device.name === 'string' &&
            Number.isFinite(device.speed_mbps) && device.speed_mbps >= 0))
      ) throw new Error('Invalid USB state')
      return value
    } finally { clearTimeout(timeout); requests.delete(controller) }
  }
  async function load() {
    clearTimeout(timer)
    if (!active || loading) return
    if (!document.hidden && !saving.value) {
      loading = true; const before = generation
      try {
        const value = await request('usb.get', {})
        if (active && before === generation) {
          snapshot.value = value; devicesFresh.value = true
          error.value = value.busy || value.applied ? '' : 'USB 配置未生效'
        }
      } catch { if (active && before === generation) { error.value = '读取失败'; devicesFresh.value = false } }
      finally { loading = false }
    }
    if (active) timer = setTimeout(load, 15000)
  }
  async function save(field: UsbField, value: boolean | string) {
    if (!snapshot.value || saving.value || snapshot.value.busy || snapshot.value[field] === value) return
    ++generation; saving.value = true; error.value = ''; clearTimeout(timer)
    try {
      const next = await request('usb.set', { field, value })
      if (active) { snapshot.value = next; devicesFresh.value = true; if (!next.applied || next[field] !== value) throw new Error('Not applied') }
    } catch (cause) {
      // Rebinding USB can disconnect this browser. Re-read committed state;
      // a lost HTTP response must neither undo nor pretend to save a setting.
      try { const next = await request('usb.get', {}); if (active) snapshot.value = next } catch { /* keep last confirmed values */ }
      if (active && (!snapshot.value?.applied || snapshot.value[field] !== value)) error.value = cause instanceof Error ? cause.message : 'USB 配置未生效'
    } finally { saving.value = false; if (active) timer = setTimeout(load, 15000) }
  }
  function resume() { if (!document.hidden && !saving.value) void load() }
  onMounted(() => { active = true; void load(); window.addEventListener('online', resume); document.addEventListener('visibilitychange', resume) })
  onBeforeUnmount(() => { active = false; clearTimeout(timer); requests.forEach(request => request.abort()); window.removeEventListener('online', resume); document.removeEventListener('visibilitychange', resume) })
  return { devicesFresh: readonly(devicesFresh), snapshot: readonly(snapshot), saving: readonly(saving), error: readonly(error), save }
}
