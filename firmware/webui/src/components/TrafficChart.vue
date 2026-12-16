<script setup lang="ts">
import { t } from '../i18n'
import { onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { TrafficTimeline } from '../data/trafficTimeline'
const props = defineProps<{ down: number | null; up: number | null; source: string }>()
const upPath = ref<SVGPathElement | null>(null), downPath = ref<SVGPathElement | null>(null)
const upArea = ref<SVGPathElement | null>(null), downArea = ref<SVGPathElement | null>(null)
const upDot = ref<SVGCircleElement | null>(null), downDot = ref<SVGCircleElement | null>(null)
const timeline = new TrafficTimeline(), motion = window.matchMedia('(prefers-reduced-motion: reduce)')
const id = useId(), clip = `traffic-clip-${id}`, fillDown = `traffic-fill-down-${id}`, fillUp = `traffic-fill-up-${id}`
let frame = 0, timer: ReturnType<typeof setTimeout> | undefined, mounted = false, source = '', previousFrame = 0
watch(() => [props.down, props.up, props.source], () => {
  if (props.source && source && props.source !== source) timeline.reset()
  if (props.source) source = props.source
  timeline.set(props.down, props.up, performance.now(), motion.matches)
  if (mounted && motion.matches && !document.hidden) draw(performance.now())
}, { immediate: true })
function attribute(node: Element | null, key: string, value: string) {
  if (node && node.getAttribute(key) !== value) node.setAttribute(key, value)
}
function draw(now: number) {
  const paths = timeline.render(now)
  attribute(downPath.value, 'd', paths.down.path); attribute(upPath.value, 'd', paths.up.path)
  attribute(downArea.value, 'd', paths.down.area); attribute(upArea.value, 'd', paths.up.area)
  attribute(downDot.value, 'cy', paths.down.pen); attribute(upDot.value, 'cy', paths.up.pen)
}
function animate(now: number) {
  // The drawing clock never waits for a modem notification. Only these four
  // paths and two endpoint positions change; Vue does not rerender the card.
  if (document.hidden) return
  if (now - previousFrame >= 1000 / 60 - 1) { draw(now); previousFrame = now }
  if (motion.matches) timer = setTimeout(() => animate(performance.now()), 1000)
  else frame = requestAnimationFrame(animate)
}
function stop() { cancelAnimationFrame(frame); clearTimeout(timer) }
function resume() {
  stop()
  if (!document.hidden) {
    timeline.set(props.down, props.up, performance.now(), motion.matches)
    animate(performance.now())
  }
}
onMounted(() => {
  mounted = true; resume()
  document.addEventListener('visibilitychange', resume); motion.addEventListener('change', resume)
})
onBeforeUnmount(() => {
  mounted = false; stop()
  document.removeEventListener('visibilitychange', resume); motion.removeEventListener('change', resume)
})
</script>
<template>
  <svg class="traffic-plot" viewBox="0 0 1000 200" preserveAspectRatio="none" role="img" :aria-label="t('下行和上行速率曲线')">
    <defs>
      <clipPath :id="clip"><rect x="0" y="0" width="1000" height="200" /></clipPath>
      <linearGradient :id="fillDown" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" class="traffic-down-stop" stop-opacity=".12" /><stop offset="100%" class="traffic-down-stop" stop-opacity="0" /></linearGradient>
      <linearGradient :id="fillUp" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" class="traffic-up-stop" stop-opacity=".09" /><stop offset="100%" class="traffic-up-stop" stop-opacity="0" /></linearGradient>
    </defs>
    <g :clip-path="`url(#${clip})`">
      <path ref="upArea" class="traffic-area" :fill="`url(#${fillUp})`" />
      <path ref="downArea" class="traffic-area" :fill="`url(#${fillDown})`" />
      <path ref="upPath" class="traffic-up" vector-effect="non-scaling-stroke" />
      <path ref="downPath" class="traffic-down" vector-effect="non-scaling-stroke" />
    </g>
    <circle ref="upDot" class="traffic-up-dot" cx="996" cy="196" r="2.8" />
    <circle ref="downDot" class="traffic-down-dot" cx="996" cy="196" r="2.8" />
  </svg>
</template>
<style scoped>
.traffic-plot { display: block; width: 100%; height: 100%; overflow: visible; }
.traffic-down,.traffic-up { fill: none; stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
.traffic-down { stroke: var(--accent); }.traffic-up { stroke: var(--upload); }
.traffic-down-stop { stop-color: var(--accent); }.traffic-up-stop { stop-color: var(--upload); }
.traffic-down-dot { fill: var(--accent); }.traffic-up-dot { fill: var(--upload); }
.traffic-area { stroke: none; }
</style>
