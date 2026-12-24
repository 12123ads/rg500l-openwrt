<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import AppIcon from './AppIcon.vue'
defineProps<{ id: string; text: string; label: string; speech?: boolean }>()
const root = ref<HTMLElement>(), open = ref(false), below = ref(false)
let tapped = false
function close() {
  tapped = false
  open.value = false
}
function toggle() {
  if (tapped) { close(); return }
  tapped = true
  show()
}
function show() {
  const box = root.value?.getBoundingClientRect()
  below.value = !!box && box.top < 230 && innerHeight - box.bottom > box.top
  open.value = true
}
function outside(event: PointerEvent) {
  if (!root.value?.contains(event.target as Node)) close()
}
function escape(event: KeyboardEvent) {
  if (event.key === 'Escape') close()
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('keydown', escape)
})
</script>
<template>
  <span ref="root" class="info-hint" :class="{ 'info-hint--speech': speech, 'is-below': below }"
    @pointerenter="$event.pointerType === 'mouse' && show()" @pointerleave="$event.pointerType === 'mouse' && close()"
    @focusout="close">
    <button type="button" class="icon-button" :aria-label="label" :aria-expanded="open" :aria-describedby="open ? id : undefined"
      @focus="($event.target as HTMLElement).matches(':focus-visible') && show()" @click="toggle">
      <AppIcon name="info" :size="20" />
    </button>
    <span v-if="open" :id="id" class="info-hint__bubble" role="tooltip">{{ text }}</span>
  </span>
</template>
<style scoped>
.info-hint { position: relative; flex: 0 0 auto; display: inline-flex; align-items: center; }
.info-hint__bubble {
  position: absolute; inset-inline-end: 0; bottom: calc(100% + .5rem);
  width: min(18rem, calc(100vw - 4rem)); padding: .9rem 1rem;
  border: 1px solid var(--border); border-radius: 1rem; color: var(--text); background: var(--surface);
  font-size: .875rem; line-height: 1.6; box-shadow: var(--shadow-popup); z-index: 10; overflow-wrap: anywhere;
}
.is-below .info-hint__bubble { top: calc(100% + .5rem); bottom: auto; }
.info-hint--speech .icon-button { color: var(--accent-text); }
.info-hint--speech .info-hint__bubble {
  --offset: 3rem;
  inset-inline-end: calc(-1 * var(--offset)); width: min(20rem, calc(100vw - 4.5rem)); max-width: 100cqi;
}
@container settings (max-width: 24rem) {
  .info-hint--speech .info-hint__bubble {
    --offset: 3.25rem;
    width: calc(100cqi + .5rem); max-width: none;
  }
}
.info-hint--speech .info-hint__bubble::after {
  content: ''; position: absolute; width: .8rem; height: .8rem; inset-inline-end: calc(var(--offset) + .9rem);
  top: 100%; background: inherit; border-inline-end: inherit; border-bottom: inherit;
  transform: translateY(-50%) rotate(45deg);
}
.info-hint--speech.is-below .info-hint__bubble::after { top: 0; transform: translateY(-50%) rotate(225deg); }
</style>
