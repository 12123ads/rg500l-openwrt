import { chartLevel, finite } from './overview.ts'

type Channel = 'down' | 'up'
interface Point { time: number; down: number | null; up: number | null }
interface Pen { from: number; velocity: number; target: number; since: number; drawing: boolean }
interface Geometry { path: string; area: string }
interface Chunk { id: string; x: string; down: Geometry; up: Geometry }
const WINDOW_MS = 15000, RESPONSE_MS = 120, POINT_MS = 50, CHUNK_MS = 1000
const LEFT = 4, RIGHT = 996, WIDTH = RIGHT - LEFT, PIXELS_PER_MS = WIDTH / WINDOW_MS
const pen = (): Pen => ({ from: 0, velocity: 0, target: 0, since: 0, drawing: false })
const f = (v: number) => v.toFixed(2)
const y = (v: number) => 196 - v * 192

// Short-lived presentation history, never native measurements. Live unavailable
// rates ease to the presentation baseline; raw values/validity remain untouched.
// suspend() alone marks unsampled hidden/off-page time as a gap. Fixed samples
// keep the display independent of frame rate.
export class TrafficTimeline {
  private points: Point[] = []
  private pens: Record<Channel, Pen> = { down: pen(), up: pen() }
  private savedAt: number | null = null
  private cache = new Map<string, { signature: string; down: Geometry; up: Geometry }>()
  private value(key: Channel, now: number) {
    const p = this.pens[key], elapsed = Math.max(0, now - p.since)
    const delta = p.from - p.target, slope = p.velocity + delta / RESPONSE_MS
    const decay = Math.exp(-elapsed / RESPONSE_MS)
    const value = p.target + (delta + slope * elapsed) * decay
    const velocity = (p.velocity - slope * elapsed / RESPONSE_MS) * decay
    if (Math.abs(value - p.target) < 0.00001 && Math.abs(velocity * RESPONSE_MS) < 0.00001) return { value: p.target, velocity: 0 }
    return { value: Math.max(0, Math.min(1, value)), velocity }
  }
  private point(time: number): Point {
    return { time, down: this.pens.down.drawing ? this.value('down', time).value : null, up: this.pens.up.drawing ? this.value('up', time).value : null }
  }
  private sampleUntil(now: number) {
    if (this.savedAt === null || now - this.savedAt > WINDOW_MS) {
      const baseline = { down: this.pens.down.drawing ? 0 : null, up: this.pens.up.drawing ? 0 : null }
      this.points = [{ time: now - WINDOW_MS - 3 * POINT_MS, ...baseline }, { time: now - POINT_MS, ...baseline }, this.point(now)]
      this.savedAt = now
      this.cache.clear()
    } else {
      while (this.savedAt + POINT_MS <= now) {
        this.savedAt += POINT_MS
        this.points.push(this.point(this.savedAt))
      }
    }
    const clipTime = now - WINDOW_MS - LEFT / WIDTH * WINDOW_MS
    // Preserve two predecessors so pruning cannot alter the visible tangent.
    while (this.points.length > 3 && this.points[2].time < clipTime) this.points.shift()
  }
  set(down: number | null, up: number | null, now: number, reduced = false) {
    this.sampleUntil(now)
    let boundary = false
    for (const key of ['down', 'up'] as const) {
      const raw = finite(key === 'down' ? down : up), target = raw !== null && raw >= 0 ? chartLevel(raw) : 0
      const prior = this.pens[key]
      boundary ||= !prior.drawing
      if (prior.drawing && target === prior.target && !reduced) continue
      const state = this.value(key, now), settle = reduced || !prior.drawing
      this.pens[key] = { from: settle ? target : state.value, velocity: settle ? 0 : state.velocity, target, since: now, drawing: true }
    }
    // Explicit discontinuities also survive a hide/show shorter than POINT_MS.
    if (boundary || reduced) {
      const next = this.point(now)
      if (this.points.at(-1)?.time === now) this.points[this.points.length - 1] = next
      else this.points.push(next)
    }
  }
  suspend(now: number) {
    this.sampleUntil(now)
    this.pens.down.drawing = false; this.pens.up.drawing = false
    const gap = this.point(now)
    if (this.points.at(-1)?.time === now) this.points[this.points.length - 1] = gap
    else this.points.push(gap)
  }
  reset() {
    this.points = []; this.savedAt = null; this.cache.clear()
    this.pens = { down: pen(), up: pen() }
  }
  private geometry(points: Point[], first: number, last: number, key: Channel, origin: number): Geometry {
    const x = (time: number) => (time - origin) * PIXELS_PER_MS
    const slope = (a: number, b: number): number | null => {
      if (a < 0 || b >= points.length || points[a][key] === null || points[b][key] === null) return null
      return (y(points[b][key]!) - y(points[a][key]!)) / (x(points[b].time) - x(points[a].time))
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
    const close = () => { if (run) { area += `${run}L${f(runEnd)},196L${f(runStart)},196Z`; run = '' } }
    for (let i = first; i <= last; i++) {
      const a = points[i - 1], b = points[i]
      if (a[key] === null || b[key] === null) { close(); continue }
      const ax = x(a.time), bx = x(b.time), dx = (bx - ax) / 3, ay = y(a[key]!), by = y(b[key]!)
      if (!run) { run = `M${f(ax)},${f(ay)}`; path += run; runStart = ax }
      const segment = `C${f(ax + dx)},${f(ay + tangent(i - 1) * dx)} ${f(bx - dx)},${f(by - tangent(i) * dx)} ${f(bx)},${f(by)}`
      path += segment; run += segment; runEnd = bx
    }
    close()
    return { path, area }
  }
  frame(now: number) {
    this.sampleUntil(now)
    const head = this.point(now), fixed = this.points, chunks: Chunk[] = []
    // A full window at one level is visually stationary. Keep sampling the
    // bounded timeline, but do not rewrite or translate identical SVG paths.
    const settled = (['down', 'up'] as const).every(key => !this.pens[key].drawing || (head[key] === this.pens[key].target && this.value(key, now).velocity === 0))
    if (settled && fixed[0].time <= now - WINDOW_MS - LEFT / PIXELS_PER_MS && fixed.every(p => p.down === head.down && p.up === head.up)) {
      const signature = JSON.stringify([head.down, head.up])
      let cached = this.cache.get('steady')
      if (!cached || cached.signature !== signature) {
        const geometry = (value: number | null): Geometry => {
          if (value === null) return { path: '', area: '' }
          const at = f(y(value)), path = `M-4,${at}C329.33,${at} 662.67,${at} 996,${at}`
          return { path, area: `${path}L996,196L-4,196Z` }
        }
        cached = { signature, down: geometry(head.down), up: geometry(head.up) }
        this.cache.clear(); this.cache.set('steady', cached)
      }
      return { chunks: [{ id: 'steady', x: '0', down: cached.down, up: cached.up }], stationary: true, translate: '0', down: head.down === null ? null : f(y(head.down)), up: head.up === null ? null : f(y(head.up)), time: now }
    }
    // Coordinates stay within one minute, even after days of continuous use.
    // Rebase transforms together; immutable local path coordinates never drift.
    const origin = Math.floor(now / 60000) * 60000
    const offset = (time: number) => f((time - origin) * PIXELS_PER_MS)
    const live = new Set<string>()
    let first = 1
    // A mature segment has its next fixed neighbour: both Hermite tangents are
    // final. Only the growing one-second chunk and the two-segment tail change.
    while (first < fixed.length - 1) {
      const bucket = Math.floor(fixed[first].time / CHUNK_MS), id = String(bucket)
      let last = first
      while (last + 1 < fixed.length - 1 && Math.floor(fixed[last + 1].time / CHUNK_MS) === bucket) last++
      const at = bucket * CHUNK_MS
      const signature = JSON.stringify([last - first + 1, fixed[first - 2] ?? null, fixed[first - 1], fixed[last], fixed[last + 1]])
      let cached = this.cache.get(id)
      if (!cached || cached.signature !== signature) {
        cached = { signature, down: this.geometry(fixed, first, last, 'down', at), up: this.geometry(fixed, first, last, 'up', at) }
        this.cache.set(id, cached)
      }
      live.add(id); chunks.push({ id, x: offset(at), down: cached.down, up: cached.up }); first = last + 1
    }
    for (const id of this.cache.keys()) if (!live.has(id)) this.cache.delete(id)
    const tail = fixed.at(-1)?.time === now ? fixed : [...fixed, head]
    const at = fixed[Math.max(0, fixed.length - 2)].time
    chunks.push({ id: 'tail', x: offset(at), down: this.geometry(tail, Math.max(1, fixed.length - 1), tail.length - 1, 'down', at), up: this.geometry(tail, Math.max(1, fixed.length - 1), tail.length - 1, 'up', at) })
    return { chunks, stationary: false, translate: f(RIGHT - (now - origin) * PIXELS_PER_MS), down: head.down === null ? null : f(y(head.down)), up: head.up === null ? null : f(y(head.up)), time: now }
  }
  // Full projection is also a reference for geometric continuity tests.
  render(now: number) {
    this.sampleUntil(now)
    const head = this.point(now), points = this.points.at(-1)?.time === now ? this.points : [...this.points, head]
    const origin = now - WINDOW_MS - LEFT / PIXELS_PER_MS
    const curve = (key: Channel) => ({ ...this.geometry(points, 1, points.length - 1, key, origin), pen: head[key] === null ? null : f(y(head[key]!)) })
    return { down: curve('down'), up: curve('up'), time: now }
  }
}
