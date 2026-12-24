<script setup lang="ts">
import { t } from '../i18n'
import { useId } from 'vue'
defineProps<{ label: string }>()
const id = useId()
</script>
<template>
  <div class="settings-row">
    <span :id="id" class="settings-row__label">{{ t(label) }}</span>
    <div class="settings-row__control"><slot :label-id="id" /></div>
  </div>
</template>

