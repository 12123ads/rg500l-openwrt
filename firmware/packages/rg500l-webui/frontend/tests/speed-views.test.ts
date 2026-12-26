import assert from 'node:assert/strict'
import test, { after } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { createSSRApp } from 'vue'
import { renderToString } from 'vue/server-renderer'

const server = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false, appType: 'custom', logLevel: 'silent',
  plugins: [vue()],
  server: { middlewareMode: true },
})
const { default: SpeedGauge } = await server.ssrLoadModule('/src/components/SpeedGauge.vue') as { default: unknown }
const { default: SpeedCurve } = await server.ssrLoadModule('/src/components/SpeedCurve.vue') as { default: unknown }
const { phaseStep } = await server.ssrLoadModule('/src/composables/useSpeedtest.ts') as {
  phaseStep: (value: unknown) => string
}
after(() => server.close())

const render = (component: unknown, props: Record<string, unknown>) => renderToString(createSSRApp(component as never, props))
const attribute = (html: string, pattern: RegExp) => html.match(pattern)?.[1] ?? ''
const numbers = (path: string) => (path.match(/-?[0-9]+(?:\.[0-9]+)?/g) ?? []).map(Number)

const arc = (html: string) => Number(attribute(html, /stroke-dasharray="([0-9.]+)/))
const angle = (html: string) => Number(attribute(html, /speed-gauge__needle[^>]+style="transform:rotate\(([-0-9.]+)deg\)/))

test('the gauge arc and needle move with the rate reported during the transfer', async () => {
  const slow = await render(SpeedGauge, { rate: 10, phase: 'download', busy: true })
  const fast = await render(SpeedGauge, { rate: 60, phase: 'download', busy: true })
  assert.ok(arc(slow) > 0 && arc(fast) > arc(slow), `${arc(slow)} -> ${arc(fast)}`)
  assert.ok(angle(fast) > angle(slow), `${angle(slow)} -> ${angle(fast)}`)
  assert.match(slow, />10\.0<\/strong>/)
  assert.match(fast, />60\.0<\/strong>/)
})

test('the internet curve keeps advancing past the LAN test duration', async () => {
  // The router reports elapsed seconds for the whole internet run; the LAN
  // duration is 6 s, so a fixed axis would pin every later point to the edge.
  const samples = Array.from({ length: 20 }, (_, i) => ({ phase: 'download', t: i + 1, mbps: 40 + i }))
  const html = await render(SpeedCurve, { samples, seconds: 6 })
  const x = numbers(attribute(html, /d="([^"]+)" class="speed-curve__download"/)).filter((_, i) => i % 2 === 0)
  // A fixed axis would put every sample at 6 s or later on 592.
  assert.ok(Math.min(...x) > 8 && Math.min(...x) < 100)
  assert.equal(Math.max(...x), 592)
  assert.ok(new Set(x).size >= 30, `only ${new Set(x).size} distinct x`)
  assert.equal(x.filter(value => value === 592).length, 1)
})

test('a LAN curve still fills its configured duration', async () => {
  const samples = Array.from({ length: 6 }, (_, i) => ({ phase: 'download', t: i, mbps: 300 }))
  const html = await render(SpeedCurve, { samples, seconds: 6 })
  const x = numbers(attribute(html, /d="([^"]+)" class="speed-curve__download"/)).filter((_, i) => i % 2 === 0)
  assert.equal(Math.min(...x), 8)
  assert.ok(Math.abs(x.at(-1)! - 494.6667) < 0.01)
})

test('the backend ping stage drives the latency step, not node selection', () => {
  assert.equal(phaseStep('ping'), 'latency')
  assert.equal(phaseStep('download'), 'download')
  assert.equal(phaseStep('upload'), 'upload')
  assert.equal(phaseStep(''), 'selecting')
  assert.equal(phaseStep(undefined), 'selecting')
})
