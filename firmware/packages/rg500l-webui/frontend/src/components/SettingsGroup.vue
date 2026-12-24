<script setup lang="ts">
import { t } from '../i18n'
import { useId } from 'vue'
defineProps<{ title?: string }>()
const id = useId()
</script>
<template>
  <section class="settings-group" :aria-labelledby="title ? id : undefined">
    <h2 v-if="title" :id="id" class="section-label">{{ t(title) }}</h2>
    <div class="settings-list"><slot /></div>
  </section>
</template>

