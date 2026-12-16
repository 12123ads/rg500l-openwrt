<script setup lang="ts">
import AuthenticatedShell from './components/AuthenticatedShell.vue'
import { installAppearance } from './composables/useAppearance'
defineProps<{ link: Link; rpc: Rpc; poll: Poll }>()
installAppearance()
</script>

<template>
  <div class="panel-frame"><AuthenticatedShell :link="link" :rpc="rpc" :poll="poll" /></div>
</template>
