import type { MetricsSnapshot } from './metrics'

/** Next instant at which the current snapshot's visible data can change. */
export function nextMetricsExpiry(snapshot: MetricsSnapshot | null, elapsed = 0) {
  let next = Infinity
  for (const topic of Object.values(snapshot?.topics ?? {})) {
    if (!topic || topic.radio_epoch !== snapshot?.radio_epoch || !['ok', 'partial'].includes(topic.status)) continue
    const deadline = Number(topic.expires_in_ms)
    if (Number.isFinite(deadline) && deadline > Math.max(0, elapsed)) next = Math.min(next, deadline)
  }
  return next
}
