<script setup lang="ts">
import { t } from '../i18n'
import { provideTrafficChart } from '../composables/useTrafficChart'
import { computed, nextTick, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { type PageDefinition } from '../navigation'
import { installDeviceCapabilities } from '../composables/useDeviceCapabilities'
import AppHeader from './AppHeader.vue'
import { installWifi } from '../composables/useWifi'
import { installToolbox } from '../composables/useToolbox'
import { navigationIssue } from '../composables/navigationRecovery'
import { authState, enterPanel } from '../composables/useAuth'
import { installCalls, incomingCall } from '../composables/useCalls'
import CallControls from './CallControls.vue'
import '../styles/calls.css'
provideTrafficChart()
installCalls()
const route = useRoute()
const page = computed(() => route.meta.page as PageDefinition | undefined)
const announcement = ref('')
installDeviceCapabilities()
installWifi()
installToolbox()
let entered=false, enterTimer: ReturnType<typeof setTimeout> | undefined, mounted=false
async function releaseServices() {
  if (!mounted || entered || authState.value?.setup !== 'complete' || !authState.value.authenticated) return
  try { await enterPanel(); entered=true } catch { if (mounted) enterTimer=setTimeout(releaseServices,1500) }
}
onMounted(() => { mounted=true; void releaseServices() })
onBeforeUnmount(() => { mounted=false;clearTimeout(enterTimer) })
function focusMain() { document.getElementById('main-content')?.focus() }
watch(() => route.fullPath, async (_to, from) => {
  if (!from) return
  await nextTick()
  announcement.value = page.value?.title || ''
  // Move focus to changed content, never recreate the persistent header.
  document.getElementById('page-title')?.focus({ preventScroll: true })
})
</script>
<template>
  <a class="skip-link" href="#main-content" @click.prevent="focusMain">{{ t('跳至内容') }}</a>
  <AppHeader />
  <div class="workspace-shell">
  <main id="main-content" tabindex="-1" class="page-container" :class="{ 'page-container--settings': ['network', 'auxiliary'].includes(String(route.name)), 'page-container--overview': route.name === 'overview' }">
    <h1 id="page-title" class="sr-only" tabindex="-1">{{ t(page?.title) }}</h1>
    <RouterView v-slot="{ Component }">
      <component :is="Component" :key="route.name" class="page-view" />
    </RouterView>
  </main>
  </div>
  <Transition name="call"><aside v-if="incomingCall && route.name !== 'calls'" class="call-notice" :aria-label="t('来电')" role="status"><div><p>{{ t('来电') }}</p><strong>{{ incomingCall.number || t('未知号码') }}</strong></div><CallControls :call="incomingCall" /><RouterLink to="/calls">{{ t('查看通话') }}</RouterLink></aside></Transition>
  <div class="sr-only" aria-live="polite">{{ t(announcement) }}</div>
  <div v-if="navigationIssue" class="navigation-notice" role="alert">
    <span>{{ t(navigationIssue.otherTab ? '当前页面将保留' : '页面加载失败') }}</span>
    <a v-if="navigationIssue.otherTab" class="app-button app-button--secondary" :href="navigationIssue.otherTab" target="_blank" rel="noopener">{{ t('在新标签页打开') }}</a>
    <button v-else-if="navigationIssue.retry" type="button" class="app-button app-button--secondary" :disabled="navigationIssue.checking" @click="navigationIssue.retry()">{{ navigationIssue.checking ? t('正在重试…') : t('重新打开') }}</button>
    <button type="button" class="app-button app-button--secondary" @click="navigationIssue = undefined">{{ t('关闭窗口') }}</button>
  </div>
</template>

