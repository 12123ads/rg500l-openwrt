import assert from 'node:assert/strict'
import test, { after } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

interface View { down: { path: string; area: string; pen: string | null }; up: { path: string; area: string; pen: string | null }; span: number }
interface Timeline {
  set(down: number | null, up: number | null, now: number, reduced?: boolean): void
  suspend(now: number): void
  reset(): void
  render(now: number): View
  frame(now: number): {
    chunks: { x: string; up: { path: string } }[]
    scaleY: number; stationary: boolean; down: string | null; up: string | null
  }
}
interface ChartState {
  timeline: Timeline
  accept(network: string, boot: string, down: number | null, up: number | null, now: number, reduced: boolean, uptime?: number | null): void
}

const server = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false, appType: 'custom', logLevel: 'silent',
  server: { middlewareMode: true },
})
const { TrafficTimeline } = await server.ssrLoadModule('/src/data/trafficTimeline.ts') as {
  TrafficTimeline: new () => Timeline
}
const { TrafficChartState } = await server.ssrLoadModule('/src/composables/useTrafficChart.ts') as {
  TrafficChartState: new () => ChartState
}
after(() => server.close())

const STEP = 50
// Reduced settles every sample at its measured rate, so a projection can be
// checked against the exact rates instead of an eased intermediate value.
function feed(timeline: Timeline, from: number, seconds: number, down: number | null, up: number | null) {
  const steps = Math.round(seconds * 1000 / STEP)
  for (let i = 0; i <= steps; i++) timeline.set(down, up, from + i * STEP, true)
  return from + steps * STEP
}
const xs = (path: string) => (path.match(/-?[0-9]+(?:\.[0-9]+)?/g) ?? []).map(Number).filter((_, i) => i % 2 === 0)
const ys = (path: string) => (path.match(/-?[0-9]+(?:\.[0-9]+)?/g) ?? []).map(Number).filter((_, i) => i % 2 === 1)

test('a short off-grid pulse rounds into its measured peak and returns without a trailing queue', () => {
  const timeline = new TrafficTimeline()
  timeline.set(1e8, 0, 0)
  const arrival = 1013
  timeline.set(1e8, 8e7, arrival)
  const heights: number[] = []
  for (let elapsed = 0; elapsed <= 1800; elapsed += 10) {
    if (elapsed === 230) timeline.set(1e8, 1.2e7, arrival + elapsed)
    heights.push(196 - Number(timeline.frame(arrival + elapsed).up))
  }
  const peak = 188 * .8, low = 188 * .12
  assert.ok(heights.every(h => h >= 0 && h <= peak + .01))
  const first = heights.findIndex(h => h >= .1 * peak), last = heights.findIndex(h => h >= .9 * peak)
  assert.ok(first >= 0 && (last - first) * 10 >= 600, 'the rise spans a visible part of the plot')
  const top = heights.findIndex(h => Math.abs(h - peak) < .01)
  assert.ok(top > last, 'the pulse reaches the actual measured rate')
  assert.ok(heights.slice(1, top + 1).every((h, i) => h >= heights[i]))
  assert.ok(heights.slice(top + 1).every((h, i) => h <= heights[top + i] && h >= low - .01))
  assert.ok(Math.abs(heights.at(-1)! - low) < .01)
  assert.ok(Math.abs(Math.min(...ys(timeline.render(3000).up.path)) - (196 - peak)) < .01)
})

test('an unchanged line moves continuously when a thousandfold peak arrives and leaves', () => {
  const timeline = new TrafficTimeline()
  timeline.set(1e6, 5e5, 0)
  let y = Number(timeline.frame(1000).up), maxJump = 0
  assert.equal(y, 102)
  timeline.set(1e9, 5e5, 1000)
  for (let t = 1000; t <= 21000; t += 20) {
    if (t === 3000) timeline.set(1e6, 5e5, t)
    const frame = timeline.frame(t), next = Number(frame.up)
    maxJump = Math.max(maxJump, Math.abs(next - y))
    assert.ok(Number(frame.down) >= 8 && next >= 102 && next <= 196)
    if (t === 2500) {
      assert.equal(frame.down, '8.00')
      assert.equal(frame.up, '195.91')
    }
    y = next
  }
  assert.ok(maxJump < 12, `an unchanged rate jumped by ${maxJump} SVG units in 20 ms`)
  assert.equal(y, 102)
  assert.ok(timeline.frame(21000).stationary)
})

