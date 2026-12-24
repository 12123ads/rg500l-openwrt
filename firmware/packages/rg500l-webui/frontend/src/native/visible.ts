import { onBeforeUnmount, onMounted } from 'vue'

// Each schedule belongs to its mounted consumer. Stop before starting the next
// read; a page change must not deliver an old result to the replacement page.
export function useVisibleRead<T>(load: (signal: AbortSignal) => Promise<T>, accept: (data: T) => void,
  fail: (cause: unknown) => void, interval?: number | ((data: T | undefined) => number), stopped?: () => void) {
  let live = false, running: AbortController | undefined, timer: ReturnType<typeof setTimeout> | undefined
  function stop() { clearTimeout(timer); running?.abort(); running = undefined; stopped?.() }
  async function refresh() {
    if (!live || document.hidden || running || !navigator.onLine) return
    clearTimeout(timer)
    const request = new AbortController()
    running = request
    let data: T | undefined
    try { data = await load(request.signal); if (!request.signal.aborted) accept(data) }
    catch (error) { if (!request.signal.aborted) fail(error) }
    finally {
      if (running === request) {
        running = undefined
        if (live && !document.hidden && interval)
          timer = setTimeout(refresh, typeof interval === 'number' ? interval : interval(data))
      }
    }
  }
  function visibility() { if (document.hidden || !navigator.onLine) stop(); else void refresh() }
  onMounted(() => {
    live = true; void refresh()
    window.addEventListener('offline', visibility); window.addEventListener('online', visibility)
    document.addEventListener('visibilitychange', visibility)
  })
  onBeforeUnmount(() => {
    live = false; stop()
    window.removeEventListener('offline', visibility); window.removeEventListener('online', visibility)
    document.removeEventListener('visibilitychange', visibility)
  })
  return refresh
}
