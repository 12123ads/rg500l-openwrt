import assert from 'node:assert/strict'
import test, { after, mock } from 'node:test'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

interface Ref<T> { value: T }
interface Speedtest {
  info: Ref<Record<string, unknown> | undefined>
  state: Ref<string>
  phase: Ref<string>
  busy: Ref<boolean>
  wanError: Ref<string>
  error: Ref<string>
  lanSamples: Ref<unknown[]>
  wanSamples: Ref<unknown[]>
  progress: Ref<number | null>
  refresh(): Promise<void>
  start(selected: string): Promise<void>
  stop(): void
}

const server = await createServer({
  root: fileURLToPath(new URL('..', import.meta.url)),
  configFile: false, appType: 'custom', logLevel: 'silent',
  server: { middlewareMode: true },
})
const { useSpeedtest } = await server.ssrLoadModule('/src/composables/useSpeedtest.ts') as {
  useSpeedtest: () => Speedtest
}
after(() => server.close())

// The composable reads window and location at call time, not at import time.
const globals = globalThis as Record<string, unknown>
globals.window = { addEventListener() {}, removeEventListener() {} }
globals.location = new URL('http://10.0.0.1/rg500l-webui/')

const reply = (data: unknown) => ({ ok: true, status: 200, headers: { get: () => null }, json: async () => data })
const RUNNING = { running: true, pid: 111, started: 222, phase: 'download', elapsed: 5, mbps: 120, progress: 40 }
const OWN_JOB = { running: true, pid: 111, started: 222 }

// A scripted ubus/rpcd stand-in shaped like the real librespeed status. The LAN
// test is enabled, so a stop that wrongly continued into it would request the
// 8989 backend and fail the assertion.
function install(status: (call: number) => unknown, afterStatus?: (call: number) => void) {
  let calls = 0, stops = 0, lan = 0
  globals.fetch = async (input: unknown, init: unknown) => {
    const url = new URL(String(input), 'http://10.0.0.1')
    if (url.port === '8989') { lan++; throw new Error('LAN test started after a stop') }
    if (url.pathname.endsWith('/rg500l-webui/session')) {
      if (url.searchParams.has('scope')) return reply({ access: true })
      return reply({ username: 'root', sid: 'sid', token: 'token' })
    }
    if (url.pathname !== '/ubus/') throw new Error('unexpected fetch ' + url.href)
    const raw = init !== null && typeof init === 'object' && 'body' in init ? init.body : undefined
    // rpc.ts posts a JSON-RPC call; only these fields matter here.
    const body = JSON.parse(String(raw)) as { id: number; params: string[] }
    const [, object, method] = body.params
    let result: unknown = {}
    if (object === 'uci' && method === 'get') result = { values: { enabled: '1', bind_address: '10.0.0.1' } }
    else if (object === 'network.interface.lan' && method === 'status') result = { 'ipv4-address': [{ address: '10.0.0.1' }], up: true }
    else if (object === 'librespeed' && method === 'config') result = { interface: 'wan' }
    else if (object === 'librespeed' && method === 'start') result = { started: true }
    else if (object === 'librespeed' && method === 'status') {
      const call = ++calls
      result = status(call)
      afterStatus?.(call)
    }
    else if (object === 'librespeed' && method === 'stop') { stops++; result = { stopped: true } }
    else if (object === 'librespeed' && method === 'result') result = {}
    else throw new Error(`unexpected ubus call ${object}.${method}`)
    return reply({ jsonrpc: '2.0', id: body.id, result: [0, result] })
  }
  return { stops: () => stops, lan: () => lan }
}

// phase=cancelled and an empty wanError is what makes the page print 测速已停止
// instead of the node-selection error line.
const assertStopped = (speed: Speedtest) => {
  assert.equal(speed.state.value, 'cancelled')
  assert.equal(speed.phase.value, 'cancelled')
  assert.equal(speed.wanError.value, '')
  assert.equal(speed.error.value, '')
  assert.equal(speed.busy.value, false)
  assert.equal(speed.progress.value, null)
  assert.equal(speed.lanSamples.value.length, 0)
}

test('stopping during the internet stage cancels it and stops only its own job', async () => {
  let speed: Speedtest | undefined
  // The user presses stop right after admission, while the router is still running.
  const stub = install(call => call === 1 ? RUNNING : OWN_JOB, call => { if (call === 1) speed?.stop() })
  speed = useSpeedtest()
  await speed.refresh()
  assert.equal(speed.info.value?.lan, true)
  await speed.start('auto')
  assertStopped(speed)
  assert.equal(stub.lan(), 0)
  assert.equal(stub.stops(), 1)
})

test('a job replaced by another run is never stopped and still does not reach the LAN test', async () => {
  let speed: Speedtest | undefined
  const stub = install(call => call === 1 ? RUNNING : { running: true, pid: 999, started: 888 }, call => { if (call === 1) speed?.stop() })
  speed = useSpeedtest()
  await speed.refresh()
  await speed.start('auto')
  assertStopped(speed)
  assert.equal(stub.lan(), 0)
  assert.equal(stub.stops(), 0)
})

test('a backend "stopped" is the same cancellation, without a local abort or a stop call', async () => {
  mock.timers.enable({ apis: ['setTimeout'] })
  try {
    const stub = install(call => call === 1 ? RUNNING : { running: false, last_error: 'stopped' })
    const speed = useSpeedtest()
    await speed.refresh()
    const run = speed.start('auto')
    // Let the admission and the first poll's pause arm, then cross the interval.
    for (let i = 0; i < 5; i++) {
      for (let j = 0; j < 50; j++) await Promise.resolve()
      mock.timers.tick(1000)
    }
    await run
    assertStopped(speed)
    assert.equal(stub.lan(), 0)
    assert.equal(stub.stops(), 0)
  } finally {
    mock.timers.reset()
  }
})
