<script setup lang="ts">
import { t } from '../i18n'
import { ref, nextTick, onMounted, onUnmounted, useId, watch } from 'vue'
withDefaults(defineProps<{ label: string; align?: 'start' | 'end'; iconOnly?: boolean }>(), { align: 'start', iconOnly: false })
const root = ref<HTMLElement>()
const trigger = ref<HTMLButtonElement>()
const panel = ref<HTMLElement>()
const panelOffset = ref(0)
let fitFrame = 0
let geometry: ResizeObserver | undefined
function fitPanel() {
  cancelAnimationFrame(fitFrame)
  fitFrame = requestAnimationFrame(() => {
    if (!open.value || !panel.value) return
    const viewport = window.visualViewport
    const viewportLeft = viewport?.offsetLeft ?? 0
    const viewportRight = viewportLeft + (viewport?.width ?? window.innerWidth)
    const frame = root.value?.closest<HTMLElement>('.app-header__inner')
    const frameRect = frame?.getBoundingClientRect(), frameStyle = frame && getComputedStyle(frame)
    const left = Math.max(viewportLeft + 16, frameRect ? frameRect.left + parseFloat(frameStyle!.paddingLeft) : viewportLeft + 16)
    const right = Math.min(viewportRight - 16, frameRect ? frameRect.right - parseFloat(frameStyle!.paddingRight) : viewportRight - 16)
    panel.value.style.maxWidth = `${Math.max(0, right - left)}px`
    panel.value.style.minWidth = `${Math.min(208, Math.max(0, right - left))}px`
    const rect = panel.value.getBoundingClientRect()
    const top = viewport?.offsetTop ?? 0
    const anchor = trigger.value!.getBoundingClientRect()
    const room = rect.top < anchor.top ? anchor.top - top - 8 : top + (viewport?.height ?? window.innerHeight) - rect.top
    panel.value.style.maxHeight = `${Math.max(0, room - 16)}px`
    panelOffset.value += rect.left < left ? left - rect.left : rect.right > right ? right - rect.right : 0
  })
}
const open = defineModel<boolean>({ default: false })
const id = useId()
function close(restore = false) {
  open.value = false
  if (restore) trigger.value?.focus({ preventScroll: true })
}
function entries() { return Array.from(panel.value?.querySelectorAll<HTMLElement>('a,button:not([disabled])') || []) }
async function show(last = false) {
  open.value = true
  await nextTick()
  const items = entries()
  items[last ? items.length - 1 : 0]?.focus({ preventScroll: true })
}
function toggle() { if (open.value) close(); else void show() }
function keys(event: KeyboardEvent) {
  if (event.key === 'Escape' && open.value) { event.preventDefault(); event.stopPropagation(); close(true); return }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  if (!open.value) { void show(event.key === 'ArrowUp'); return }
  const items = entries()
  const current = items.indexOf(document.activeElement as HTMLElement)
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 : (current + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length
  items[next]?.focus({ preventScroll: true })
}
function outside(event: PointerEvent) { if (open.value && !root.value?.contains(event.target as Node)) close() }
function focusLeave(event: FocusEvent) { if (open.value && event.relatedTarget && !root.value?.contains(event.relatedTarget as Node)) close() }
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  window.addEventListener('resize', fitPanel)
  geometry = new ResizeObserver(fitPanel)
  if (root.value) geometry.observe(root.value.closest('header') || root.value)
})
onUnmounted(() => { cancelAnimationFrame(fitFrame); geometry?.disconnect(); document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', fitPanel) })
watch(open, value => {
  if (value) fitPanel()
  else { cancelAnimationFrame(fitFrame); panelOffset.value = 0 }
}, { flush: 'post' })
watch(panel, (current, previous) => {
  if (previous) geometry?.unobserve(previous)
  if (current) { geometry?.observe(current); fitPanel() }
}, { flush: 'post' })
</script>
<template>
  <div ref="root" class="popover" @keydown="keys" @focusout="focusLeave">
    <button ref="trigger" type="button" :class="['popover-trigger', { 'icon-button': iconOnly }]"
      :aria-label="t(label)" :aria-expanded="open" :aria-controls="id" @click="toggle"><slot name="trigger" :open="open" /></button>
    <Transition name="popover">
      <div v-if="open" :id="id" ref="panel" class="popover-panel" :class="'popover-panel--' + align" :style="{ translate: panelOffset ? panelOffset + 'px 0' : undefined }">
        <slot :close="close" />
      </div>
    </Transition>
  </div>
</template>

