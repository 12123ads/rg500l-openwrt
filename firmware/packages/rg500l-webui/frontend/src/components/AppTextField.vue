<script setup lang="ts">
import { t } from '../i18n'
import { useId } from 'vue'
withDefaults(defineProps<{ label: string; placeholder?: string; disabled?: boolean; type?: 'text' | 'password' | 'email'; autocomplete?: string; inputmode?: 'numeric' | 'text' }>(), { type: 'text', disabled: false, autocomplete: 'off' })
const value = defineModel<string>({ default: '' })
const id = useId()
</script>
<template>
  <div class="text-field">
    <label :for="id" class="text-field__label">{{ t(label) }}</label>
    <input :id="id" v-model="value" class="text-field__input" :type="type" :placeholder="t(placeholder)" :autocomplete="autocomplete" :inputmode="inputmode"
      :disabled="disabled" />
  </div>
</template>

