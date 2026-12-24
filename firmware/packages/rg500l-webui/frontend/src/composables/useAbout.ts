import { onBeforeUnmount, onMounted, ref } from 'vue'
import { emptyAbout, normalizeAbout } from '../data/about'

export function useAbout() {
  const data = ref(emptyAbout()), error = ref(''), loading = ref(false)
  let controller: AbortController | null = null, timer: ReturnType<typeof setTimeout> | undefined, disposed = false, generation = 0
  const stop = () => { generation++; clearTimeout(timer); controller?.abort(); controller = null; loading.value = false }
  const load = async () => {
    if (disposed || document.hidden || controller) return
    clearTimeout(timer)
    const current = new AbortController(), token = ++generation
    controller = current; loading.value = true
    const timeout = setTimeout(() => current.abort(), 6500)
    let delay = 15000
    try {
      const response = await fetch('/api/about', { method: 'POST', cache: 'no-store', signal: current.signal })
      if (response.status === 503) delay = 2000
      if (!response.ok) throw new Error('request failed')
      const body = await response.json()
      if (!body?.result || body.error) throw new Error('invalid response')
      if (disposed || token !== generation) return
      data.value = normalizeAbout(body.result); error.value = ''
    } catch {
      if (disposed || token !== generation) return
      data.value = emptyAbout(); error.value = delay === 2000 ? '正在读取设备信息' : '暂时无法连接设备'
    } finally {
      clearTimeout(timeout)
      if (!disposed && token === generation) {
        controller = null; loading.value = false
        if (!document.hidden && error.value) timer = setTimeout(load, Math.max(30000, delay))
      }
    }
  }
  const resume = () => { stop(); data.value = emptyAbout(); if (!document.hidden) void load() }
  const offline = () => { stop(); data.value = emptyAbout(); error.value = '暂时无法连接设备' }
  onMounted(() => { document.addEventListener('visibilitychange', resume); window.addEventListener('online', resume); window.addEventListener('offline', offline); void load() })
  onBeforeUnmount(() => { disposed = true; stop(); document.removeEventListener('visibilitychange', resume); window.removeEventListener('online', resume); window.removeEventListener('offline', offline) })
  return { data, error, loading }
}