test('adjacent SVG chunks share position and tangent on a moving slope', () => {
  const timeline = new TrafficTimeline()
  timeline.set(1e8, 0, 0)
  timeline.set(1e8, 8e7, 600)
  timeline.set(1e8, 2e7, 1600)
  const { chunks, scaleY } = timeline.frame(2460)
  const strokes = chunks.filter(c => c.up.path)
  let slopingSeam = false
  for (let i = 1; i < strokes.length; i++) {
    const a = strokes[i - 1], b = strokes[i]
    const ax = xs(a.up.path), ay = ys(a.up.path), bx = xs(b.up.path), by = ys(b.up.path)
    const end = ax.length - 1
    assert.ok(Math.abs(Number(a.x) + ax[end] - Number(b.x) - bx[0]) < .025)
    assert.ok(Math.abs(ay[end] - by[0]) * scaleY < .025)
    const outgoing = (ay[end] - ay[end - 1]) / (ax[end] - ax[end - 1])
    const incoming = (by[1] - by[0]) / (bx[1] - bx[0])
    assert.ok(Math.abs(outgoing - incoming) * scaleY < .06)
    if (Math.abs(outgoing) * scaleY > .1) slopingSeam = true
  }
  assert.ok(slopingSeam)
})

test('suspending an unfinished rise leaves a gap and discards its queued peak', () => {
  const state = new TrafficChartState()
  state.accept('wwan', 'boot', 1e6, 5e5, 0, false, 100)
  state.accept('wwan', 'boot', 1e6, 1e8, 1000, false, 101)
  state.accept('wwan', 'boot', null, null, 1115, false, 101)
  state.accept('wwan', 'boot', 1e6, 5e5, 1135, false, 101)
  const view = state.timeline.render(3000)
  assert.equal((view.up.path.match(/M/g) ?? []).length, 2)
  assert.equal((view.down.path.match(/M/g) ?? []).length, 2)
  assert.equal(view.span, 1e6)
  assert.equal(view.up.pen, '102.00')
})

test('a 0.1 Mbps window is drawn large instead of pinned to the baseline', () => {
  const timeline = new TrafficTimeline()
  const now = feed(timeline, 1000000, 2, 100000, 50000)
  const view = timeline.render(now)
  assert.equal(view.down.pen, '8.00')
  // Both lines share one scale: half the peak sits halfway up the plot.
  assert.equal(view.up.pen, '102.00')
  assert.equal(view.span, 100000)
  assert.ok(!view.down.path.includes('NaN'))
})

test('a 300 Mbps window keeps every rate below the top edge', () => {
  const timeline = new TrafficTimeline()
  const now = feed(timeline, 1000000, 2, 3e8, 1e8)
  const view = timeline.render(now)
  assert.equal(view.down.pen, '8.00')
  assert.equal(view.up.pen, '133.33')
  assert.ok(Math.min(...ys(view.down.path)) >= 8)
  assert.ok(Math.max(...ys(view.down.path)) <= 196)
})

test('the faster direction owns the top:10 Mbps upload beside 40 Mbps download stays low', () => {
  const timeline = new TrafficTimeline()
  const now = feed(timeline, 1000000, 2, 4e7, 1e7)
  const view = timeline.render(now)
  assert.equal(view.down.pen, '8.00')
  assert.equal(view.up.pen, '149.00')
})

