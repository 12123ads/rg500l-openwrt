<script setup lang="ts">
import { t } from '../i18n'
defineProps<{ labels: string[]; columns?: number }>()
</script>
<template>
  <dl class="metric-grid" :style="{ '--metric-columns': columns || labels.length }">
    <div v-for="label in labels" :key="label" class="metric-item">
      <dt>{{ t(label) }}</dt><dd :aria-label="t('暂无数据')">—</dd>
    </div>
  </dl>
</template>

