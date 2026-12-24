<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'
import { t, locale } from '../i18n'
import { nearestHistoryPoint, type DeviceHistory, type NetworkMode } from '../data/deviceHistory'
const props = defineProps<{ history: DeviceHistory; selected: number }>()
const emit = defineEmits<{ select: [index: number] }>()
const id = useId(), surface = ref<HTMLElement>(), modes: NetworkMode[] = ['NR', 'NSA', 'LTE']
const announcement = ref('')
let drag: { id: number; x: number; y: number; active: boolean } | undefined
const point = computed(() => props.history.points[props.selected])
function position(time: number) { return Math.max(0, Math.min(100, (time - props.history.range.from_ms) / Math.max(1, props.history.range.to_ms - props.history.range.from_ms) * 100)) }
function time(value: number) { return new Intl.DateTimeFormat(locale.value, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(value) }
function axisTime(value: number) { return new Intl.DateTimeFormat(locale.value, props.history.range.to_ms - props.history.range.from_ms > 86400000 ? { month: 'numeric', day: 'numeric' } : { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(value) }
const summary = computed(() => {
  if (!point.value) return t('已清除时间选择')
  if (point.value.network_mode) return point.value.network_mode
  return modes.filter(mode => point.value!.mode_counts[mode] > 0).length ? t('时段内有变化或缺失') : t('暂无已确认的注网类型')
})
const counts = computed(() => point.value && (point.value.expected > 1 || !point.value.network_mode) ? [...modes, 'unknown' as const].filter(mode => point.value!.mode_counts[mode]).map(mode => `${mode === 'unknown' ? t('未确认') : mode}: ${point.value!.mode_counts[mode]}/${point.value!.expected}`).join(' · ') : '')
const description = computed(() => point.value ? `${time(point.value.start_ms)} – ${time(point.value.end_ms)}. ${summary.value}. ${counts.value}` : t('已清除时间选择'))
function keyboardSelect(index: number) {
  emit('select', index)
  void nextTick(() => { announcement.value = props.selected < 0 ? t('已清除时间选择') : description.value })
}
function keys(event: KeyboardEvent) {
  if (!props.history.points.length || !['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown', 'Home', 'End', 'Escape'].includes(event.key)) return
  event.preventDefault()
  if (event.key === 'Escape') { keyboardSelect(-1); return }
  if (props.selected < 0 && ['ArrowLeft', 'ArrowRight', 'PageUp', 'PageDown'].includes(event.key)) { keyboardSelect(event.key === 'ArrowLeft' || event.key === 'PageUp' ? props.history.points.length - 1 : 0); return }
  const valid = props.history.points.map((point, index) => modes.some(mode => point.mode_counts[mode] > 0) ? index : -1).filter(index => index >= 0)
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
  const ratio = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width))
  emit('select', nearestHistoryPoint(props.history.points, props.history.range.from_ms + ratio * (props.history.range.to_ms - props.history.range.from_ms)))
}
function endPointer(event: PointerEvent) { if (surface.value?.hasPointerCapture(event.pointerId)) surface.value.releasePointerCapture(event.pointerId); drag = undefined }
</script>
<template>
  <section class="history-network" :aria-labelledby="id + '-heading'">
    <h3 :id="id + '-heading'">{{ t('蜂窝注网类型') }}</h3>
    <p :id="id + '-instructions'" class="sr-only">{{ t('点击或触摸曲线查看记录；方向键选择时间，PageUp 或 PageDown 移动十条，Home 或 End 跳至首末记录，Escape 清除选择。') }}</p>
    <div class="history-network__layout">
      <div class="history-network__labels" aria-hidden="true"><span v-for="mode in modes" :key="mode">{{ mode }}</span></div>
      <div ref="surface" class="history-network__surface" tabindex="0" role="slider" :aria-label="t('蜂窝注网类型')" :aria-describedby="id + '-instructions'" aria-orientation="horizontal" :aria-valuemin="-1" :aria-valuemax="Math.max(0, history.points.length - 1)" :aria-valuenow="selected" :aria-valuetext="description" @keydown="keys" @pointermove="pointer" @pointerdown="pointer" @pointerup="endPointer" @pointercancel="endPointer">
        <div v-for="mode in modes" :key="mode" class="history-network__row" aria-hidden="true"><span v-for="p in history.points.filter(p => p.network_mode === mode)" :key="p.start_ms" class="history-network__bar" :class="'history-network__bar--' + mode.toLowerCase()" :style="{ left: position(p.start_ms) + '%', width: Math.max(.08, position(p.end_ms) - position(p.start_ms)) + '%' }" /></div>
        <span v-if="point" class="history-network__cursor" :style="{ left: position((point.start_ms + point.end_ms) / 2) + '%' }" aria-hidden="true" />
      </div>
    </div>
    <div class="history-network__ticks" aria-hidden="true"><span>{{ axisTime(history.range.from_ms) }}</span><span>{{ axisTime(history.range.to_ms) }}</span></div>
    <p class="sr-only" aria-live="polite" aria-atomic="true">{{ announcement }}</p>
    <div class="history-network__detail"><time v-if="point" :datetime="new Date(point.start_ms).toISOString()">{{ time(point.start_ms) }} – {{ time(point.end_ms) }}</time><p>{{ summary }}<span v-if="counts">{{ counts }}</span></p></div>
  </section>
</template>
<style scoped>
.history-network{min-width:0}.history-network h3{margin:0 0 1rem;font-size:var(--font-md);font-weight:var(--weight-semibold)}
.history-network__layout{display:grid;grid-template-columns:2.4rem minmax(0,1fr);gap:.75rem;padding-inline-end:.6rem}
.history-network__labels,.history-network__surface{display:grid;grid-template-rows:repeat(3,1.5rem);gap:.4rem;min-width:0}
.history-network__labels{color:var(--text-secondary);font-size:var(--font-sm);align-items:center}
.history-network__surface{position:relative;outline:none;touch-action:pan-y;border-radius:.25rem}.history-network__surface:focus-visible{box-shadow:0 0 0 2px var(--divider)}
.history-network__row{position:relative;background:var(--surface-subtle);border-radius:.25rem;overflow:hidden}.history-network__bar{position:absolute;inset-block:0;background:var(--accent-text);opacity:.6}.history-network__bar--nsa{background:var(--success-text)}.history-network__bar--lte{background:var(--text-secondary)}
.history-network__cursor{position:absolute;inset-block:-.2rem;border-inline-start:1px dashed var(--text);pointer-events:none}
.history-network__ticks{display:flex;justify-content:space-between;gap:.5rem;margin:.4rem .6rem 0 3.15rem;color:var(--text-secondary);font-size:.7rem;font-variant-numeric:tabular-nums}
.history-network__detail{margin-top:1rem;min-width:0;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}.history-network__detail time{display:block;color:var(--text-secondary);font-size:var(--font-xs);line-height:1.6}.history-network__detail p{margin:.5rem 0 0;font-size:var(--font-sm);line-height:1.5}.history-network__detail p>span{display:block;color:var(--text-secondary);font-size:var(--font-xs)}
@media(forced-colors:active){.history-network__bar{background:CanvasText;opacity:1}.history-network__row{border:1px solid GrayText}}
</style>
