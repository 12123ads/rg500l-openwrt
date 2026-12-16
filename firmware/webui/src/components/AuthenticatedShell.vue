<script setup lang="ts">
import { watchEffect } from 'vue'
import { t } from '../i18n'
import AppHeader from './AppHeader.vue'
import OverviewPage from '../pages/OverviewPage.vue'
import { useOverview } from '../composables/useOverview'

const props = defineProps<{ link: Link; rpc: Rpc; poll: Poll }>()
const panel = useOverview(props.link, props.rpc, props.poll)
const { name } = panel
watchEffect(() => { document.title = name.value + ' · ' + t('总览') })
</script>
<template>
  <a class="skip-link" href="#content">{{ t('跳到主内容') }}</a>
  <AppHeader :name="name" />
  <div class="workspace-shell">
    <main id="content" class="page-container page-container--overview" tabindex="-1">
      <h1 id="page-title" :title="name">{{ name }} · {{ t('总览') }}</h1>
      <OverviewPage :panel="panel" />
    </main>
  </div>
</template>
