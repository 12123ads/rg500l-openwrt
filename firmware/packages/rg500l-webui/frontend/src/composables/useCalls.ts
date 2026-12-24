import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

import { openCallAudio, closeCallAudio, audioToken, audioStatus, audioError, setAudioActive } from './callAudio'
export interface Call { id: string; number: string; direction: 'incoming' | 'outgoing'; state: string; timestamp: number; connected?: number; ended?: number; duration?: number; auto_answer?: boolean; voicemail?: { peer: string; file: string; duration: number; unread: boolean } }
interface State { operation_epoch: string; instance: string; revision: number; state: string; available: boolean; busy: boolean; ims: number; audio_state?: string; audio_available?: boolean; calls: Call[] }
interface Operation { id: string; state: 'running' | 'done' | 'failed' | 'unknown'; error?: string }
export const callState = ref<State>(), callError = ref(''), callBusy = ref(false)
export const currentCalls = computed(() => callState.value?.calls.filter(c => !c.ended) || [])
export const incomingCall = computed(() => currentCalls.value.find(c => c.state === 'ringing'))
let users = 0, serial = 0, generation = 0, running = false, timer: ReturnType<typeof setTimeout> | undefined
let pending: string | undefined
export async function callsRpc<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 6000)
  try {
    const response = await fetch('/api/calls', { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'voice.' + method, params }) })
    const data = await response.json()
    if (data.error || !response.ok) throw new Error(data.error?.message || '通话服务暂不可用')
    return data.result as T
  } finally { clearTimeout(timeout) }
}
export async function refreshCalls() {
  if (running || !users) return
  clearTimeout(timer); running = true
  const epoch = generation
  try {
    const state = await callsRpc<State>('state')
    if (!users || epoch !== generation) return
    if (typeof state.available !== 'boolean' || !Array.isArray(state.calls)) throw new Error('通话服务暂不可用')
    if (!state.calls.some(c => !c.ended)) audioError.value = ''
    callState.value = state
    setAudioActive(state.audio_state === 'active')
    if (audioToken() && audioStatus.value !== 'opening' && state.audio_state === 'idle' && !state.calls.some(c => !c.ended) && !pending) closeCallAudio(false)
    if (pending) {
      const op = await callsRpc<Operation | null>('operation', { operation_id: pending })
      if (!users || epoch !== generation) return
      if (op && op.state !== 'running') { pending = undefined; callBusy.value = false; if (op.state !== 'done') callError.value = op.error || '操作结果待确认' }
      else if (!op && !state.busy) { pending = undefined; callBusy.value = false; callError.value = '操作未确认，请检查通话状态' }
    }
  } catch { if (users && epoch === generation) callState.value = { operation_epoch: '', instance: '', revision: 0, busy: false, ims: -1, calls: [], ...callState.value, available: false, state: 'unavailable' } }
  finally { running = false; if (users) timer = setTimeout(() => void refreshCalls(), currentCalls.value.length || pending ? 500 : document.hidden ? 5000 : 1000) }
}
export async function callAction(method: 'dial' | 'answer' | 'hangup' | 'dtmf' | 'voicemail', params: Record<string, string> = {}) {
  if (callBusy.value || !callState.value?.available) return
  const epoch = generation
  callBusy.value = true; callError.value = ''; pending = undefined
  // Media permission may remain pending or fail; hardware control proceeds.
  let mediaReady: ((ready: boolean) => void) | undefined
  if (method === 'dial' || method === 'answer') {
    const ready = new Promise<boolean>(resolve => { mediaReady = resolve })
    void openCallAudio(callsRpc, ready)
  }
  pending = crypto.randomUUID()
  try {
    const op = await callsRpc<Operation>(method, { ...params, token: audioToken(), operation_id: pending })
    mediaReady?.(epoch === generation && (op.state === 'running' || op.state === 'done'))
    if (epoch !== generation) return
    if (op.state !== 'running') { pending = undefined; callBusy.value = false; if (op.state !== 'done') callError.value = op.error || '操作结果待确认' }
  } catch (e) {
    mediaReady?.(false)
    // Query the persisted operation ID after a lost reply. Never redial blindly.
    if (epoch === generation) callError.value = e instanceof Error ? e.message : '操作结果待确认'
  }
  void refreshCalls()
}
function visible() { if (!document.hidden) void refreshCalls() }
export function installCalls() {
  // The raw audio device is not a browser telephony service.
  if (!callState.value?.available) {
    callState.value={available:false,state:'unsupported',operation_epoch:'',instance:'',revision:0,busy:false,ims:-1,calls:[]}
    callError.value='本机没有提供网页通话接口'
    return
  }
  onMounted(() => { if (++users === 1) { document.addEventListener('visibilitychange', visible); void refreshCalls() } })
  onBeforeUnmount(() => { if (--users === 0) { closeCallAudio(); generation++; clearTimeout(timer); document.removeEventListener('visibilitychange', visible); callState.value = undefined; callError.value = ''; pending = undefined; callBusy.value = false } })
}
export function callLabel(state: string) { return ({ ringing: '来电', dialing: '正在呼叫', active: '通话中', held: '已保持', disconnecting: '正在挂断', ongoing: '通话进行中', ended: '已结束', missed: '未接来电', failed: '呼叫失败', unknown: '通话状态待确认' } as Record<string, string>)[state] || '通话中' }
