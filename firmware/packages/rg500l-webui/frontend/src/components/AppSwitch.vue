<script setup lang="ts">
import { t } from '../i18n'
import { nextTick, ref, watch } from 'vue'
const props = withDefaults(defineProps<{ modelValue: boolean | null; label: string; labelledby?: string; describedby?: string; disabled?: boolean; pending?: boolean }>(), { disabled: false, pending: false })
const displayed = ref<boolean | null>(props.modelValue)
const hasHistory = ref(false)
const button = ref<HTMLButtonElement | null>(null)
let restoreFocus = false
watch(() => props.pending, async pending => {
  if (pending) {
    restoreFocus = document.activeElement === button.value
    return
  }
  const restore = restoreFocus
  restoreFocus = false
  await nextTick()
  // Native disabled controls lose keyboard focus while awaiting readback.
  // Restore it only if the user has not focused another control meanwhile.
  if (restore && button.value && !button.value.disabled && document.activeElement === document.body) {
    button.value.focus({ preventScroll: true })
  }
})
watch(() => props.modelValue, value => {
  if (value === null) return
  hasHistory.value = displayed.value !== null
  displayed.value = value
})
const emit = defineEmits<{ 'update:modelValue': [value: boolean] }>()
</script>
<template>
  <button ref="button" type="button" :role="displayed === null ? undefined : 'switch'" class="app-switch" :class="{ 'is-on': displayed === true, 'is-unknown': displayed === null, 'is-pending': pending, 'has-history': hasHistory }"
    :aria-checked="displayed === null ? undefined : displayed" :aria-busy="pending || undefined" :aria-label="labelledby ? undefined : t(label)"
    :aria-labelledby="labelledby" :aria-describedby="describedby" :disabled="disabled || pending || modelValue === null"
    @click="emit('update:modelValue', !modelValue)">
    <span class="switch-track" aria-hidden="true"><span class="switch-thumb" /></span>
  </button>
</template>

