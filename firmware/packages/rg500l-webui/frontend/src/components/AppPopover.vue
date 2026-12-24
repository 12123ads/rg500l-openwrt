<script setup lang="ts">
import { t } from '../i18n'
import { ref, nextTick, onMounted, onUnmounted, useId, watch } from 'vue'
import { useRoute } from 'vue-router'
const props = withDefaults(defineProps<{ label: string; active?: boolean; align?: 'start' | 'end'; iconOnly?: boolean; hover?: boolean }>(), { align: 'start', active: false, iconOnly: false, hover: false })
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
    const frame = root.value?.closest<HTMLElement>('.app-header__inner,.auth-header,.workspace-shell')
    const frameRect = frame?.getBoundingClientRect(), frameStyle = frame && getComputedStyle(frame)
    const left = Math.max(viewportLeft + 16, frameRect ? frameRect.left + parseFloat(frameStyle!.paddingLeft) : viewportLeft + 16)
    const right = Math.min(viewportRight - 16, frameRect ? frameRect.right - parseFloat(frameStyle!.paddingRight) : viewportRight - 16)
    panel.value.style.maxWidth = `${Math.max(0, right - left)}px`
    panel.value.style.minWidth = `${Math.min(208, Math.max(0, right - left))}px`
    const rect = panel.value.getBoundingClientRect()
    panel.value.style.maxHeight = `${Math.max(0, (viewport?.offsetTop ?? 0) + (viewport?.height ?? window.innerHeight) - rect.top - 16)}px`
    panelOffset.value += rect.left < left ? left - rect.left : rect.right > right ? right - rect.right : 0
  })
}
const open = defineModel<boolean>({ default: false })
let hoverTimer: ReturnType<typeof setTimeout> | undefined
let openedByHover = false
function cancelHoverTimer() { clearTimeout(hoverTimer); hoverTimer = undefined }
function hoverEnter(event: PointerEvent) {
  cancelHoverTimer()
  if (!props.hover || event.pointerType === 'touch' || !window.matchMedia('(any-hover: hover)').matches) return
  if (!open.value) { openedByHover = true; open.value = true }
}
function hoverLeave() {
  if (!props.hover || !open.value) return
  cancelHoverTimer()
  hoverTimer = setTimeout(() => {
    if (openedByHover || !root.value?.contains(document.activeElement)) close()
  }, 180)
}
const id = useId()
const route = useRoute()
function close(restore = false) {
  cancelHoverTimer()
  openedByHover = false
  open.value = false
  if (restore) trigger.value?.focus({ preventScroll: true })
}
function entries() { return Array.from(panel.value?.querySelectorAll<HTMLElement>('a,button:not([disabled])') || []) }
async function show(last = false) {
  cancelHoverTimer()
  openedByHover = false
  open.value = true
  await nextTick()
  const items = entries()
  items[last ? items.length - 1 : 0]?.focus({ preventScroll: true })
}
function toggle() { if (open.value && !openedByHover) close(); else void show() }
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
onUnmounted(() => { cancelHoverTimer(); cancelAnimationFrame(fitFrame); geometry?.disconnect(); document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', fitPanel) })
watch(open, value => {
  if (value) fitPanel()
  else { cancelHoverTimer(); cancelAnimationFrame(fitFrame); panelOffset.value = 0; openedByHover = false }
}, { flush: 'post' })
watch(panel, (current, previous) => {
  if (previous) geometry?.unobserve(previous)
  if (current) { geometry?.observe(current); fitPanel() }
}, { flush: 'post' })
watch(() => route.fullPath, () => close())
</script>
<template>
  <div ref="root" class="popover" @keydown="keys" @focusout="focusLeave" @pointerenter="hoverEnter" @pointerleave="hoverLeave">
    <button ref="trigger" type="button" :class="['popover-trigger', { 'is-active': active, 'icon-button': iconOnly }]"
      :aria-label="t(label)" :aria-expanded="open" :aria-controls="id" @pointerenter="hoverEnter" @click="toggle"><slot name="trigger" :open="open" /></button>
    <Transition name="popover">
      <div v-if="open" :id="id" ref="panel" class="popover-panel" :class="'popover-panel--' + align" :style="{ translate: panelOffset ? panelOffset + 'px 0' : undefined }">
        <slot :close="close" />
      </div>
    </Transition>
  </div>
</template>

