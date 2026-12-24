<script setup lang="ts">
import { t } from '../i18n'
import type { Metric } from '../data/metrics'
defineProps<{ value: Metric; hideUnit?: boolean }>()
</script>
<template>
  <span class="engineering-value" :class="{ 'engineering-value--missing': value.text === '—', 'engineering-value--unit': !value.raw && value.unit && !hideUnit }"><span>{{ t(value.text) }}</span><span v-if="!value.raw && value.unit && !hideUnit" class="engineering-unit">{{ t(value.unit) }}</span></span>
</template>
