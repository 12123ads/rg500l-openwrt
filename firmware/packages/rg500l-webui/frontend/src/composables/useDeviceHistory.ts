import { onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { decodeHistory, type DeviceHistory, type HistoryRange } from '../data/deviceHistory'

export function useDeviceHistory() {
  const range = ref<HistoryRange>(3600), data = shallowRef<DeviceHistory>(), loading = ref(false), error = ref('')
  let active = false, generation = 0, controller: AbortController | undefined, timer: ReturnType<typeof setTimeout> | undefined
  function stop() { generation++; controller?.abort(); controller = undefined; clearTimeout(timer); timer = undefined; loading.value = false }
  async function refresh(clear = false) {
    stop()
    if (clear) data.value = undefined
    if (!active || document.hidden) return
    const token = generation, request = new AbortController(); controller = request; loading.value = true; error.value = ''
    const timeout = setTimeout(() => request.abort(), 15000)
    try {
      const response = await fetch('/api/history', { method: 'POST', credentials: 'same-origin', cache: 'no-store', headers: { 'Content-Type': 'application/json' }, signal: request.signal, body: JSON.stringify({ jsonrpc: '2.0', id: token, method: 'history.get', params: { range_seconds: range.value, max_points: 360 } }) })
      if (!response.ok) throw new Error('无法读取历史记录，请重试')
      const result = await response.json()
      if (result.error) throw new Error('无法读取历史记录，请重试')
      const next = decodeHistory(result.result)
      if (token === generation) data.value = next
    } catch {
      if (token === generation && active && !document.hidden) error.value = '无法读取历史记录，请重试'
    } finally {
      clearTimeout(timeout)
      if (token === generation) { controller = undefined; loading.value = false; if (active && !document.hidden) timer = setTimeout(() => void refresh(), 30000) }
    }
  }
  function visibility() { if (document.hidden) stop(); else void refresh() }
  watch(range, () => void refresh(true))
  onMounted(() => { active = true; document.addEventListener('visibilitychange', visibility); void refresh() })
  onBeforeUnmount(() => { active = false; stop(); document.removeEventListener('visibilitychange', visibility) })
  return { range, data, loading, error, refresh: () => refresh() }
}
