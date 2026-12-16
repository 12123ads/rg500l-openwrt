import { onMounted, onUnmounted, ref, shallowRef, type Ref } from 'vue'
import { deviceName, overview, rates, valid, type Modem, type Overview, type Sample, type Wan } from '../data/overview'
import { canReadSystem } from '../navigation'

export interface Panel {
  name: Ref<string>
  view: Ref<Overview>
  speed: Ref<{ down: number | null; up: number | null }>
  error: Ref<string>
  labels: Record<string, string>
  disabled(method: Method): boolean
  run(method: Method): Promise<void>
  refresh(): Promise<void>
}

export function useOverview(link: Link, rpc: Rpc, poll: Poll): Panel {
  const board = rpc.declare({ object: 'system', method: 'board', reject: true })
  const info = rpc.declare({ object: 'system', method: 'info', reject: true })
  const name = ref(deviceName(null))
  const view = shallowRef(overview({}, {}, {}, {}))
  const speed = shallowRef<{ down: number | null; up: number | null }>({ down: null, up: null })
  const error = ref(''), pending = ref(false), paused = ref(false)
  let modem: Modem = {}, wan: Wan = {}, previous: Sample | null = null
  let generation = 0, disposed = false, active: Promise<void> | undefined

  async function read(id: number) {
    const [b, i, status] = await Promise.all([
      canReadSystem ? board().catch(() => null) : null,
      canReadSystem ? info().catch(() => null) : null,
      link.read().catch(() => null)
    ])
    if (disposed || id !== generation) return
    if (b) name.value = deviceName(b.hostname)
    modem = status?.[0] ?? {}
    wan = status?.[1] ?? {}
    const failed = (canReadSystem && (!b || !i)) || !modem.modem || typeof wan.up !== 'boolean'
    error.value = failed ? '数据暂不可用' : ''
    const data = overview(b ?? {}, i ?? {}, modem, wan)
    view.value = data
    const sample = { online: data.online && !failed, device: data.device, time: performance.now(),
      uptime: wan.uptime ?? NaN, rx: modem.rx ?? '', tx: modem.tx ?? '' }
    speed.value = rates(previous, sample)
    previous = valid(sample) ? sample : null
  }

  function refresh() {
    if (disposed || paused.value || pending.value) return Promise.resolve()
    return fetchOnce()
  }
  function fetchOnce() {
    active ??= read(generation).finally(() => { active = undefined })
    return active
  }
  const controller = link.createController(async () => {
    await active
    if (!disposed && !paused.value) await fetchOnce()
  })
  function disabled(method: Method) {
    // The view changes with the raw snapshot, including pending-only WAN updates.
    return !view.value.modem || link.disabled(method, modem, wan, pending.value || paused.value || !!error.value)
  }
  async function run(method: Method) {
    if (disabled(method)) return
    generation++
    pending.value = true
    previous = null
    speed.value = { down: null, up: null }
    try {
      await controller.run(method, modem, wan)
    } catch {
      if (!disposed) error.value = '操作失败，请检查 WAN 协议与基带状态'
    } finally {
      pending.value = false
    }
  }
  function pause() {
    paused.value = true
    generation++
    previous = null
    speed.value = { down: null, up: null }
  }
  function resume() { paused.value = false }
  onMounted(() => {
    document.addEventListener('poll-stop', pause)
    document.addEventListener('poll-start', resume)
    poll.add(refresh, 5)
    void refresh()
  })
  onUnmounted(() => {
    disposed = true
    poll.remove(refresh)
    document.removeEventListener('poll-stop', pause)
    document.removeEventListener('poll-start', resume)
  })
  return { name, view, speed, error, labels: link.labels, disabled, run, refresh }
}
