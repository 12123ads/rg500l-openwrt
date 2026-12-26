<script setup lang="ts">
import { defineAsyncComponent } from 'vue'
import { useWifi } from '../composables/useWifi'
import ApStatusPage from './ApStatusPage.vue'

const { index } = useWifi()
const localWifi = import.meta.env.MODE !== 'wired' && defineAsyncComponent(() => import('./WifiPage.vue'))
</script>

<template>
  <component :is="localWifi" v-if="localWifi && index?.available" />
  <ApStatusPage v-else />
</template>
