<script setup lang="ts">
import { deviceName } from "../deviceName"
import { t } from '../i18n'
import { ref, onMounted, onBeforeUnmount } from 'vue'
import PrimaryNavigation from './PrimaryNavigation.vue'
import MobileNavigation from './MobileNavigation.vue'
import AppearancePicker from './AppearancePicker.vue'
import LanguagePicker from './LanguagePicker.vue'
import AppIcon from './AppIcon.vue'
import LogoutButton from './LogoutButton.vue'
const menuOpen = ref(false)
const header = ref<HTMLElement>()
let headerGeometry: ResizeObserver | undefined
onMounted(() => {
  headerGeometry = new ResizeObserver(() => {
    if (header.value) document.documentElement.style.setProperty('--header-occupied-height', `${header.value.getBoundingClientRect().height}px`)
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
      <RouterLink class="wordmark" to="/" :aria-label="deviceName + ' · ' + t('总览')">{{ deviceName }}<span>FWA</span></RouterLink>
      <PrimaryNavigation />
      <div class="header-actions">
        <LanguagePicker /><AppearancePicker /><div class="header-logout"><LogoutButton /></div>
        <button type="button" class="icon-button mobile-menu-button" :aria-label="t('打开菜单')" :aria-expanded="menuOpen" @click="menuOpen = true"><AppIcon name="menu" :size="21" /></button>
      </div>
    </div>
    <MobileNavigation v-model="menuOpen" />
  </header>
</template>

