import { finite } from './overview.ts'

type Channel = 'down' | 'up'
interface Point { time: number; down: number | null; up: number | null }
interface Knot { time: number; value: number | null }
interface Zoom { from: number; target: number; since: number }
interface Geometry { path: string; area: string }
interface Chunk { id: string; x: string; down: Geometry; up: Geometry }
const WINDOW_MS = 15000, POINT_MS = 50, CHUNK_MS = 1000
// A new peak gets 300 ms of scale lookahead. Each measured value is reached
// exactly, 1.3 s after arrival, even if another arrives in the meantime.
const SCALE_MS = 300, TRANSITION_MS = 1300
const LEFT = 4, RIGHT = 996, WIDTH = RIGHT - LEFT, PIXELS_PER_MS = WIDTH / WINDOW_MS
// The visible window's shared peak maps just below the top edge; both lines
// keep one linear scale so neither can look faster than it is.
const TOP = 8, BASELINE = 196
const ease = (t: number) => t * t * (3 - 2 * t)
const f = (v: number) => v.toFixed(2)

// Short-lived presentation history, never native measurements. Values stay in
// bits per second; only projection divides by the visible window's peak.
// A rate that is null or negative is a gap: no line and no contribution to the
// peak. suspend() marks unsampled hidden/off-page time the same way. Raw
// values/validity remain untouched, and fixed samples keep the display
// independent of frame rate.
export class TrafficTimeline {
  private points: Point[] = []
  private pens: Record<Channel, Knot[]> = { down: [], up: [] }
  private zoom: Zoom | null = null
  private reduced = false
  private savedAt: number | null = null
  private cache = new Map<string, { signature: string; down: Geometry; up: Geometry }>()
  private value(key: Channel, time: number) {
    const knots = this.pens[key]
    while (knots.length > 1 && knots[1].time <= time) knots.shift()
    const [from, to] = knots
    if (!from || from.value === null) return null
    if (!to || time <= from.time) return from.value
    const t = ease((time - from.time) / (to.time - from.time))
    return (1 - t) * from.value + t * to.value!
  }
  private point(time: number): Point {
    return { time, down: this.value('down', time), up: this.value('up', time) }
  }
  private sampleUntil(now: number) {
    if (this.savedAt === null || now - this.savedAt > WINDOW_MS) {
      const baseline = { down: null, up: null }
      this.points = [{ time: now - WINDOW_MS - 3 * POINT_MS, ...baseline }, { time: now - POINT_MS, ...baseline }, this.point(now)]
      this.savedAt = now
      this.cache.clear()
    } else {
      // Keep off-grid turning points as well as the regular drawing samples.
      // Otherwise a short peak between two ticks can disappear from history.
      while (true) {
        const tick: number = this.savedAt + POINT_MS
        const time = Math.min(tick, this.pens.down[1]?.time ?? Infinity, this.pens.up[1]?.time ?? Infinity)
        if (time > now) break
        if (time === tick) this.savedAt = time
        this.points.push(this.point(time))
      }
    }
    const clipTime = now - WINDOW_MS - LEFT / WIDTH * WINDOW_MS
    // Preserve two predecessors so pruning cannot alter the visible tangent.
    while (this.points.length > 3 && this.points[2].time < clipTime) this.points.shift()
  }
  // Both lines share the peak of what is still on screen, so the window can
  // grow and shrink with traffic. `points` is pruned to the drawn window plus
  // its two edge predecessors, whose only job is the entering interpolation;
  // a peak older than that cannot hold the scale. An all-zero window maps to
  // the baseline.
  private span(head: Point): number {
    let visible = Math.max(head.down ?? 0, head.up ?? 0)
    for (const p of this.points) visible = Math.max(visible, p.down ?? 0, p.up ?? 0)
    let peak = visible
    for (const key of ['down', 'up'] as const) {
      for (const knot of this.pens[key]) peak = Math.max(peak, knot.value ?? 0)
    }
    const target = peak || 1, zoom = this.zoom
    if (!zoom || this.reduced) {
      this.zoom = { from: target, target, since: head.time }
      return target
    }
    const t = ease(Math.min(1, (head.time - zoom.since) / SCALE_MS))
    // Interpolate pixels per bit so even a thousandfold change moves the
    // history continuously in screen space. Both directions use this gain.
    const span = Math.max(visible, t === 1 ? zoom.target : 1 / ((1 - t) / zoom.from + t / zoom.target))
    if (target !== zoom.target) this.zoom = { from: span, target, since: head.time }
    return span
  }
  private y(value: number, span: number): number {
    return BASELINE - Math.min(1, value / span) * (BASELINE - TOP)
  }
  set(down: number | null, up: number | null, now: number, reduced = false) {
    this.sampleUntil(now)
    this.reduced = reduced
    const growing = this.zoom && Math.max(finite(down) ?? 0, finite(up) ?? 0) > this.zoom.target
    const start = now + (growing && !reduced ? SCALE_MS : 0)
    let boundary = false
    for (const key of ['down', 'up'] as const) {
      const raw = finite(key === 'down' ? down : up), knots = this.pens[key]
      const last = knots.at(-1)
      if (raw === null || raw < 0) {
        if (last) { knots.length = 0; boundary = true }
      } else if (reduced || !last) {
        boundary = true
        knots.length = 0
        if (start > now) knots.push({ time: now, value: null })
        knots.push({ time: start, value: raw })
      } else if (raw !== last.value) {
        if (knots.length === 1) last.time = start
        else if (last.time < start) knots.push({ time: start, value: last.value })
        knots.push({ time: now + TRANSITION_MS, value: raw })
      }
    }
    const next = this.point(now)
    this.span(next)
    // Explicit discontinuities also survive a hide/show shorter than POINT_MS.
    if (boundary) {
      if (this.points.at(-1)?.time === now) this.points[this.points.length - 1] = next
      else this.points.push(next)
    }
  }
  suspend(now: number) {
    this.sampleUntil(now)
    this.pens.down.length = 0; this.pens.up.length = 0
    const gap = this.point(now)
    if (this.points.at(-1)?.time === now) this.points[this.points.length - 1] = gap
    else this.points.push(gap)
  }
  reset() {
    this.points = []; this.savedAt = null; this.cache.clear()
    this.pens.down.length = 0; this.pens.up.length = 0; this.zoom = null
  }
  private geometry(points: Point[], first: number, last: number, key: Channel, origin: number, span: number): Geometry {
    const x = (time: number) => (time - origin) * PIXELS_PER_MS
    const slope = (a: number, b: number): number | null => {
      if (a < 0 || b >= points.length || points[a][key] === null || points[b][key] === null) return null
      return (this.y(points[b][key]!, span) - this.y(points[a][key]!, span)) / (x(points[b].time) - x(points[a].time))
    }
    const tangent = (i: number) => {
      const a = slope(i - 1, i), b = slope(i, i + 1)
      if (a === null) return b ?? 0
      if (b === null) return a
      const before = points[i].time - points[i - 1].time, after = points[i + 1].time - points[i].time
      const w1 = 2 * after + before, w2 = after + 2 * before
      return a * b <= 0 ? 0 : (w1 + w2) / (w1 / a + w2 / b)
    }
    let path = '', area = '', run = '', runStart = 0, runEnd = 0
    const close = () => { if (run) { area += `${run}L${f(runEnd)},${BASELINE}L${f(runStart)},${BASELINE}Z`; run = '' } }
    for (let i = first; i <= last; i++) {
      const a = points[i - 1], b = points[i]
      if (a[key] === null || b[key] === null) { close(); continue }
      const ax = x(a.time), bx = x(b.time), dx = (bx - ax) / 3, ay = this.y(a[key]!, span), by = this.y(b[key]!, span)
      if (!run) { run = `M${f(ax)},${f(ay)}`; path += run; runStart = ax }
      const segment = `C${f(ax + dx)},${f(ay + tangent(i - 1) * dx)} ${f(bx - dx)},${f(by - tangent(i) * dx)} ${f(bx)},${f(by)}`
      path += segment; run += segment; runEnd = bx
    }
    close()
    return { path, area }
  }
  frame(now: number) {
    this.sampleUntil(now)
    const head = this.point(now), fixed = this.points, span = this.span(head), chunks: Chunk[] = []
    // Only reproject cached paths when we cross a power of two. Between
    // those boundaries one shared SVG transform scales every chunk and area.
    const basis = 2 ** Math.ceil(Math.log2(span)), scaleY = basis / span
    // A full window at one level is visually stationary. Keep sampling the
    // bounded timeline, but do not rewrite or translate identical SVG paths.
    const settled = this.pens.down.length <= 1 && this.pens.up.length <= 1 && span === this.zoom?.target
    if (settled && fixed[0].time <= now - WINDOW_MS - LEFT / PIXELS_PER_MS && fixed.every(p => p.down === head.down && p.up === head.up)) {
      const signature = JSON.stringify([head.down, head.up, basis])
      let cached = this.cache.get('steady')
      if (!cached || cached.signature !== signature) {
        const geometry = (value: number | null): Geometry => {
          if (value === null) return { path: '', area: '' }
          const at = f(this.y(value, basis)), path = `M-4,${at}C329.33,${at} 662.67,${at} 996,${at}`
          return { path, area: `${path}L996,${BASELINE}L-4,${BASELINE}Z` }
        }
        cached = { signature, down: geometry(head.down), up: geometry(head.up) }
        this.cache.clear(); this.cache.set('steady', cached)
      }
      return { chunks: [{ id: 'steady', x: '0', down: cached.down, up: cached.up }], stationary: true, translate: '0', scaleY, down: head.down === null ? null : f(this.y(head.down, span)), up: head.up === null ? null : f(this.y(head.up, span)), time: now }
    }
    // Coordinates stay within one minute, even after days of continuous use.
    // Rebase transforms together; immutable local path coordinates never drift.
    const origin = Math.floor(now / 60000) * 60000
    const offset = (time: number) => f((time - origin) * PIXELS_PER_MS)
    const live = new Set<string>()
    let first = 1
    // A mature segment has its next fixed neighbour: both Hermite tangents are
    // final. Only the growing one-second chunk and the two-segment tail change,
    // apart from an occasional change of projection basis.
    while (first < fixed.length - 1) {
      const bucket = Math.floor(fixed[first].time / CHUNK_MS), id = String(bucket)
      let last = first
      while (last + 1 < fixed.length - 1 && Math.floor(fixed[last + 1].time / CHUNK_MS) === bucket) last++
      const at = bucket * CHUNK_MS
      const signature = JSON.stringify([last - first + 1, basis, fixed[first - 2] ?? null, fixed[first - 1], fixed[last], fixed[last + 1]])
      let cached = this.cache.get(id)
      if (!cached || cached.signature !== signature) {
        cached = { signature, down: this.geometry(fixed, first, last, 'down', at, basis), up: this.geometry(fixed, first, last, 'up', at, basis) }
        this.cache.set(id, cached)
      }
      live.add(id); chunks.push({ id, x: offset(at), down: cached.down, up: cached.up }); first = last + 1
    }
    for (const id of this.cache.keys()) if (!live.has(id)) this.cache.delete(id)
    const tail = fixed.slice(-3), at = tail[1].time
    if (tail.at(-1)!.time !== now) tail.push(head)
    chunks.push({ id: 'tail', x: offset(at), down: this.geometry(tail, 2, tail.length - 1, 'down', at, basis), up: this.geometry(tail, 2, tail.length - 1, 'up', at, basis) })
    return { chunks, stationary: false, translate: f(RIGHT - (now - origin) * PIXELS_PER_MS), scaleY, down: head.down === null ? null : f(this.y(head.down, span)), up: head.up === null ? null : f(this.y(head.up, span)), time: now }
  }
  // Full projection is also a reference for geometric continuity tests.
  render(now: number) {
    this.sampleUntil(now)
    const head = this.point(now), points = this.points.at(-1)?.time === now ? this.points : [...this.points, head]
    const span = this.span(head)
    const origin = now - WINDOW_MS - LEFT / PIXELS_PER_MS
    const curve = (key: Channel) => ({ ...this.geometry(points, 1, points.length - 1, key, origin, span), pen: head[key] === null ? null : f(this.y(head[key]!, span)) })
    return { down: curve('down'), up: curve('up'), time: now, span }
  }
}
