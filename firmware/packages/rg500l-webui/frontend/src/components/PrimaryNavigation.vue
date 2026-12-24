<script setup lang="ts">
import { t } from '../i18n'
import { computed, ref } from 'vue'
import { useRoute } from 'vue-router'
import { pageById, type PageDefinition } from '../navigation'
import AppIcon from './AppIcon.vue'
import { toolboxNavigation as navigation, refreshToolbox } from '../composables/useToolbox'
import NavigationEntry from './NavigationEntry.vue'
import AppPopover from './AppPopover.vue'
const route = useRoute()
const group = computed(() => (route.meta.page as PageDefinition)?.group)
const openMenu = ref<string | null>(null)
function setMenu(id: string, value: boolean) {
  if (value) { openMenu.value = id; if(id==='toolbox')void refreshToolbox() }
  else if (openMenu.value === id) openMenu.value = null
}
</script>
<template>
  <nav class="primary-nav" :aria-label="t('主导航')">
    <template v-for="item in navigation" :key="item.id">
      <AppPopover v-if="item.children" :label="item.title" :active="group === item.id" hover
        :model-value="openMenu === item.id" @update:model-value="setMenu(item.id, $event)">
        <template #trigger="{ open }"><AppIcon :name="item.icon" :size="18" /><span>{{ t(item.title) }}</span><AppIcon name="chevronDown" :size="10" :class="{ 'turn-chevron': open }" /></template>
        <template #default="{ close }">
          <div class="nav-submenu" :aria-label="t(item.title)">
            <NavigationEntry v-for="child in item.children" :key="child" :id="child" icon class="submenu-link" @select="close" />
          </div>
        </template>
      </AppPopover>
      <RouterLink v-else :to="pageById(item.page!).path" class="nav-link" :class="{ 'is-active': group === item.id }" :aria-current="group === item.id ? 'page' : undefined" @pointerenter="openMenu = null"><AppIcon :name="item.icon" :size="18" /><span>{{ t(item.title) }}</span></RouterLink>
    </template>
  </nav>
</template>

