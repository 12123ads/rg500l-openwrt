<script setup lang="ts">
import { t } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import MetricGrid from '../components/MetricGrid.vue'
import EmptyState from '../components/EmptyState.vue'
import AppButton from '../components/AppButton.vue'
</script>
<template>
  <div class="page-stack">
    <StatusCard :title="t('防火墙状态')" icon="shield"><MetricGrid :labels="[t('运行状态'), t('默认策略'), t('活动连接')]" /></StatusCard>
    <StatusCard :title="t('访问策略')" icon="lock"><EmptyState icon="shield" :title="t('暂不可用')"><AppButton disabled>{{ t('管理规则') }}</AppButton></EmptyState></StatusCard>
  </div>
</template>

