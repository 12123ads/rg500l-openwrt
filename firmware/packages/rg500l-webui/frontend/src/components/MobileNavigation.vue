<script setup lang="ts">
import { deviceName } from "../deviceName"
import { t } from '../i18n'
import { ref, watch, nextTick, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import { pageById } from '../navigation'
import AppIcon from './AppIcon.vue'
import LogoutButton from './LogoutButton.vue'
import { toolboxNavigation as navigation, refreshToolbox } from '../composables/useToolbox'
import NavigationEntry from './NavigationEntry.vue'
const open = defineModel<boolean>({ default: false })
const dialog = ref<HTMLDialogElement>()
const route = useRoute()
const expanded = ref<string | null>(null)
let previousFocus: HTMLElement | null = null
let previousOverflow = ''
function close() { open.value = false }
function trapTab(event: KeyboardEvent) {
  if (event.key !== 'Tab') return
  const items = Array.from(dialog.value?.querySelectorAll<HTMLElement>('button:not([disabled]),a[href]') || []).filter(item => item.getClientRects().length)
  const first = items[0], last = items[items.length - 1]
  if (!first || !last) return
  if (event.shiftKey && (document.activeElement === first || !dialog.value?.contains(document.activeElement))) {
    event.preventDefault(); last.focus()
  } else if (!event.shiftKey && (document.activeElement === last || !dialog.value?.contains(document.activeElement))) {
    event.preventDefault(); first.focus()
  }
}
watch(open, async (value) => {
  await nextTick()
  if (value) {
    void refreshToolbox()
    expanded.value = null
    // Touch/WebKit may leave focus on the page instead of the tapped trigger.
    previousFocus = document.querySelector<HTMLElement>('.mobile-menu-button') || document.activeElement as HTMLElement
    previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    dialog.value?.showModal()
  } else {
    dialog.value?.close()
    document.body.style.overflow = previousOverflow
    previousFocus?.focus()
  }
})
watch(() => route.fullPath, close)
const wide = window.matchMedia('(min-width: 64rem)')
function onResize() { if (wide.matches && open.value) close() }
function backdrop(event: MouseEvent) { if (event.target === dialog.value) close() }
onMounted(() => wide.addEventListener('change', onResize))
onUnmounted(() => { wide.removeEventListener('change', onResize); if (open.value) document.body.style.overflow = previousOverflow })
</script>
<template>
  <Teleport to="body">
    <dialog ref="dialog" class="mobile-dialog" aria-labelledby="navigation-title" @cancel.prevent="close" @click="backdrop" @keydown="trapTab">
      <div class="mobile-drawer">
        <header class="mobile-drawer__header"><h2 id="navigation-title">{{ t('导航') }}</h2><button class="icon-button" type="button" :aria-label="t('关闭菜单')" @click="close"><AppIcon name="close" :size="18" /></button></header>
        <nav class="mobile-nav" :aria-label="t('移动导航')">
          <div v-for="item in navigation" :key="item.id" class="mobile-nav__group">
            <template v-if="item.children">
              <button type="button" class="mobile-nav__toggle" :class="{ 'is-active': item.children.includes(String(route.name)) }"
                :aria-expanded="expanded === item.id" :aria-controls="'mobile-group-' + item.id" @click="expanded = expanded === item.id ? null : item.id">
                <AppIcon :name="item.icon" :size="20" /><span>{{ t(item.title) }}</span><AppIcon name="chevronDown" :size="12" :class="{ 'turn-chevron': expanded === item.id }" />
              </button>
              <Transition name="mobile-group"><div v-show="expanded === item.id" :id="'mobile-group-' + item.id">
              <NavigationEntry v-for="child in item.children" :key="child" :id="child" class="mobile-nav__child" @select="close" />
              </div></Transition>
            </template>
            <RouterLink v-else class="mobile-nav__link" :to="pageById(item.page!).path" :aria-current="route.name === item.page ? 'page' : undefined" @click="close">
              <AppIcon :name="item.icon" :size="20" /><span>{{ t(item.title) }}</span>
            </RouterLink>
          </div>
        </nav>
        <div class="mobile-drawer__logout"><LogoutButton /></div>
        <div class="mobile-drawer__footer">{{ deviceName }} <span>FWA WebUI</span></div>
      </div>
    </dialog>
  </Teleport>
</template>

