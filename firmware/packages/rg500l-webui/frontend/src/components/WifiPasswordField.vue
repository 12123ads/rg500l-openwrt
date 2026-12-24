<script setup lang="ts">
import { t, errorText } from '../i18n'
import { nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
const props = withDefaults(defineProps<{ labelledby: string; describedby?: string; invalid?: boolean; placeholder?: string; disabled?: boolean; autocomplete?: 'new-password' | 'current-password'; savedPassword?: () => Promise<string>; context?: object }>(), { autocomplete: 'new-password' })
const value = defineModel<string>({ default: '' })
const revealed = ref(false), pinned = ref(false)
const saved = ref(''), loading = ref(false), error = ref('')
const errorId = useId()
const field = ref<HTMLInputElement>()
let request = 0
let maskTimer: ReturnType<typeof setTimeout> | undefined
function clearTimer() { clearTimeout(maskTimer); maskTimer = undefined }
function show(next: boolean) {
  if (revealed.value === next) return
  const element = field.value
  const start = element?.selectionStart, end = element?.selectionEnd, direction = element?.selectionDirection
  revealed.value = next
  // Changing input type can move the caret in Safari and Chromium.
  if (element && start != null && end != null) void nextTick(() => {
    if (field.value !== element) return
    // Finish the new text layout before restoring the selection.
    element.getBoundingClientRect()
    element.setSelectionRange(start, end, direction || 'none')
  })
}
function hide() { ++request; clearTimer(); show(false); pinned.value = false; saved.value = ''; loading.value = false; error.value = '' }
function input(event: Event) {
  const next = (event.target as HTMLInputElement).value
  ++request; loading.value = false; saved.value = ''; error.value = ''
  value.value = next
  clearTimer()
  if (!next) { hide(); return }
  show(true)
  if (!pinned.value) maskTimer = setTimeout(() => { show(false); maskTimer = undefined }, 1500)
}
async function toggle() {
  clearTimer()
  if (revealed.value || loading.value) { hide(); return }
  if (!value.value && props.savedPassword) {
    const pending = ++request
    loading.value = true; error.value = ''
    try {
      const password = await props.savedPassword()
      if (pending !== request) return
      saved.value = password
      show(true); pinned.value = true
    } catch (cause) {
      if (pending === request) error.value = cause instanceof Error ? cause.message : '读取失败'
    } finally { if (pending === request) loading.value = false }
    return
  }
  show(!revealed.value)
  pinned.value = revealed.value
}
watch(() => props.disabled, disabled => { if (disabled) hide() })
watch(() => props.context, hide)
watch(value, next => { if (!next) hide() })
function visibility() { if (document.hidden) hide() }
onMounted(() => document.addEventListener('visibilitychange', visibility))
onBeforeUnmount(() => { hide(); document.removeEventListener('visibilitychange', visibility) })
</script>
<template>
  <div class="wifi-password-field">
  <div class="wifi-password">
    <input ref="field" :value="value || saved" class="wifi-input" :aria-labelledby="labelledby" :aria-invalid="invalid || undefined" :aria-describedby="[describedby, error ? errorId : undefined].filter(Boolean).join(' ') || undefined" :type="revealed ? 'text' : 'password'"
      :placeholder="t(placeholder)" :disabled="disabled" :autocomplete="autocomplete" autocapitalize="off" autocorrect="off" spellcheck="false" @input="input" />
    <button type="button" :disabled="disabled" :aria-label="revealed || loading ? t('隐藏密码') : t('显示密码')" :aria-pressed="revealed || loading" :aria-busy="loading" @mousedown.prevent @click="toggle">
      <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
        <path d="M2 12C4.5 7.5 8 5.5 12 5.5S19.5 7.5 22 12c-2.5 4.5-6 6.5-10 6.5S4.5 16.5 2 12Z" />
        <circle cx="12" cy="12" r="3" />
        <path class="wifi-password__slash" :class="{ 'wifi-password__slash--visible': revealed }" d="M4 3 20 21" />
      </svg>
    </button>
  </div>
  <p v-if="error" :id="errorId" class="wifi-password__error" role="alert">{{ errorText(error) }}</p>
  </div>
</template>
<style scoped>
.wifi-password-field { width: 100%; min-width: 0; }
.wifi-password__error { margin: .5rem 0 0; color: var(--danger-text); font-size: var(--font-sm); line-height: var(--leading); overflow-wrap: anywhere; }
.wifi-password button[aria-busy="true"] { opacity: .6; }
</style>
