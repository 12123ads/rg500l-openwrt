import { shallowRef } from 'vue'
import { liveFrame, RpcError } from '../rpc'
import type { Fields } from './core'
import { useVisibleRead } from './visible'

interface Frame {
  boot_id: string
  modem_generation: string | null
  now_ms: number
  ttl_ms: number
  retry_ms: number
  sample: { observed_at_ms: number; data: Fields } | null
  registration: { observed_at_ms: number; ttl_ms: number; rat: string; operator: string } | null
}
export interface Observation {
  boot: string
  generation: string | null
  stamp: number
  ttl: number
  data: Fields
}

// Each source has its own expiry clock, even when the next request hangs.
// A cached observation can shorten its display lifetime but never extend it.
function observation() {
  const value = shallowRef<Observation | null>(null)
  let last: Observation | null = null, deadline = 0
  let timer: ReturnType<typeof setTimeout> | undefined
  function clear() {
    clearTimeout(timer)
    value.value = last = null
  }
  function accept(next: Observation | null, deviceNow: number, started: number) {
    if (!next || !Number.isFinite(next.stamp) || !(next.stamp <= deviceNow && deviceNow - next.stamp < next.ttl)) {
      clear()
      return
    }
    const expiry = started + next.ttl - (deviceNow - next.stamp)
    const same = last?.boot === next.boot && last.generation === next.generation && last.stamp === next.stamp
    deadline = same ? Math.min(deadline, expiry) : expiry
    last = next
    clearTimeout(timer)
    const remaining = deadline - performance.now()
    if (remaining <= 0) { value.value = null; return }
    if (!same) value.value = next
    timer = setTimeout(() => { value.value = null }, Math.ceil(remaining))
  }
  return { value, clear, accept }
}

export function useLiveSource(kind: 'host' | 'radio') {
  const sample = observation(), registration = observation()
  function clear() { sample.clear(); registration.clear() }
  useVisibleRead(async signal => {
    const started = performance.now()
    const frame = await liveFrame<Frame>(kind, AbortSignal.any([signal, AbortSignal.timeout(12000)]))
    return { frame, started }
  }, ({ frame, started }) => {
    const { boot_id: boot, modem_generation: generation, now_ms: now, registration: reg } = frame
    sample.accept(frame.sample && { boot, generation, stamp: frame.sample.observed_at_ms, ttl: frame.ttl_ms, data: frame.sample.data }, now, started)
    registration.accept(reg && { boot, generation, stamp: reg.observed_at_ms, ttl: reg.ttl_ms, data: reg }, now, started)
  }, error => {
    if (error instanceof RpcError && (error.code === 401 || error.code === 403)) clear()
  }, result => Math.max(100, Math.min(1000, result?.frame.retry_ms || 1000)), clear)
  return { sample: sample.value, registration: registration.value }
}
