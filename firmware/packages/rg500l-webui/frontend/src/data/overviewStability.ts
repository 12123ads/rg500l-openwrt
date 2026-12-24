import { present } from './overview.ts'
type View = ReturnType<typeof present>

// A brief absent field is not an instruction to tear down a card. Grace is
// measured once, from the first missing sample, never renewed by more nulls.
export class OverviewStability {
  private previous = present(null)
  private context: string | null = null
  private pendingContext: { id: string; since: number } | null = null
  private missing = new Map<string, number>()
  apply(next: View, now: number, silenceSince?: number): View {
    if (next.context && next.context !== this.context) {
      if (!this.pendingContext || this.pendingContext.id !== next.context) this.pendingContext = { id: next.context, since: now }
      if (this.context && (next.rat === '—' || next.signal.every(value => value === null)) && now - this.pendingContext.since < 500) {
        // Hold the entire old cell together during a brief handover. Never put
        // an old cell's SINR beside the new cell's identity or addresses.
        for (const key of ['context', 'operator', 'rat', 'nsa', 'nr', 'bands', 'signal', 'ipv4', 'ipv6', 'qosContext', 'qci', 'ambrDown', 'ambrUp', 'configured', 'active', 'aggregationKnown', 'aggregationActiveKnown'] as const) (next as any)[key] = this.previous[key]
      } else {
        this.context = next.context; this.pendingContext = null; this.missing.clear()
        this.previous = next
        return next
      }
    }
    const old = this.previous
    const hold = <T>(key: string, value: T, prior: T, absent: boolean) => {
      if (!absent) { this.missing.delete(key); return value }
      if (!this.missing.has(key)) this.missing.set(key, silenceSince ?? now)
      return now - this.missing.get(key)! < 500 ? prior : value
    }
    const missingRat = next.rat === '—'
    next.rat = hold('rat', next.rat, old.rat, missingRat)
    if (missingRat && next.rat !== '—') next.nsa = old.nsa
    for (const key of ['operator', 'bands', 'ipv4', 'ipv6'] as const) next[key] = hold(key, next[key], old[key], next[key] === '—')
    next.signal = next.signal.map((value, i) => hold(`signal.${i}`, value, old.signal[i], value === null))
    next.system = { ...next.system }
    for (const key of ['cpu_percent', 'memory_percent', 'temperature_c', 'uptime_seconds']) {
      next.system[key] = hold(`system.${key}`, next.system[key], old.system[key], !Number.isFinite(next.system[key]))
    }
    for (const key of ['qci', 'ambrDown', 'ambrUp', 'down', 'up'] as const) next[key] = hold(key, next[key], old[key], next[key] === null)
    next.configured = hold('configured', next.configured, old.configured, !next.aggregationKnown)
    next.active = hold('active', next.active, old.active, !next.aggregationActiveKnown)
    next.uplink = hold('uplink', next.uplink, old.uplink, !next.identity)
    next.identity = hold('identity', next.identity, old.identity, !next.identity)
    this.previous = next
    return next
  }
}
