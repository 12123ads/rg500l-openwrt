<script setup lang="ts">
import { t } from '../i18n'
import { useId } from 'vue'
import AppIcon, { type IconName } from './AppIcon.vue'
defineProps<{ title: string; icon?: IconName; to?: string }>()
const id = useId()
</script>
<template>
  <section class="status-card" :aria-labelledby="id">
    <header class="card-header">
      <h2 :id="id" class="card-heading"><span v-if="icon" class="icon-tile"><AppIcon :name="icon" :size="18" /></span>{{ t(title) }}</h2>
      <RouterLink v-if="to" class="card-link" :to="to" :aria-label="t('查看 {title}', { title: t(title) })"><AppIcon name="chevronRight" :size="14" /></RouterLink>
      <slot name="action" />
    </header>
    <div class="card-body"><slot /></div>
  </section>
</template>

