<script setup lang="ts">
import { onMounted, onBeforeUnmount, ref, useId } from 'vue'
import { t } from '../i18n'
import AppIcon from './AppIcon.vue'
import { lockPageScroll } from '../composables/lockPageScroll'
const props = defineProps<{ title: string; busy?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const panel = ref<HTMLElement>(), id = useId()
let release: (() => void) | undefined, previous: HTMLElement | null = null, app: HTMLElement | null = null, inert = false
function close() { if (!props.busy) emit('close') }
function keys(e: KeyboardEvent) {
  if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close() }
  if (e.key !== 'Tab') return
  const items = [...(panel.value?.querySelectorAll<HTMLElement>('a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex="0"]') ?? [])].filter(el => el.getClientRects().length)
  const first = items[0] ?? panel.value, last = items.at(-1) ?? panel.value
  if (e.shiftKey && (document.activeElement === first || !panel.value?.contains(document.activeElement))) { e.preventDefault(); last?.focus() }
  else if (!e.shiftKey && (document.activeElement === last || !panel.value?.contains(document.activeElement))) { e.preventDefault(); first?.focus() }
}
onMounted(() => {
  previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
  app = document.getElementById('app'); if (app) { inert = app.inert; app.inert = true }
  if (panel.value) { release = lockPageScroll(panel.value); (panel.value.querySelector<HTMLElement>('input,button') ?? panel.value).focus() }
})
onBeforeUnmount(() => { release?.(); if (app) app.inert = inert; if (previous?.isConnected) previous.focus({ preventScroll: true }) })
</script>
<template>
  <Teleport to="body"><div class="app-modal-backdrop" @click.self="close">
    <section ref="panel" class="app-modal" role="dialog" aria-modal="true" :aria-labelledby="id" tabindex="-1" @keydown="keys">
      <header class="app-modal__header"><h2 :id="id">{{ t(title) }}</h2><button class="icon-button" type="button" :aria-label="t('关闭窗口')" :disabled="busy" @click="close"><AppIcon name="close" :size="16" /></button></header>
      <div class="app-modal__content"><slot /></div>
      <footer class="app-modal__footer"><slot name="footer" /></footer>
    </section>
  </div></Teleport>
</template>
<style scoped>
.app-modal-backdrop { --dialog-top:max(1rem,env(safe-area-inset-top)); --dialog-bottom:max(1rem,env(safe-area-inset-bottom)); position:fixed; inset:0; z-index:1100; display:grid; place-items:center; padding:var(--dialog-top) max(1rem,env(safe-area-inset-right)) var(--dialog-bottom) max(1rem,env(safe-area-inset-left)); background:var(--overlay-backdrop); }
.app-modal { width:min(100%,28rem); max-height:calc(100vh - var(--dialog-top) - var(--dialog-bottom)); max-height:calc(100dvh - var(--dialog-top) - var(--dialog-bottom)); display:flex; flex-direction:column; color:var(--text); background:var(--surface); border:1px solid var(--border); border-radius:var(--card-radius); box-shadow:var(--shadow-popup); overflow:hidden; }
.app-modal__header { display:flex; align-items:center; justify-content:space-between; gap:1rem; padding:1rem var(--card-inset); border-bottom:1px solid var(--divider); }
.app-modal__header h2 { font-size:1.125rem; line-height:1.4; overflow-wrap:anywhere; }
.app-modal__content { padding:var(--card-inset); overflow:auto; overscroll-behavior:contain; min-height:0; }
.app-modal__footer { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:.75rem; padding:1rem var(--card-inset); border-top:1px solid var(--divider); }
.app-modal :deep(.settings-row) { grid-template-columns:minmax(6rem,1fr) minmax(0,1.5fr); column-gap:1rem; min-height:2.875rem; padding-block:0; }
.app-modal :deep(.settings-row + .settings-row) { border-top:0; }
.app-modal :deep(.settings-row:has(.app-switch)) { grid-template-columns:minmax(0,1fr) auto; }
.app-modal :deep(.settings-row__control) { min-width:0; }
.app-modal :deep(.control-error) { position:static; width:auto; max-width:100%; margin:0; padding:0; border:0; box-shadow:none; color:var(--danger-text); }
@media (max-width:36rem) {
  .app-modal :deep(.settings-row:not(:has(.app-switch))) { grid-template-columns:minmax(0,1fr); row-gap:.5rem; }
  .app-modal :deep(.settings-row:not(:has(.app-switch)) .settings-row__control) { grid-column:1; grid-row:2; width:100%; }
}
</style>
