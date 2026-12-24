import { onBeforeUnmount, onMounted, readonly, ref, shallowRef } from 'vue'

type Bindings = { schema_version: 1; board_id: string; revision: number; bindings: Record<string, string>; fan?: { enable: number; pwm: number }; last_action?: { action: string; status: string; started_ms: number } | null }
export function useAuxiliaryButton() {
  const snapshot = shallowRef<Bindings | null>(null)
  const saving = ref(false), error = ref('')
  let active = false, sequence = 0, timer: ReturnType<typeof setTimeout> | undefined
  const requests = new Set<AbortController>()
  async function request(method: string, params: Record<string, unknown>) {
    const controller = new AbortController(), id = ++sequence
    requests.add(controller)
    const timeout = setTimeout(() => controller.abort(), 5000)
    try {
      const response = await fetch(new URL('api/auxiliary', document.baseURI), {
        method: 'POST', cache: 'no-store', signal: controller.signal,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ jsonrpc: '2.0', id, method, params }),
      })
      const message = await response.json()
      if (!response.ok || message.id !== id || message.error) throw new Error('Request failed')
      const value = message.result as Bindings
      if (value?.schema_version !== 1 || typeof value.board_id !== 'string' || !Number.isSafeInteger(value.revision) ||
          value.revision < 1 ||           !value.bindings || !Object.values(value.bindings).every(action => typeof action === 'string')) throw new Error('Invalid bindings')
      if (active && (!snapshot.value || value.revision >= snapshot.value.revision)) snapshot.value = value
    } finally { clearTimeout(timeout); requests.delete(controller) }
  }
  async function load() {
    clearTimeout(timer)
    if (!active) return
    if (!document.hidden && !saving.value) {
      try { await request('auxiliary.get', {}); error.value = '' }
      catch { if (active) error.value = '读取失败' }
    }
    if (active) timer = setTimeout(load, 15000)
  }
  async function save(gesture: string, action: string) {
    if (!snapshot.value || saving.value || snapshot.value.bindings[gesture] === action) return
    saving.value = true; error.value = ''
    try { await request('auxiliary.set', { gesture, action, expected_revision: snapshot.value.revision }) }
    catch {
      // A lost response does not undo a committed change. Reconcile from the router.
      try { await request('auxiliary.get', {}) } catch { /* retain the last confirmed selection */ }
      if (active && snapshot.value.bindings[gesture] !== action) error.value = '保存失败'
    } finally { saving.value = false }
  }
  function resume() { if (!document.hidden) void load() }
  onMounted(() => { active = true; void load(); document.addEventListener('visibilitychange', resume) })
  onBeforeUnmount(() => { active = false; clearTimeout(timer); for (const request of requests) request.abort(); document.removeEventListener('visibilitychange', resume) })
  return { snapshot: readonly(snapshot), saving: readonly(saving), error: readonly(error), save }
}
