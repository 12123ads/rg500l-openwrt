import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

// Only a short, uninterrupted run on the populated firmware row counts.
export function useWirelessAdb(version: () => string | null) {
  const activating = ref(false)
  const notice = ref<{ ok: boolean; message: string } | null>(null)
  let count = 0, first = 0, last = 0, requestId = 0
  let dismiss: ReturnType<typeof setTimeout> | undefined
  let pending: AbortController | undefined
  const reset = () => { count = 0 }
  function leave() {
    reset()
    clearTimeout(dismiss)
    notice.value = null
  }
  function otherTarget(event: Event) {
    if (!(event.target instanceof Element && event.target.closest('.about-firmware'))) reset()
  }
  function show(ok: boolean, message: string) {
    if (document.hidden) return
    clearTimeout(dismiss)
    notice.value = { ok, message }
    dismiss = setTimeout(() => { notice.value = null }, ok ? 3000 : 4200)
  }
  async function tapVersion(event: MouseEvent) {
    if (activating.value || !version() || document.hidden || event.button !== 0 ||
      event.ctrlKey || event.altKey || event.shiftKey || event.metaKey) return reset()
    const now = performance.now()
    if (count && (now - last > 650 || now - first > 2200)) reset()
    if (!count) first = now
    last = now
    if (++count < 5) return
    reset()
    if (notice.value?.ok) return
    activating.value = true
    const controller = pending = new AbortController()
    const id = ++requestId
    const timer = setTimeout(() => controller.abort(), 7000)
    const failed = '无线 ADB 调试开启失败'
    try {
      const response = await fetch('/api/wireless-adb', {
        method: 'POST', signal: controller.signal, cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id, method: 'wirelessAdb.enable', params: {} }),
      })
      const reply = await response.json()
      if (pending !== controller) return
      if (reply?.jsonrpc !== '2.0' || reply.id !== id) throw new Error('Invalid reply')
      if (response.ok && !reply.error && reply.result?.enabled === true && reply.result.transport === 'ssh') {
        show(true, '无线 ADB 调试已开启')
      } else {
        show(false, reply.error?.code === -32051 ? '请先开启局域网 SSH 服务'
          : reply.error?.code === -32052 ? '请通过管理局域网开启无线 ADB' : failed)
      }
    } catch {
      if (pending === controller) show(false, failed)
    } finally {
      clearTimeout(timer)
      if (pending === controller) { activating.value = false; pending = undefined }
    }
  }
  watch(version, reset)
  onMounted(() => {
    window.addEventListener('blur', reset)
    document.addEventListener('pointerdown', otherTarget, true)
    document.addEventListener('focusin', otherTarget, true)
    document.addEventListener('visibilitychange', leave)
  })
  onBeforeUnmount(() => {
    pending?.abort()
    pending = undefined
    leave()
    window.removeEventListener('blur', reset)
    document.removeEventListener('pointerdown', otherTarget, true)
    document.removeEventListener('focusin', otherTarget, true)
    document.removeEventListener('visibilitychange', leave)
  })
  return { tapVersion, activating, notice }
}
