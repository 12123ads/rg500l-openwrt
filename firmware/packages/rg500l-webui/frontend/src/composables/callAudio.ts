import { ref, watch } from 'vue'
import workletUrl from './call-audio-worklet.js?url&no-inline'
type Rpc = <T>(method: string, params?: Record<string, unknown>) => Promise<T>
export const audioStatus = ref<'idle' | 'opening' | 'connected' | 'active'>('idle')
export const audioError = ref(''), microphoneMuted = ref(false)
export const microphonePermission = ref<PermissionState | 'unsupported'>('prompt')
let context: AudioContext | undefined, node: AudioWorkletNode | undefined, stream: MediaStream | undefined
let token = '', epoch = 0, remote: Rpc | undefined, controller: AbortController | undefined
let heartbeat: ReturnType<typeof setInterval> | undefined
let permissionStatus: PermissionStatus | undefined
const constraints = { audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }, video: false }
export function audioToken() { return token }
export function setAudioActive(active: boolean) {
  if (audioStatus.value === 'connected' || audioStatus.value === 'active') {
    audioStatus.value = active ? 'active' : 'connected'; node?.port.postMessage({ type: 'active', value: active })
  }
}
watch(microphoneMuted, value => node?.port.postMessage({ type: 'mute', value }))
export async function syncMicrophonePermission() {
  if (!navigator.mediaDevices?.getUserMedia) { microphonePermission.value = 'unsupported'; return }
  try {
    permissionStatus = await navigator.permissions.query({ name: 'microphone' as PermissionName })
    const update = () => { microphonePermission.value = permissionStatus!.state }
    permissionStatus.onchange = update; update()
  } catch { /* Safari may not implement this permission descriptor. */ }
}
export async function requestMicrophonePermission() {
  if (stream) { microphoneMuted.value = !microphoneMuted.value; return }
  // No await before getUserMedia: preserve the user's activation.
  const request = navigator.mediaDevices?.getUserMedia(constraints)
  if (!request) { microphonePermission.value = 'unsupported'; return }
  try { const media = await request; media.getTracks().forEach(track => track.stop()); microphonePermission.value = 'granted'; audioError.value = '' }
  catch { microphonePermission.value = 'denied'; audioError.value = '麦克风不可用' }
}
export function closeCallAudio(notify = true) {
  epoch++; clearInterval(heartbeat); heartbeat = undefined
  const oldToken = token; token = ''
  if (notify && oldToken && remote) void remote('audio.close', { token: oldToken }).catch(() => {})
  controller?.abort(); controller = undefined; node?.disconnect(); node = undefined
  stream?.getTracks().forEach(track => track.stop()); stream = undefined
  void context?.close().catch(() => {}); context = undefined; audioStatus.value = 'idle'
}
export async function openCallAudio(rpc: Rpc, controlReady: Promise<boolean> = Promise.resolve(true)) {
  if (audioStatus.value !== 'idle') return
  if (!isSecureContext || location.protocol !== 'https:' || !navigator.mediaDevices?.getUserMedia) return
  remote = rpc; audioStatus.value = 'opening'; audioError.value = ''
  const current = ++epoch, abort = controller = new AbortController()
  try {
    // Both operations are invoked synchronously inside the initiating gesture.
    const mediaPromise = navigator.mediaDevices.getUserMedia(constraints)
    void mediaPromise.catch(() => {}) // also handled if AudioContext creation fails
    const ctx = context = new AudioContext()
    // A denied mic may close the context before resume settles in WebKit.
    const resume = ctx.resume().then(() => true, () => false)
    const media = await mediaPromise
    if (current !== epoch) { media.getTracks().forEach(track => track.stop()); return }
    if (!await controlReady || current !== epoch) { media.getTracks().forEach(track => track.stop()); if (current === epoch) closeCallAudio(false); return }
    stream = media; microphonePermission.value = 'granted'; if (!await resume) throw Error('通话音频已断开'); await ctx.audioWorklet.addModule(workletUrl)
    if (current !== epoch) return
    const worklet = node = new AudioWorkletNode(ctx, '39wrt-call-audio', { outputChannelCount: [1] })
    const output = ctx.createGain(); output.gain.value = 1
    ctx.createMediaStreamSource(media).connect(worklet); worklet.connect(output); output.connect(ctx.destination)
    worklet.port.postMessage({ type: 'mute', value: microphoneMuted.value })
    const session = await rpc<{ token: string; url: string }>('audio.open', { require_call: true })
    if (current !== epoch) { void rpc('audio.close', { token: session.token }).catch(() => {}); return }
    token = session.token
    const prefix = new TextEncoder().encode(token + '\nU'), frames: ArrayBuffer[] = []
    let uploading = false
    async function upload() {
      if (uploading || frames.length < 5 || current !== epoch) return
      uploading = true; const batch = frames.splice(0, 5)
      try {
        const response = await fetch('/api/callaudio', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: new Blob([prefix, ...batch]), signal: abort.signal, credentials: 'same-origin', cache: 'no-store' })
        if (!response.ok) throw Error('通话音频已断开')
      } catch { if (current === epoch) { closeCallAudio(); audioError.value = '通话音频已断开' } }
      finally { uploading = false; if (frames.length >= 5) void upload() }
    }
    worklet.port.onmessage = ({ data }) => {
      if (data.type !== 'pcm' || audioStatus.value !== 'active') return
      frames.push(data.buffer); if (frames.length > 10) frames.splice(0, frames.length - 10)
      void upload()
    }
    audioStatus.value = 'connected'
    heartbeat = setInterval(() => { void rpc('audio.keepalive', { token }).catch(() => { if (current === epoch) closeCallAudio(false) }) }, 4000)
    let carry = new Uint8Array(0)
    while (current === epoch) {
      const began = performance.now()
      const response = await fetch('/api/callaudio', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: token + '\nD', signal: abort.signal, credentials: 'same-origin', cache: 'no-store' })
      if (!response.ok || !response.body) throw Error('通话音频已断开')
      if (current !== epoch) { await response.body.cancel(); return }
      const windowMs = Number(response.headers.get('X-FWA-Audio-Window'))
      const reader = response.body.getReader()
      try {
        while (current === epoch) {
          const result = await reader.read(); if (result.done) break
          // HTTP chunks need not align to signed 16-bit samples.
          const combined = new Uint8Array(carry.length + result.value.length); combined.set(carry); combined.set(result.value, carry.length)
          const even = combined.length & ~1, pcm = combined.slice(0, even).buffer
          carry = combined.slice(even); if (even) worklet.port.postMessage({ type: 'pcm', buffer: pcm }, [pcm])
        }
      } finally { reader.releaseLock() }
      // Only the bounded server window permits a transparent reconnect. An
      // early EOF or unexpected response remains a visible media failure.
      if (current === epoch && (windowMs !== 20000 || performance.now() - began < windowMs - 1000)) throw Error('通话音频已断开')
    }
    if (current === epoch) throw Error('通话音频已断开')
  } catch (error) {
    if (current === epoch) {
      closeCallAudio()
      audioError.value = error instanceof DOMException && ['NotAllowedError', 'NotFoundError'].includes(error.name) ? '麦克风不可用' : '通话音频已断开'
    }
  }
}
