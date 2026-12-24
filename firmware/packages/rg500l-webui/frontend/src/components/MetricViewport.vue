<script setup lang="ts">
import { onBeforeUnmount, onMounted, onUpdated, ref, watch } from 'vue'

const props = withDefaults(defineProps<{ label: string; open?: boolean; revision?: number; ready?: boolean }>(), { open: true, revision: 0, ready: true })
const viewport = ref<HTMLElement | null>(null), content = ref<HTMLElement | null>(null)
const budget = ref<number>()
let resize: ResizeObserver | undefined, width = 0, needsFit = true

// Size a reading window on opening or an intentional layout change. Telemetry
// can replace every record without changing the surrounding page geometry.
// Only the height is retained; the slot always renders the current snapshot.
function fit() {
  if (!props.ready || !props.open || !viewport.value?.clientWidth || !content.value) return
  width = viewport.value.clientWidth
  budget.value = Math.ceil(content.value.getBoundingClientRect().height)
  needsFit = false
}
watch(() => [props.open, props.revision, props.ready], () => { needsFit = true })
onMounted(() => {
  fit()
  resize = new ResizeObserver(() => {
    if (viewport.value?.clientWidth && viewport.value.clientWidth !== width) fit()
  })
  if (viewport.value) resize.observe(viewport.value)
})
onUpdated(() => { if (needsFit) fit() })
onBeforeUnmount(() => resize?.disconnect())
</script>
<template>
  <div ref="viewport" class="metrics-viewport" data-metrics-window :style="budget === undefined ? undefined : { '--metrics-window-height': budget + 'px' }" role="region" :aria-label="label" tabindex="0">
    <div ref="content" class="metrics-viewport-content"><slot /></div>
  </div>
</template>
