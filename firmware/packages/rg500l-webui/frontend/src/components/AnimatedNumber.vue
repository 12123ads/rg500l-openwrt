<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { finite } from '../data/overview'

const props = withDefaults(defineProps<{
  value: unknown; decimals?: number; fixed?: boolean; scale?: number; duration?: number
}>(), { decimals: 0, fixed: false, scale: 1, duration: 240 })
const shown = ref<number | null>(null)
const precision = ref(props.decimals)
const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
let frame = 0, from = 0, target: number | null = null, started = 0
function valuePrecision(value: number | null) {
  if (props.fixed) return props.decimals
  if (value === null) return 0
  const rounded = Number(value.toFixed(props.decimals))
  for (let digits = 0; digits < props.decimals; digits++) {
    if (Number(rounded.toFixed(digits)) === rounded) return digits
  }
  return props.decimals
}
const text = computed(() => {
  if (shown.value === null) return '—'
  const rounded = Number(shown.value.toFixed(precision.value)) || 0
  return props.fixed ? rounded.toFixed(precision.value) : String(rounded)
})
function stop() { cancelAnimationFrame(frame); frame = 0 }
function settle() { stop(); precision.value = valuePrecision(target); shown.value = target }
function animate(now: number) {
  const t = Math.min(1, (now - started) / props.duration)
  shown.value = from + (target! - from) * (1 - (1 - t) ** 3)
  if (t < 1) frame = requestAnimationFrame(animate)
  else settle()
}
watch(() => [props.value, props.scale, props.decimals, props.fixed], () => {
  const value = finite(props.value)
  const next = value === null ? null : value / props.scale
  if (next === target) { precision.value = valuePrecision(target); return }
  // Choose precision from measured endpoints, never the fractional animation
  // accumulator. Integer-to-integer transitions therefore stay integer-only.
  precision.value = Math.max(valuePrecision(target), valuePrecision(next))
  stop(); target = next
  if (next === null || shown.value === null || motion.matches || document.hidden || props.duration <= 0) {
    settle()
    return
  }
  from = shown.value; started = performance.now(); frame = requestAnimationFrame(animate)
}, { immediate: true })
function visibility() { if (document.hidden) settle() }
function preference() { if (motion.matches) settle() }
onMounted(() => {
  document.addEventListener('visibilitychange', visibility)
  motion.addEventListener('change', preference)
})
onBeforeUnmount(() => {
  stop(); document.removeEventListener('visibilitychange', visibility)
  motion.removeEventListener('change', preference)
})
</script>
<template><strong class="animated-number">{{ text }}</strong></template>
<style scoped>
.animated-number { font-variant-numeric: tabular-nums; font-weight: inherit; }
</style>
