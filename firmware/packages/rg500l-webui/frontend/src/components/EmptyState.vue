<script setup lang="ts">
import { t } from '../i18n'
import AppIcon, { type IconName } from './AppIcon.vue'
defineProps<{ icon: IconName; title: string; compact?: boolean }>()
</script>
<template>
  <div class="empty-state" :class="{ 'empty-state--compact': compact }">
    <span class="empty-state__icon"><AppIcon :name="icon" :size="28" /></span>
    <h3>{{ t(title) }}</h3><slot />
  </div>
</template>

