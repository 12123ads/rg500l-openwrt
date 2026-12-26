<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import type { Metric } from '../data/metrics'
const props = defineProps<{ value: Metric; hideUnit?: boolean }>()
const recentTitle = computed(() => {
  const recent = props.value.recent
  if (!recent) return ''
  return t('最近观测，非当前采样：原采样 {stamp} 毫秒，{age} 秒前，剩余 {left} 秒', {
    stamp: String(recent.observedAt),
    age: String(Math.round(recent.age / 1000)),
    left: String(Math.max(0, Math.round((recent.expiresIn - recent.age) / 1000))),
  })
})
</script>
<template>
  <span class="engineering-value" :class="{ 'engineering-value--missing': value.text === '—', 'engineering-value--unit': !value.raw && value.unit && !hideUnit }"><span>{{ t(value.text) }}</span><span v-if="value.raw && value.text !== '—'" class="engineering-raw" :title="t('原始值，单位尚未验证')" :aria-label="t('原始值，单位尚未验证')">{{ t('原始') }}</span><span v-if="value.recent && value.text !== '—'" class="engineering-raw" :title="recentTitle" :aria-label="recentTitle">{{ t('最近') }}</span><span v-if="!value.raw && value.unit && !hideUnit" class="engineering-unit">{{ t(value.unit) }}</span></span>
</template>
