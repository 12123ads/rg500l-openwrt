import { onBeforeUnmount, onMounted, watch, type Ref, type WatchSource } from 'vue'

type Anchor = { element: HTMLElement; top: number; left: number }
type Region = { element: HTMLElement; x: number; y: number; top: number; anchors: Anchor[] }
const fields = '[data-metric-row], [data-metric-field]'
const groups = '[data-carrier-key], [data-metric-group]'
const records = fields + ', ' + groups
const sections = '[data-metrics-anchor]'

/** Keep the record being read in place when live telemetry changes the layout. */
export function useMetricsScroll(root: Ref<HTMLElement | null>, source: WatchSource<unknown>) {
  let pointer: { x: number; y: number } | undefined
  let input = 0, capturedInput = 0, pageY = 0, width = 0, height = 0
  let pending = false
  let anchors: Anchor[] = [], regions: Region[] = []
  const position = (element: HTMLElement): Anchor => {
    const box = element.getBoundingClientRect()
    return { element, top: box.top, left: box.left }
  }
  function visible(element: HTMLElement, region?: HTMLElement) {
    const box = element.getBoundingClientRect()
    let top = Math.max(0, document.querySelector('.app-header')?.getBoundingClientRect().bottom ?? 0)
    let bottom = window.innerHeight, left = 0, right = window.innerWidth
    if (region) { const clip = region.getBoundingClientRect(); top = clip.top; bottom = clip.bottom; left = clip.left; right = clip.right }
    // Rows outside a nested table's scrollport are not reading candidates.
    for (let parent = element.parentElement; parent && parent !== root.value; parent = parent.parentElement) {
      if (!parent.matches('[data-metrics-window]')) continue
      const clip = parent.getBoundingClientRect()
      top = Math.max(top, clip.top); bottom = Math.min(bottom, clip.bottom)
      left = Math.max(left, clip.left); right = Math.min(right, clip.right)
      const head = element.closest('table')?.querySelector('thead th')?.getBoundingClientRect()
      if (head && head.height > 0) top = Math.max(top, head.bottom)
    }
    return box.bottom > top + 1 && box.top < bottom - 1 && box.right > left && box.left < right
  }
  const items = (scope: HTMLElement, selector: string, local = false) => [...scope.querySelectorAll<HTMLElement>(selector)]
    .filter(element => visible(element, local ? scope : undefined)).map(position).sort((a, b) => a.top - b.top || a.left - b.left)
  function indicated(element: Element | null) {
    const target = element?.closest<HTMLElement>(records + ', ' + sections)
    return target && root.value?.contains(target) && visible(target) ? position(target) : undefined
  }
  function move(event: PointerEvent) { pointer = event.pointerType === 'mouse' ? { x: event.clientX, y: event.clientY } : undefined }
  function interact() { input++ }
  function down(event: PointerEvent) { move(event); interact() }
  function leave() { pointer = undefined }
  onMounted(() => {
    window.addEventListener('pointermove', move, { passive: true })
    window.addEventListener('pointerdown', down, { passive: true })
    document.addEventListener('pointerleave', leave)
    window.addEventListener('wheel', interact, { passive: true })
    window.addEventListener('touchmove', interact, { passive: true })
    window.addEventListener('keydown', interact)
  })
  onBeforeUnmount(() => {
    window.removeEventListener('pointermove', move); window.removeEventListener('pointerdown', down)
    document.removeEventListener('pointerleave', leave)
    window.removeEventListener('wheel', interact); window.removeEventListener('touchmove', interact)
    window.removeEventListener('keydown', interact)
  })
  // Stable slots may update without rendering MetricsPage itself. Capture from
  // the telemetry source before any child patch; restore after all slot jobs.
  watch(source, () => {
    if (pending) return
    pending = true; anchors = []; regions = []
    const page = root.value
    if (!page) return
    capturedInput = input; pageY = window.scrollY; width = window.innerWidth; height = window.innerHeight
    const top = Math.max(0, document.querySelector('.app-header')?.getBoundingClientRect().bottom ?? 0)
    const data = items(page, fields), cards = items(page, sections)
    const active = document.activeElement as HTMLElement | null
    const focused = active?.matches(':focus-visible') && !active.matches('[data-metrics-window], [data-metrics-scroll]') && visible(active)
      ? indicated(active) : undefined
    const pointedElement = pointer ? document.elementFromPoint(pointer.x, pointer.y)?.closest(fields) : null
    const pointed = indicated(pointedElement ?? null)
    // Prefer the record already being read, not a later section heading that
    // may move as the current section changes. Explicit input still wins.
    const heading = cards.find(card => card.top >= top)
    const reading = data.find(record => record.top >= top) ?? data[0]
    anchors = [focused, pointed, reading, heading, ...data, ...cards]
      .filter((anchor): anchor is Anchor => !!anchor)
      // Inner movement is handled by that window's own scrollTop. Never drag
      // the entire page to compensate for a record leaving a bounded window.
      .map(anchor => { const region = anchor.element.closest<HTMLElement>('[data-metrics-window]'); return region ? position(region) : anchor })
      .filter((anchor, index, all) => all.findIndex(a => a.element === anchor.element) === index)
    for (const element of page.querySelectorAll<HTMLElement>('[data-metrics-window]')) {
      const rows = items(element, fields, true)
      const candidates = [...rows.filter(a => a.top >= element.getBoundingClientRect().top), ...rows, ...items(element, groups, true)]
      const preferred = [focused, pointed].find(a => a && element.contains(a.element))
      regions.push({ element, x: element.scrollLeft, y: element.scrollTop, top: element.getBoundingClientRect().top,
        anchors: preferred ? [preferred, ...candidates] : candidates })
    }
  }, { flush: 'sync' })
  watch(source, () => {
    if (!pending) return
    pending = false
    // Never replay an old position over input or a viewport change between
    // capture and paint. Compensation itself is synchronous, with no animation.
    if (input !== capturedInput || width !== window.innerWidth || height !== window.innerHeight) return
    for (const saved of regions) {
      const el = saved.element
      if (!el.isConnected) continue
      const anchor = saved.anchors.find(a => a.element.isConnected && el.contains(a.element))
      if (anchor) {
        const delta = anchor.element.getBoundingClientRect().top - anchor.top
        const sectionDelta = el.getBoundingClientRect().top - saved.top
        el.scrollTop += delta - sectionDelta
        el.scrollLeft = saved.x
      } else {
        el.scrollLeft = saved.x; el.scrollTop = saved.y
      }
    }
    // At the beginning of the page, stay at the beginning. Otherwise follow
    // a surviving keyed record, or another visible record if it disappeared.
    if (pageY <= 1) return
    const anchor = anchors.find(a => a.element.isConnected && root.value?.contains(a.element))
    if (!anchor) return
    const delta = anchor.element.getBoundingClientRect().top - anchor.top
    if (Math.abs(delta) > .5) window.scrollBy({ top: delta, behavior: 'instant' })
  }, { flush: 'post' })
  // User-driven expansion is not a telemetry update. This also invalidates a
  // pending capture if an explicit action arrives before the post-flush hook.
  return () => { input++ }
}
