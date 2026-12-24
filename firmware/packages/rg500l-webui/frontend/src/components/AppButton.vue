<script setup lang="ts">
import AppIcon, { type IconName } from './AppIcon.vue'
withDefaults(defineProps<{ variant?: 'primary' | 'secondary' | 'danger' | 'success'; icon?: IconName; disabled?: boolean }>(), { variant: 'primary', disabled: false })
</script>
<template>
  <button type="button" class="app-button" :class="'app-button--' + variant" :disabled="disabled">
    <AppIcon v-if="icon" :name="icon" :size="16" /><slot />
  </button>
</template>

