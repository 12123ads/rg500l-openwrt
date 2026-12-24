<script setup lang="ts">
import { t } from '../i18n'
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import type { PageDefinition } from '../navigation'
import StatusCard from '../components/StatusCard.vue'
import EmptyState from '../components/EmptyState.vue'
const route = useRoute()
const page = computed(() => route.meta.page as PageDefinition)
</script>
<template>
  <StatusCard :title="page.title" :icon="page.icon">
    <EmptyState :icon="page.icon" :title="t('暂不可用')" />
  </StatusCard>
</template>
