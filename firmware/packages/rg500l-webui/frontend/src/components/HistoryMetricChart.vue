<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { t, locale } from '../i18n'
import { chartBounds, chartX, chartY, metricPaths, nearestHistoryPoint, type DeviceHistory, type HistoryMetric } from '../data/deviceHistory'
const props = defineProps<{ title: string; metrics: HistoryMetric[]; history: DeviceHistory; selected: number }>()
const emit = defineEmits<{ select: [index: number] }>()
const id = useId(), surface = ref<HTMLElement>(), hidden = ref(new Set<string>())
const size = ref({ width: 600, height: 208, rem: 16 })
const announcement = ref('')
let observer: ResizeObserver | undefined
let drag: { id: number; x: number; y: number; active: boolean } | undefined
const visible = computed(() => props.metrics.filter(metric => !hidden.value.has(metric.id)))
const box = computed(() => ({ width: size.value.width, height: size.value.height, left: size.value.rem * 3.15, right: size.value.rem * .6, top: size.value.rem * .75, bottom: size.value.rem * 2.1 }))
const bounds = computed(() => chartBounds(props.history.points, visible.value.map(metric => metric.id), props.metrics[0]!.unit))
const lines = computed(() => visible.value.map(metric => ({ metric, paths: metricPaths(props.history.points, metric.id, props.history.range, bounds.value, box.value) })))
const point = computed(() => props.history.points[props.selected])
const cursor = computed(() => point.value ? chartX((point.value.start_ms + point.value.end_ms) / 2, props.history.range, box.value) : undefined)
const hasValues = computed(() => props.history.points.some(point => visible.value.some(metric => point.values[metric.id].count > 0)))
const hasCompleteSegments = computed(() => lines.value.some(line => line.paths.length > 0))
const ticks = computed(() => {
  const { from_ms: from, to_ms: to } = props.history.range, width = box.value.width - box.value.left - box.value.right
  const labelWidth = Math.max(time(from).length, time(to).length) * size.value.rem * .42
  return width < labelWidth * 2 + 12 ? [to] : width < labelWidth * 4 ? [from, to] : [from, (from + to) / 2, to]
})
function number(value: number, digits = 1) { return new Intl.NumberFormat(locale.value, { maximumFractionDigits: digits }).format(value) }
function time(value: number, full = false) { return new Intl.DateTimeFormat(locale.value, full ? { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' } : props.history.range.to_ms - props.history.range.from_ms > 86400000 ? { month: 'numeric', day: 'numeric' } : { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(value) }
const interval = computed(() => point.value ? `${time(point.value.start_ms, true)} – ${time(point.value.end_ms, true)}` : '')
function toggle(key: string) { const next = new Set(hidden.value); if (next.has(key)) next.delete(key); else if (visible.value.length > 1) next.add(key); hidden.value = next }
watch(() => props.metrics, () => { if (!visible.value.length) hidden.value = new Set() })
function valueLabel(metric: HistoryMetric) {
  const value = point.value?.values[metric.id]
  if (!value || value.mean === null) return t('暂无数据')
  const formatted = number(value.mean, metric.unit === 'MHz' ? 0 : 1)
  return value.expected > 1 ? t('平均 {value} {unit}', { value: formatted, unit: metric.unit }) : `${formatted} ${metric.unit}`
}
const selectionText = computed(() => !point.value ? t('已清除时间选择') : `${interval.value}. ${visible.value.map(metric => `${t(metric.label)}: ${valueLabel(metric)}${point.value?.values[metric.id].complete ? '' : ', ' + t('部分数据或不可用')}`).join('; ')}`)
function keyboardSelect(index: number) {
  emit('select', index)
  void nextTick(() => { announcement.value = props.selected < 0 ? t('已清除时间选择') : selectionText.value })
}
function keys(event: KeyboardEvent) {
  if (!props.history.points.length || !['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End', 'Escape'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'Escape') { keyboardSelect(-1); return }
  if (props.selected < 0 && ['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown'].includes(event.key)) { keyboardSelect(event.key === 'ArrowLeft' || event.key === 'PageUp' ? props.history.points.length - 1 : 0); return }
  const valid = props.history.points.map((point, index) => visible.value.some(metric => point.values[metric.id].count > 0) ? index : -1).filter(index => index >= 0)
  keyboardSelect(event.key === 'Home' ? valid[0] ?? 0 : event.key === 'End' ? valid[valid.length - 1] ?? props.history.points.length - 1 : Math.max(0, Math.min(props.history.points.length - 1, props.selected + (event.key === 'PageDown' ? 10 : event.key === 'PageUp' ? -10 : event.key === 'ArrowRight' ? 1 : -1))))
}
function pointer(event: PointerEvent) {
  announcement.value = ''
  if (event.type === 'pointerdown' && event.pointerType !== 'mouse') drag = { id: event.pointerId, x: event.clientX, y: event.clientY, active: false }
  if (event.type === 'pointermove' && event.pointerType !== 'mouse') {
    if (!drag || drag.id !== event.pointerId) return
    const dx = Math.abs(event.clientX - drag.x), dy = Math.abs(event.clientY - drag.y)
    if (!drag.active && dy > dx && dy > 5) { drag = undefined; return }
    if (!drag.active && dx > dy && dx > 5) { drag.active = true; surface.value?.setPointerCapture(event.pointerId) }
    if (!drag.active) return
  }
  const rect = surface.value?.getBoundingClientRect(); if (!rect) return
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left - box.value.left) / (box.value.width - box.value.left - box.value.right)))
  emit('select', nearestHistoryPoint(props.history.points, props.history.range.from_ms + ratio * (props.history.range.to_ms - props.history.range.from_ms)))
}
function endPointer(event: PointerEvent) { if (surface.value?.hasPointerCapture(event.pointerId)) surface.value.releasePointerCapture(event.pointerId); drag = undefined }
onMounted(() => {
  if (!surface.value) return
  const measure = () => { if (surface.value) size.value = { width: Math.max(180, surface.value.clientWidth), height: surface.value.clientHeight, rem: parseFloat(getComputedStyle(document.documentElement).fontSize) || 16 } }
  observer = new ResizeObserver(measure); observer.observe(surface.value); measure()
})
onBeforeUnmount(() => observer?.disconnect())
</script>
<template>
  <section class="history-chart" :aria-labelledby="id + '-heading'">
    <header class="history-chart__heading"><div class="history-chart__heading-content"><h3 :id="id + '-heading'">{{ t(title) }}</h3><span>{{ metrics[0]!.unit }}</span></div><p :id="id + '-instructions'" class="sr-only">{{ t('点击或触摸曲线查看记录；方向键选择时间，PageUp 或 PageDown 移动十条，Home 或 End 跳至首末记录，Escape 清除选择。') }}</p></header>
    <div class="history-chart__legend" :class="{ 'history-chart__legend--empty': metrics.length < 2 }">
      <div v-if="metrics.length > 1" class="history-chart__legend-content" :aria-label="t('显示的数据系列')">
      <button v-for="metric in metrics" :key="metric.id" type="button" :aria-pressed="!hidden.has(metric.id)" :class="{ 'is-muted': hidden.has(metric.id) }" @click="toggle(metric.id)">
        <svg width="24" height="12" aria-hidden="true"><line x1="0" y1="6" x2="24" y2="6" :style="{ stroke: `var(--history-series-${metric.tone})` }" :stroke-dasharray="metric.dash" /></svg><span>{{ t(metric.label) }}</span>
      </button>
      </div>
    </div>
    <div ref="surface" class="history-chart__surface" :class="{ 'has-no-values': !hasValues }" tabindex="0" role="slider" :aria-label="t(title)" :aria-describedby="id + '-instructions'" aria-orientation="horizontal" :aria-valuemin="-1" :aria-valuemax="Math.max(0, history.points.length - 1)" :aria-valuenow="selected" :aria-valuetext="selectionText" @keydown="keys" @pointermove="pointer" @pointerdown="pointer" @pointerup="endPointer" @pointercancel="endPointer">
      <svg :viewBox="`0 0 ${box.width} ${box.height}`" aria-hidden="true">
        <g class="history-chart__grid"><g v-for="tick in bounds.ticks" :key="tick"><line :x1="box.left" :x2="box.width-box.right" :y1="chartY(tick,bounds,box)" :y2="chartY(tick,bounds,box)" /><text :x="box.left-size.rem*.5" :y="chartY(tick,bounds,box)+size.rem*.25" text-anchor="end">{{ number(tick, 1) }}</text></g></g>
        <g v-for="line in lines" :key="line.metric.id" :style="{ color: `var(--history-series-${line.metric.tone})` }">
          <g v-for="(path, index) in line.paths" :key="index"><path v-if="path.envelope" class="history-chart__envelope" :d="path.envelope" /><path class="history-chart__line" :d="path.line" :stroke-dasharray="line.metric.dash" vector-effect="non-scaling-stroke" /><circle v-if="path.single" :cx="path.single.x" :cy="path.single.y" r="2.4" fill="currentColor" /></g>
        </g>
        <line v-if="cursor !== undefined && hasValues" class="history-chart__cursor" :x1="cursor" :x2="cursor" :y1="box.top" :y2="box.height-box.bottom" />
        <g v-if="point && cursor !== undefined"><template v-for="metric in visible" :key="metric.id"><circle v-if="point.values[metric.id].complete && point.values[metric.id].mean !== null" class="history-chart__selected" :cx="cursor" :cy="chartY(point.values[metric.id].mean!,bounds,box)" r="3" :style="{ fill: `var(--history-series-${metric.tone})` }" /></template></g>
        <g class="history-chart__ticks"><text v-for="(tick, index) in ticks" :key="index" :x="chartX(tick, history.range, box)" :y="box.height-size.rem*.35" :text-anchor="index===ticks.length-1?'end':index===0?'start':'middle'">{{ time(tick) }}</text></g>
      </svg>
      <div v-if="!hasValues" class="history-chart__empty">{{ t(visible.length ? '所选时段暂无可用数据' : '请选择至少一个数据系列') }}</div>
      <div v-else-if="!hasCompleteSegments" class="history-chart__empty">{{ t('仅有不连续的记录，选择时间查看详情') }}</div>
    </div>
    <div class="history-chart__detail">
      <p class="sr-only" aria-live="polite" aria-atomic="true">{{ announcement }}</p>
      <time v-if="point" :datetime="new Date(point.start_ms).toISOString()">{{ interval }}</time>
      <p v-else class="history-chart__cleared">{{ t('已清除时间选择') }}</p>
      <dl v-if="point" :class="{ 'is-single': visible.length === 1 }"><div v-for="metric in visible" :key="metric.id"><dt><span class="history-chart__dot" :style="{ background: `var(--history-series-${metric.tone})` }" />{{ t(metric.label) }}</dt><dd><strong>{{ valueLabel(metric) }}</strong><span v-if="point.values[metric.id].count && point.values[metric.id].expected > 1">{{ t('范围 {min}–{max} {unit}', { min: number(point.values[metric.id].min!), max: number(point.values[metric.id].max!), unit: metric.unit }) }}</span><span v-if="!point.values[metric.id].complete && point.values[metric.id].count">{{ point.values[metric.id].count === point.values[metric.id].expected ? t('记录不连续') : t('部分记录 {count}/{expected}', { count: point.values[metric.id].count, expected: point.values[metric.id].expected }) }}</span></dd></div></dl>
    </div>
  </section>
</template>
<style scoped>
.history-chart{min-width:0}
.history-chart__heading{min-height:var(--history-heading-size,0px);margin-bottom:.75rem}
.history-chart__heading-content{display:flex;align-items:baseline;justify-content:space-between;gap:.75rem}
.history-chart__heading h3{margin:0;font-size:var(--font-md);font-weight:var(--weight-semibold);overflow-wrap:anywhere}
.history-chart__heading-content>span{color:var(--text-secondary);font-size:var(--font-sm)}
.history-chart__legend{min-height:var(--history-legend-size,0px);margin-bottom:.5rem}
.history-chart__legend-content{display:flex;flex-wrap:wrap;gap:.25rem .75rem}
.history-chart__legend--empty{margin-bottom:var(--history-legend-margin,0px)}
.history-chart__legend button{display:flex;align-items:center;gap:.4rem;min-width:0;min-height:2.25rem;padding:.25rem 0;background:none;border:0;color:var(--text-secondary);font-size:var(--font-sm);text-align:start;line-height:1.4;overflow-wrap:anywhere;cursor:pointer}
.history-chart__legend svg{flex-shrink:0}.history-chart__legend line{stroke-width:2}.history-chart__legend .is-muted{color:var(--text-tertiary);text-decoration:line-through}.history-chart__legend .is-muted svg{opacity:.35}
.history-chart__surface{position:relative;height:13rem;min-width:0;outline:none;border-radius:.5rem;touch-action:pan-y}
.history-chart__surface:focus-visible{box-shadow:0 0 0 2px var(--divider)}
.history-chart__surface>svg{display:block;width:100%;height:100%;overflow:visible}
.history-chart__grid line{stroke:var(--divider);stroke-width:1}.history-chart__grid text,.history-chart__ticks text{fill:var(--text-secondary);font-size:.7rem;font-variant-numeric:tabular-nums}
.history-chart__line{fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.history-chart__envelope{fill:currentColor;opacity:.1}
.history-chart__cursor{stroke:var(--text-tertiary);stroke-width:1;stroke-dasharray:3 4}
.history-chart__selected{stroke:var(--surface);stroke-width:1}
.history-chart__empty{position:absolute;inset:1rem 1rem 2.5rem 3rem;display:flex;align-items:center;justify-content:center;color:var(--text-secondary);font-size:var(--font-sm);text-align:center;line-height:1.5;pointer-events:none}
.history-chart__detail{min-width:0;padding-top:.5rem;font-variant-numeric:tabular-nums;container-type:inline-size}
.history-chart__detail>time{display:block;color:var(--text-secondary);font-size:var(--font-xs);line-height:1.6;overflow-wrap:anywhere}
.history-chart__cleared{margin:0;color:var(--text-secondary);font-size:var(--font-sm);line-height:1.6}
.history-chart__detail dl{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.5rem 1.5rem;margin:.75rem 0 0}
.history-chart__detail dl.is-single{grid-template-columns:minmax(0,1fr)}
.history-chart__detail dl>div{display:flex;justify-content:space-between;gap:.5rem;min-width:0;font-size:var(--font-sm);line-height:1.5}
.history-chart__detail dt{display:flex;gap:.4rem;align-items:baseline;color:var(--text-secondary);min-width:0;overflow-wrap:anywhere}
.history-chart__dot{display:inline-block;flex-shrink:0;width:.45rem;height:.45rem;border-radius:50%;position:relative;top:-.05rem}
.history-chart__detail dd{margin:0;text-align:end;min-width:0;overflow-wrap:anywhere}.history-chart__detail strong{font-weight:var(--weight-medium)}.history-chart__detail dd>span{display:block;color:var(--text-secondary);font-size:var(--font-xs)}
@media(max-width:36rem){.history-chart__detail dl{grid-template-columns:minmax(0,1fr)}.history-chart__surface{height:12rem}}
@media(max-width:48rem){.history-chart__heading,.history-chart__legend{min-height:0}.history-chart__legend--empty{display:none}}
@container(max-width:32rem){.history-chart__detail dl{grid-template-columns:minmax(0,1fr)}}
@media(forced-colors:active){.history-chart__line,.history-chart__legend line{stroke:CanvasText}.history-chart__envelope{display:none}.history-chart__cursor{stroke:Highlight}.history-chart__grid line{stroke:GrayText}.history-chart__grid text,.history-chart__ticks text{fill:CanvasText}}
</style>
