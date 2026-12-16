<script setup lang="ts">
import { ref } from 'vue'
import { t } from '../i18n'
import { navigation } from '../navigation'
import AppIcon from './AppIcon.vue'

const nav = ref<HTMLElement>()
function navigate(event: KeyboardEvent) {
  const root = nav.value
  if (!root || event.altKey || event.ctrlKey || event.metaKey) return
  const current = event.target as HTMLElement
  if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
  const items = Array.from(root.querySelectorAll<HTMLElement>('button, a')).filter(node => node.getClientRects().length)
  const index = items.indexOf(current)
  if (index < 0) return
  event.preventDefault()
  const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1 :
    (index + (event.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length
  items[next].focus()
}
</script>

<template>
  <nav ref="nav" class="primary-nav" :aria-label="t('主导航')" @keydown="navigate">
    <a v-for="item in navigation" :key="item.id" :href="item.href" class="nav-link"
      :aria-current="item.id === 'home' ? 'page' : undefined">
      <AppIcon :name="item.icon" :size="19" /><span>{{ t(item.title) }}</span>
    </a>
  </nav>
</template>
