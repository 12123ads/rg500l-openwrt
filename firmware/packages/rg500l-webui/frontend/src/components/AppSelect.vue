<script setup lang="ts">
import { t } from '../i18n'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch, type CSSProperties } from 'vue'
import AppIcon from './AppIcon.vue'
const props = defineProps<{ options: { id: string; label: string; disabled?: boolean }[]; labelledby: string; disabled?: boolean; pending?: boolean }>()
const model = defineModel<string>({ required: true })
const id = useId(), root = ref<HTMLElement>(), trigger = ref<HTMLButtonElement>()
const open = ref(false), highlighted = ref(0), above = ref(false)
const list = ref<HTMLElement>(), portal = shallowRef<HTMLElement>()
const position = ref<CSSProperties>({})
const selected = computed(() => props.options.find(option => option.id === model.value)?.label ?? '—')
function close() { open.value = false }
function toggle() {
  if (props.disabled || props.pending) return
  // WebKit does not focus buttons on pointer clicks. Keep keyboard navigation
  // anchored to the combobox while its options are open.
  trigger.value?.focus({ preventScroll: true })
  if (open.value) close()
  else show()
}
function reveal() {
  void nextTick(() => {
    const menu = list.value, option = document.getElementById(`${id}-${highlighted.value}`)
    if (!menu || !option) return
    // Only the option list may scroll. scrollIntoView also scrolls hidden
    // ancestors, which used to move the entire card and clip its heading.
    const frame = menu.getBoundingClientRect(), item = option.getBoundingClientRect()
    const style = getComputedStyle(menu)
    const topInset = (parseFloat(style.paddingTop) || 0) + menu.clientTop
    const bottomInset = (parseFloat(style.paddingBottom) || 0) + (menu.offsetHeight - menu.clientHeight - menu.clientTop)
    if (item.top < frame.top + topInset) menu.scrollTop -= frame.top + topInset - item.top
    else if (item.bottom > frame.bottom - bottomInset) menu.scrollTop += item.bottom - frame.bottom + bottomInset
  })
}
function show() {
  if (props.disabled || props.pending) return
  const rect = trigger.value?.getBoundingClientRect()
  if (rect) {
    const viewport = window.visualViewport
    const top = viewport?.offsetTop ?? 0, bottom = top + (viewport?.height ?? window.innerHeight)
    const left = viewport?.offsetLeft ?? 0, right = left + (viewport?.width ?? window.innerWidth)
    const gap = parseFloat(getComputedStyle(document.documentElement).fontSize) * .375
    const below = bottom - rect.bottom - gap - 16, before = rect.top - top - gap - 16
    above.value = below < 280 && before > below
    const width = Math.min(rect.width, right - left - 32)
    position.value = {
      left: Math.max(left + 16, Math.min(rect.left, right - width - 16)) + 'px', width: width + 'px',
      maxHeight: Math.max(0, Math.min(320, above.value ? before : below)) + 'px',
      ...(above.value ? { bottom: window.innerHeight - rect.top + gap + 'px' } : { top: rect.bottom + gap + 'px' }),
    }
  }
  // Keep modal menus inside its focus/scroll boundary and outside app.inert.
  // Fixed positioning escapes the card's overflow without removing its mask.
  portal.value = trigger.value?.closest<HTMLElement>('[role="dialog"]') ?? document.body
  highlighted.value = Math.max(0, props.options.findIndex(option => option.id === model.value))
  open.value = true; reveal()
}
function choose(index: number) {
  if (props.disabled || props.pending) return
  const option = props.options[index]
  if (!option || option.disabled) return
  model.value = option.id
  close(); trigger.value?.focus({ preventScroll: true })
}
function keys(event: KeyboardEvent) {
  if (props.disabled || props.pending) return
  if (event.key === 'Tab') { close(); return }
  if (event.key === 'Escape' && open.value) { event.preventDefault(); event.stopPropagation(); close(); return }
  if (['Enter', ' '].includes(event.key)) {
    event.preventDefault()
    if (open.value) choose(highlighted.value)
    else show()
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
  event.preventDefault()
  if (!open.value) { show(); return }
  highlighted.value = event.key === 'Home' ? 0 : event.key === 'End' ? props.options.length - 1 :
    Math.max(0, Math.min(props.options.length - 1, highlighted.value + (event.key === 'ArrowDown' ? 1 : -1)))
  reveal()
}
function contains(target: EventTarget | null) { return target instanceof Node && (root.value?.contains(target) || list.value?.contains(target)) }
function outside(event: PointerEvent) { if (!contains(event.target)) close() }
function focusLeave(event: FocusEvent) { if (!contains(event.relatedTarget)) close() }
function scroll(event: Event) { if (open.value && !list.value?.contains(event.target as Node)) close() }
watch(() => props.disabled || props.pending, blocked => { if (blocked) close() })
onMounted(() => {
  document.addEventListener('pointerdown', outside); window.addEventListener('resize', close)
  document.addEventListener('scroll', scroll, true)
  window.visualViewport?.addEventListener('resize', close)
  window.visualViewport?.addEventListener('scroll', close)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside); window.removeEventListener('resize', close)
  document.removeEventListener('scroll', scroll, true)
  window.visualViewport?.removeEventListener('resize', close)
  window.visualViewport?.removeEventListener('scroll', close)
})
</script>
<template>
  <div ref="root" class="app-select" :class="{ 'is-open': open }" @focusout="focusLeave">
    <button ref="trigger" class="app-select__trigger" type="button" role="combobox"
      :disabled="disabled || pending" :aria-busy="pending || undefined"
      :aria-labelledby="labelledby + ' ' + id + '-value'" aria-haspopup="listbox" :aria-expanded="open" :aria-controls="id"
      :aria-activedescendant="open ? `${id}-${highlighted}` : undefined" @keydown="keys" @click="toggle">
      <span :id="id + '-value'">{{ t(selected) }}</span><AppIcon name="chevronDown" :size="11" :class="{ 'turn-chevron': open }" />
    </button>
    <Teleport v-if="portal" :to="portal"><Transition name="popover">
      <div v-if="open" :id="id" ref="list" class="app-select__list" :class="{ 'app-select__list--above': above }" role="listbox"
        :aria-labelledby="labelledby" :style="position">
        <div v-for="(option, index) in options" :id="`${id}-${index}`" :key="option.id" role="option"
          :aria-selected="option.id === model" :aria-disabled="option.disabled || undefined" class="app-select__option" :class="{ 'is-highlighted': highlighted === index }"
          @pointermove="!option.disabled && (highlighted = index)" @mousedown.prevent @click="choose(index)">{{ t(option.label) }}</div>
      </div>
    </Transition></Teleport>
  </div>
</template>