test('the visible peak shrinking after it leaves the window rescales the rest', () => {
  const timeline = new TrafficTimeline()
  let now = feed(timeline, 1000000, 3, 1e8, 1e8)
  // One second later the 100 Mbps samples still set the shared scale.
  now = feed(timeline, now + STEP, 1, 1e6, 1e6)
  assert.equal(timeline.render(now).span, 1e8)
  assert.equal(timeline.render(now).down.pen, '194.12')
  // The last 100 Mbps sample stays visible for the full 15 s window.
  now = feed(timeline, now + STEP, 14, 1e6, 1e6)
  assert.equal(timeline.render(now).span, 1e8)
  // One more second pushes it past the window; the 1 Mbps samples are the peak.
  now = feed(timeline, now + STEP, 1, 1e6, 1e6)
  const view = timeline.render(now)
  assert.equal(view.span, 1e6)
  assert.equal(view.down.pen, '8.00')
})

test('an all-zero window is a flat baseline, not a division by zero', () => {
  const timeline = new TrafficTimeline()
  const now = feed(timeline, 1000000, 2, 0, 0)
  const view = timeline.render(now)
  assert.equal(view.down.pen, '196.00')
  assert.equal(view.up.pen, '196.00')
  assert.equal(view.span, 1)
  assert.deepEqual([...new Set(ys(view.down.path))], [196])
})

test('a missing channel leaves a gap instead of drawing a zero', () => {
  const timeline = new TrafficTimeline()
  let now = feed(timeline, 1000000, 1, 1e6, 1e6)
  now = feed(timeline, now + STEP, 1, 1e6, null)
  now = feed(timeline, now + STEP, 1, 1e6, 1e6)
  const view = timeline.render(now)
  assert.equal((view.down.path.match(/M/g) ?? []).length, 1)
  assert.equal((view.up.path.match(/M/g) ?? []).length, 2)
  assert.equal(view.up.pen, '8.00')
})

test('a full outage breaks both lines and the next sample starts a new run', () => {
  const timeline = new TrafficTimeline()
  let now = feed(timeline, 1000000, 1, 1e6, 1e6)
  timeline.suspend(now + STEP)
  now = feed(timeline, now + 2 * STEP, 1, 2e6, 2e6)
  const view = timeline.render(now)
  assert.equal((view.down.path.match(/M/g) ?? []).length, 2)
  assert.equal((view.up.path.match(/M/g) ?? []).length, 2)
})

test('reset drops the previous peak from the rescale', () => {
  const timeline = new TrafficTimeline()
  let now = feed(timeline, 1000000, 2, 1e8, 1e8)
  timeline.reset()
  now = feed(timeline, now + STEP, 2, 1e6, 1e6)
  const view = timeline.render(now)
  assert.equal(view.span, 1e6)
  assert.equal(view.down.pen, '8.00')
})

test('a redial, a new boot or a new interface clears the window and its scale', () => {
  const state = new TrafficChartState()
  let now = 1000000
  for (let i = 0; i < 10; i++) state.accept('ccmni2:4', 'boot:1', 1e8, 1e8, now += 1000, true, 5000 + i)
  assert.equal(state.timeline.render(now).span, 1e8)
  state.accept('ccmni2:4', 'boot:1', 1e6, 1e6, now += 1000, true, 2)
  assert.equal(state.timeline.render(now).span, 1e6)
  for (let i = 0; i < 10; i++) state.accept('ccmni2:4', 'boot:1', 2e8, 2e8, now += 1000, true, 10 + i)
  state.accept('ccmni2:4', 'boot:2', 1e6, 1e6, now += 1000, true, 20)
  assert.equal(state.timeline.render(now).span, 1e6)
  for (let i = 0; i < 10; i++) state.accept('ccmni2:4', 'boot:2', 3e8, 3e8, now += 1000, true, 30 + i)
  state.accept('ccmni3:5', 'boot:2', 1e6, 1e6, now += 1000, true, 40)
  assert.equal(state.timeline.render(now).span, 1e6)
})
