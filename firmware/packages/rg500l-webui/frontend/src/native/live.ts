import { computed, shallowRef, type ShallowRef } from 'vue'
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
  registration: { observed_at_ms: number; ttl_ms: number; rat: string; operator: string; plmn?: string; mcc?: string; mnc?: string } | null
  context?: { observed_at_ms: number; ttl_ms: number; data: Fields } | null
  extras?: Record<string, { observed_at_ms: number; ttl_ms: number; fresh_ms?: number; data: Fields }> | null
}
export interface Observation {
  boot: string
  generation: string | null
  stamp: number
  ttl: number
  fresh?: number
  age?: number
  recent?: boolean
  data: Fields
}
interface SlotClock {
  now(): number
  schedule(fn: () => void, ms: number): number
  cancel(id: number): void
}
const slotClock: SlotClock = {
  now: () => performance.now(),
  schedule: (fn, ms) => window.setTimeout(fn, ms),
  cancel: id => window.clearTimeout(id),
}
interface ObservationSlot {
  value: ShallowRef<Observation | null>
  recent: ShallowRef<boolean>
  age: ShallowRef<number>
  clear(): void
  accept(next: Observation | null, deviceNow: number, started: number): void
}

// Each source owns a local fresh/expiry clock. A late or missing HTTP frame
// cannot keep an observation fresh, and a reboot with a smaller device uptime
// starts from its own observed age instead of the previous boot's clock.
export function createObservation(clock: SlotClock = slotClock): ObservationSlot {
  const value = shallowRef<Observation | null>(null)
  const recent = shallowRef(false), age = shallowRef(0)
  let last: Observation | null = null, freshDeadline = 0, ttlDeadline = 0
  let freshTimer: number | undefined
  let ttlTimer: number | undefined
  function stop() {
    if (freshTimer !== undefined) clock.cancel(freshTimer)
    if (ttlTimer !== undefined) clock.cancel(ttlTimer)
    freshTimer = ttlTimer = undefined
  }
  function clear() {
    stop()
    value.value = last = null
    recent.value = false
    age.value = 0
  }
  function accept(next: Observation | null, deviceNow: number, started: number) {
    if (!next || !Number.isFinite(next.stamp) || !(next.stamp <= deviceNow && deviceNow - next.stamp < next.ttl)) {
      clear()
      return
    }
    const observedAge = deviceNow - next.stamp
    const freshRemaining = (next.fresh ?? next.ttl) - observedAge
    const ttlRemaining = next.ttl - observedAge
    const same = last?.boot === next.boot && last.generation === next.generation && last.stamp === next.stamp
    if (same) {
      // Re-reading the same observation can only shorten its display; its age
      // still grows with the new frame.
      freshDeadline = Math.min(freshDeadline, started + freshRemaining)
      ttlDeadline = Math.min(ttlDeadline, started + ttlRemaining)
      age.value = Math.max(age.value, observedAge)
    } else {
      freshDeadline = started + freshRemaining
      ttlDeadline = started + ttlRemaining
      age.value = observedAge
      recent.value = freshRemaining <= 0
    }
    last = next
    stop()
    const now = clock.now()
    const freshDelay = freshDeadline - now
    if (freshDelay <= 0) recent.value = true
    else freshTimer = clock.schedule(() => {
      freshTimer = undefined
      recent.value = true
      age.value = Math.max(age.value, observedAge + (clock.now() - started))
    }, Math.ceil(freshDelay))
    const ttlDelay = ttlDeadline - now
    if (ttlDelay <= 0) {
      value.value = null
      last = null
      recent.value = false
      return
    }
    value.value = next
    ttlTimer = clock.schedule(() => {
      if (freshTimer !== undefined) { clock.cancel(freshTimer); freshTimer = undefined }
      value.value = null
      last = null
      recent.value = false
    }, Math.ceil(ttlDelay))
  }
  return { value, recent, age, clear, accept }
}

export function useLiveSource(kind: 'host' | 'radio', view?: 'overview', sections?: () => string) {
  const sample = createObservation(), registration = createObservation(), context = createObservation()
  const extras = shallowRef<Record<string, ObservationSlot>>({})
  // fresh_ms separates real-time from the finite recency tail. Each slot's own
  // local timers flip the marker and clear its value; no global device clock.
  const extrasView = computed(() => {
    const out: Record<string, Observation> = {}
    for (const [name, entry] of Object.entries(extras.value)) {
      const value = entry.value.value
      if (!value) continue
      out[name] = { ...value, age: entry.age.value, recent: entry.recent.value }
    }
    return out
  })
  function clear() {
    sample.clear(); registration.clear(); context.clear()
    for (const entry of Object.values(extras.value)) entry.clear()
    extras.value = {}
  }
  useVisibleRead(async signal => {
    const started = performance.now()
    const frame = await liveFrame<Frame>(kind, AbortSignal.any([signal, AbortSignal.timeout(12000)]),
      { view, ...(sections ? { sections: sections() } : {}) })
    return { frame, started }
  }, ({ frame, started }) => {
    const { boot_id: boot, modem_generation: generation, now_ms: now, registration: reg } = frame
    sample.accept(frame.sample && { boot, generation, stamp: frame.sample.observed_at_ms, ttl: frame.ttl_ms, data: frame.sample.data }, now, started)
    registration.accept(reg && { boot, generation, stamp: reg.observed_at_ms, ttl: reg.ttl_ms, data: reg }, now, started)
    const ctx = frame.context
    context.accept(ctx ? { boot, generation, stamp: ctx.observed_at_ms, ttl: ctx.ttl_ms, data: ctx.data } : null, now, started)
    const next: Record<string, ObservationSlot> = {}
    for (const [rawName, entry] of Object.entries(frame.extras ?? {})) {
      if (!entry || entry.observed_at_ms == null || entry.ttl_ms == null) continue
      const name = rawName.replace(/^cellular\./, '')
      const target = extras.value[name] ?? createObservation()
      target.accept({ boot, generation, stamp: entry.observed_at_ms, ttl: entry.ttl_ms,
        fresh: typeof entry.fresh_ms === 'number' && Number.isFinite(entry.fresh_ms) && entry.fresh_ms > 0
          ? Math.min(entry.fresh_ms, entry.ttl_ms) : entry.ttl_ms, data: entry.data }, now, started)
      next[name] = target
    }
    // The collector returns its complete authorized topic set. An omitted or
    // null extras object means no topic is authorized; old values must not
    // survive until their previous TTL.
    for (const [name, slot] of Object.entries(extras.value)) if (!next[name]) slot.clear()
    extras.value = next
  }, error => {
    if (error instanceof RpcError && (error.code === 401 || error.code === 403)) clear()
  }, result => Math.max(100, Math.min(1000, result?.frame.retry_ms || 1000)), clear)
  return { sample: sample.value, registration: registration.value, context: context.value, extras: extrasView }
}
