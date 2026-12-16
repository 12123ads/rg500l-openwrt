<script setup lang="ts">
import { t } from '../i18n'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import PrimaryNavigation from './PrimaryNavigation.vue'
import MobileNavigation from './MobileNavigation.vue'
import AppearancePicker from './AppearancePicker.vue'
import LanguagePicker from './LanguagePicker.vue'
import AppIcon from './AppIcon.vue'
import LogoutButton from './LogoutButton.vue'
import { navigation } from '../navigation'
defineProps<{ name: string }>()
const menuOpen = ref(false)
const header = ref<HTMLElement>()
let headerGeometry: ResizeObserver | undefined
onMounted(() => {
  headerGeometry = new ResizeObserver(() => {
    if (!header.value) return
    const height = getComputedStyle(header.value).position === 'fixed' ? 0 : header.value.getBoundingClientRect().height
    document.documentElement.style.setProperty('--header-occupied-height', `${height}px`)
  })
  if (header.value) headerGeometry.observe(header.value)
})
onBeforeUnmount(() => {
  headerGeometry?.disconnect()
  document.documentElement.style.removeProperty('--header-occupied-height')
})
</script>
<template>
  <header ref="header" class="app-header">
    <div class="app-header__inner">
      <a class="wordmark" :href="navigation[0].href" :aria-label="name + ' · ' + t('总览')" :title="name">{{ name }}</a>
      <PrimaryNavigation />
      <div class="header-actions">
        <LanguagePicker /><AppearancePicker /><div class="header-logout"><LogoutButton /></div>
        <button type="button" class="icon-button mobile-menu-button" :aria-label="t('打开菜单')" :aria-expanded="menuOpen" @click="menuOpen = true"><AppIcon name="menu" :size="21" /></button>
      </div>
    </div>
    <MobileNavigation v-model="menuOpen" :name="name" />
  </header>
</template>

