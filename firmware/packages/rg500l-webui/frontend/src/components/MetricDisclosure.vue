<script setup lang="ts">
import { useId } from 'vue'
import MetricViewport from './MetricViewport.vue'
import { t } from '../i18n'
import AppIcon, { type IconName } from './AppIcon.vue'
withDefaults(defineProps<{ title: string; open?: boolean; ready?: boolean; icon?: IconName; count?: number | string }>(), { open: false, ready: true })
defineEmits<{ 'update:open': [value: boolean] }>()
const id = useId()
</script>
<template>
  <section class="metric-disclosure" :data-open="open">
    <h3 class="metric-disclosure-heading">
      <button type="button" class="metric-disclosure-trigger" :id="id + '-button'" :aria-expanded="open" :aria-controls="id + '-body'" @click="$emit('update:open', !open)">
        <AppIcon v-if="icon" :name="icon" :size="18" />
        <span class="metric-disclosure-title">{{ t(title) }}</span>
        <span v-if="count !== undefined" class="neutral-badge"><span class="sr-only"> · </span>{{ count }}</span>
        <AppIcon class="metric-disclosure-chevron" name="chevronDown" :size="14" />
      </button>
    </h3>
    <div v-show="open" :id="id + '-body'" class="metric-disclosure-body" :aria-labelledby="id + '-button'"><MetricViewport :label="t(title)" :open="open" :ready="ready"><slot /></MetricViewport></div>
  </section>
</template>
