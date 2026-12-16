import { chartLevel, finite } from './overview.ts'

type Channel = 'down' | 'up'
interface Point { time: number; down: number; up: number }
interface Pen { from: number; velocity: number; target: number; since: number }
const WINDOW_MS = 15000, RESPONSE_MS = 120, POINT_MS = 50
const LEFT = 4, RIGHT = 996, WIDTH = RIGHT - LEFT
const pen = (): Pen => ({ from: 0, velocity: 0, target: 0, since: 0 })

// Rendering history, not telemetry history: no interpolated point is published
// as a native measurement. A missing rate draws at zero without changing its
// unavailable telemetry status; the readout applies its own idle presentation.
export class TrafficTimeline {
  private points: Point[] = []
  private pens: Record<Channel, Pen> = { down: pen(), up: pen() }
  private savedAt: number | null = null
  private value(key: Channel, now: number) {
    // Critically damped tracking retains velocity when a new sample arrives.
    // Unlike restarting an ease-in/out, it does not flatten every sample join.
    const p = this.pens[key], elapsed = Math.max(0, now - p.since)
    const delta = p.from - p.target, slope = p.velocity + delta / RESPONSE_MS
    const decay = Math.exp(-elapsed / RESPONSE_MS)
    const value = p.target + (delta + slope * elapsed) * decay
    const velocity = (p.velocity - slope * elapsed / RESPONSE_MS) * decay
    if (Math.abs(value - p.target) < 0.00001 && Math.abs(velocity * RESPONSE_MS) < 0.00001) return { value: p.target, velocity: 0 }
    return { value: Math.max(0, Math.min(1, value)), velocity }
  }
  private point(time: number): Point {
    return { time, down: this.value('down', time).value, up: this.value('up', time).value }
  }
  private sampleUntil(now: number) {
    if (this.savedAt === null || now - this.savedAt > WINDOW_MS) {
      // Start outside the clip, so neither a round end cap nor the area closure
      // can enter the visible left edge, including on the first frame.
      this.points = [
        { time: now - WINDOW_MS - 3 * POINT_MS, down: 0, up: 0 },
        { time: now - POINT_MS, down: 0, up: 0 },
        this.point(now),
      ]
      this.savedAt = now
    } else {
      // Sample at fixed times, independently of display frame rate. set() calls
      // this before retargeting so frequent input cannot rewrite past points.
      while (this.savedAt + POINT_MS <= now) {
        this.savedAt += POINT_MS
        this.points.push(this.point(this.savedAt))
      }
    }
    const clipTime = now - WINDOW_MS - LEFT / WIDTH * WINDOW_MS
    // Two predecessors keep the tangent of the first visible segment intact
    // as old points leave. Retaining only one changes that tangent on pruning.
    while (this.points.length > 3 && this.points[2].time < clipTime) this.points.shift()
  }
  set(down: number | null, up: number | null, now: number, reduced = false) {
    this.sampleUntil(now)
    for (const key of ['down', 'up'] as const) {
      const raw = finite(key === 'down' ? down : up)
      const target = raw === null ? 0 : chartLevel(raw)
      if (target === this.pens[key].target && !reduced) continue
      const state = this.value(key, now)
      this.pens[key] = { from: reduced ? target : state.value, velocity: reduced ? 0 : state.velocity, target, since: now }
    }
    if (reduced && this.savedAt === now) this.points[this.points.length - 1] = this.point(now)
  }
  reset() {
    this.points = []; this.savedAt = null
    this.pens = { down: pen(), up: pen() }
  }
  render(now: number) {
    this.sampleUntil(now)
    const head = this.point(now)
    const cutoff = now - WINDOW_MS
    const points = this.points.at(-1)?.time === now ? this.points : [...this.points, head]
    const x = (t: number) => LEFT + (t - cutoff) / WINDOW_MS * WIDTH
    const y = (v: number) => 196 - v * 192
    const f = (v: number) => v.toFixed(2)
    function curve(key: Channel) {
      const pts = points.map(p => [x(p.time), y(p[key])])
      // Monotone Hermite tangents keep joins smooth without peaks overshooting.
      const slopes = pts.slice(1).map((p, i) => (p[1] - pts[i][1]) / (p[0] - pts[i][0]))
      const tangent = (i: number) => {
        if (!i) return slopes[0] || 0
        if (i === pts.length - 1) return slopes[i - 1] || 0
        const a = slopes[i - 1], b = slopes[i]
        const before = pts[i][0] - pts[i - 1][0], after = pts[i + 1][0] - pts[i][0]
        const w1 = 2 * after + before, w2 = after + 2 * before
        return a * b <= 0 ? 0 : (w1 + w2) / (w1 / a + w2 / b)
      }
      let path = `M${f(pts[0][0])},${f(pts[0][1])}`
      for (let i = 1; i < pts.length; i++) {
        const a = pts[i - 1], b = pts[i], dx = (b[0] - a[0]) / 3
        path += `C${f(a[0]+dx)},${f(a[1]+tangent(i-1)*dx)} ${f(b[0]-dx)},${f(b[1]-tangent(i)*dx)} ${f(b[0])},${f(b[1])}`
      }
      return { path, area: `${path}L996,196L${f(pts[0][0])},196Z`, pen: f(y(head[key])) }
    }
    return { down: curve('down'), up: curve('up'), time: now }
  }
}
