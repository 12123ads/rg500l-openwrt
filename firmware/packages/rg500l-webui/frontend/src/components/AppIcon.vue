<script setup lang="ts">
import symbols from '../assets/symbols.json'
export type IconName = keyof typeof symbols
withDefaults(defineProps<{ name: IconName; size?: number }>(), { size: 20 })
</script>

<template>
  <span class="app-icon" :class="{ 'app-icon--round': ['globe', 'network', 'clock', 'sun', 'info'].includes(name) }" :style="{ width: size / 16 + 'rem', height: size / 16 + 'rem' }" aria-hidden="true">
    <svg :viewBox="symbols[name].viewBox" focusable="false" v-html="symbols[name].body" />
  </span>
</template>

