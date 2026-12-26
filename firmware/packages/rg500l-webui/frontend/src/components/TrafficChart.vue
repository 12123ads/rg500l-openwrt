<script setup lang="ts">
import { t } from '../i18n'
import { nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { useTrafficChart } from '../composables/useTrafficChart'
const props = defineProps<{ down: number | null; up: number | null; network: string; boot: string; uptime: number | null }>()
const history = ref<SVGGElement | null>(null)
const downGradient = ref<SVGLinearGradientElement | null>(null), upGradient = ref<SVGLinearGradientElement | null>(null)
const upDot = ref<SVGCircleElement | null>(null), downDot = ref<SVGCircleElement | null>(null)
const state = useTrafficChart(), motion = window.matchMedia('(prefers-reduced-motion: reduce)')
const id = useId(), clip = `traffic-clip-${id}`, fillDown = `traffic-fill-down-${id}`, fillUp = `traffic-fill-up-${id}`
const ns = 'http://www.w3.org/2000/svg'
type ChunkNodes = { group: SVGGElement; down: SVGPathElement; up: SVGPathElement; downArea: SVGPathElement; upArea: SVGPathElement }
const nodes = new Map<string, ChunkNodes>()
let frame = 0, timer: ReturnType<typeof setTimeout> | undefined, mounted = false, previousFrame = 0, generation = 0, stationary = false
function accept() { state.accept(props.network, props.boot, props.down, props.up, performance.now(), motion.matches, props.uptime) }
watch(() => [props.down, props.up, props.network, props.boot, props.uptime], () => {
  if (document.hidden) return
  accept()
  if (mounted) { stop(); animate(performance.now(), true) }
}, { immediate: true })
function attribute(node: Element | null, key: string, value: string) {
  if (node && node.getAttribute(key) !== value) node.setAttribute(key, value)
}
function createChunk(): ChunkNodes {
  const group = document.createElementNS(ns, 'g')
  const path = (name: string, fill?: string) => {
    const node = document.createElementNS(ns, 'path'); node.setAttribute('class', name)
    if (fill) node.setAttribute('fill', `url(#${fill})`)
    else node.setAttribute('vector-effect', 'non-scaling-stroke')
    group.appendChild(node); return node
  }
  const upArea = path('traffic-area', fillUp), downArea = path('traffic-area', fillDown)
  const up = path('traffic-up'), down = path('traffic-down')
  history.value!.appendChild(group)
  return { group, down, up, downArea, upArea }
}
function draw(now: number) {
  if (!history.value) return
  const result = state.timeline.frame(now), live = new Set<string>()
  stationary = result.stationary
  attribute(history.value, 'transform', `translate(${result.translate} 196) scale(1 ${result.scaleY}) translate(0 -196)`)
  const keepFill = `translate(0 196) scale(1 ${1 / result.scaleY}) translate(0 -196)`
  attribute(downGradient.value, 'gradientTransform', keepFill)
  attribute(upGradient.value, 'gradientTransform', keepFill)
  for (const chunk of result.chunks) {
    live.add(chunk.id)
    let node = nodes.get(chunk.id)
    if (!node) { node = createChunk(); nodes.set(chunk.id, node) }
    attribute(node.group, 'transform', `translate(${chunk.x} 0)`)
    attribute(node.down, 'd', chunk.down.path); attribute(node.up, 'd', chunk.up.path)
    attribute(node.downArea, 'd', chunk.down.area); attribute(node.upArea, 'd', chunk.up.area)
  }
  for (const [key, node] of nodes) if (!live.has(key)) { node.group.remove(); nodes.delete(key) }
  for (const [dot, value] of [[downDot.value, result.down], [upDot.value, result.up]] as const) {
    attribute(dot, 'visibility', value === null ? 'hidden' : 'visible')
    if (value !== null) attribute(dot, 'cy', value)
  }
}
function animate(now: number, force = false) {
  if (document.hidden) return
  if (force || now - previousFrame >= 1000 / 60 - 1) { draw(now); previousFrame = now }
  if (motion.matches || stationary) timer = setTimeout(() => animate(performance.now()), 1000)
  else frame = requestAnimationFrame(animate)
}
function stop() { generation++; cancelAnimationFrame(frame); clearTimeout(timer) }
function resume() {
  stop()
  if (document.hidden) { state.timeline.suspend(performance.now()); return }
  // Let useOverview expire any stale snapshot before reading its props. This
  // prevents a visible tab from briefly extending the pre-hide measured value.
  const current = generation
  void nextTick(() => { if (current === generation && mounted && !document.hidden) { accept(); animate(performance.now(), true) } })
}
onMounted(() => {
  mounted = true; resume()
  document.addEventListener('visibilitychange', resume); motion.addEventListener('change', resume)
})
onBeforeUnmount(() => {
  mounted = false; stop(); state.timeline.suspend(performance.now())
  document.removeEventListener('visibilitychange', resume); motion.removeEventListener('change', resume)
})
</script>
<template>
  <svg class="traffic-plot" viewBox="0 0 1000 200" preserveAspectRatio="none" role="img" :aria-label="t('下行和上行速率曲线')">
    <defs>
      <clipPath :id="clip"><rect x="0" y="0" width="1000" height="200" /></clipPath>
      <linearGradient ref="downGradient" :id="fillDown" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="200"><stop offset="0%" class="traffic-down-stop" stop-opacity=".12" /><stop offset="100%" class="traffic-down-stop" stop-opacity="0" /></linearGradient>
      <linearGradient ref="upGradient" :id="fillUp" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="200"><stop offset="0%" class="traffic-up-stop" stop-opacity=".09" /><stop offset="100%" class="traffic-up-stop" stop-opacity="0" /></linearGradient>
    </defs>
    <g :clip-path="`url(#${clip})`"><g ref="history" class="traffic-history" /></g>
    <circle ref="upDot" class="traffic-up-dot" cx="996" cy="196" r="2.8" />
    <circle ref="downDot" class="traffic-down-dot" cx="996" cy="196" r="2.8" />
  </svg>
</template>
<style scoped>
.traffic-plot { display: block; width: 100%; height: 100%; overflow: visible; }
.traffic-history :deep(.traffic-down),.traffic-history :deep(.traffic-up) { fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.traffic-history :deep(.traffic-down) { stroke: var(--accent); }.traffic-history :deep(.traffic-up) { stroke: var(--upload); }
.traffic-down-stop { stop-color: var(--accent); }.traffic-up-stop { stop-color: var(--upload); }
.traffic-down-dot { fill: var(--accent); }.traffic-up-dot { fill: var(--upload); }
.traffic-history :deep(.traffic-area) { stroke: none; }
</style>
