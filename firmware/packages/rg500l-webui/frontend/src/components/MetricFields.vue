<script setup lang="ts">
import { t } from '../i18n'
import MetricValue from './MetricValue.vue'
import type { Metric } from '../data/metrics'
defineProps<{ fields: { key: string; label: string; value: Metric }[] }>()
</script>
<template>
  <dl class="engineering-fields"><div v-for="field in fields" :key="field.key" :data-metric-field="field.key"><dt>{{ t(field.label) }}</dt><dd><MetricValue :value="field.value" /></dd></div></dl>
</template>
