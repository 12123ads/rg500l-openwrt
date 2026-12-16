<script lang="ts">
const paths = {
  home: 'M3 11 12 3l9 8M5 10v11h5v-7h4v7h5V10',
  network: 'M4 20v-3m5 3v-7m5 7V9m5 11V4',
  settings: 'M3 6h6m4 0h8M3 18h11m4 0h3M9 4h4v4H9zM14 16h4v4h-4z',
  upgrade: 'M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5',
  logout: 'M10 4H4v16h6M9 12h12m-5-5 5 5-5 5',
  menu: 'M3 6h18M3 12h18M3 18h18', close: 'M5 5l14 14M19 5 5 19',
  language: 'M3 5h12M9 2v3m3 0Q10 13 3 16M6 8q2 5 6 6m0 7 5-12 5 12m-8-4h6',
  sun: 'M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1',
  moon: 'M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12Z',
  appearance: 'M3 4h18v13H3zM8 21h8m-4-4v4', check: 'M4 12l5 5L20 6',
  cpu: 'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3m-6 14v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3',
  memory: 'M2 6h20v11H2zM6 10v3m4-3v3m4-3v3m4-3v3M5 17v2m14-2v2',
  kernel: 'M2 8l10-5 10 5-10 5zM2 12l10 5 10-5M2 16l10 5 10-5',
  clock: 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 6v6l4 2',
  down: 'M12 3v18m-7-7 7 7 7-7', up: 'M12 21V3M5 10l7-7 7 7'
}
export type IconName = keyof typeof paths
</script>
<script setup lang="ts">
withDefaults(defineProps<{ name: IconName; size?: number }>(), { size: 20 })
</script>
<template>
  <svg class="app-icon" aria-hidden="true" :width="size" :height="size" viewBox="0 0 24 24"
    fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round">
    <path :d="paths[name]" />
  </svg>
</template>
