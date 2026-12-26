<script setup lang="ts">
import { computed, ref } from 'vue'
import { t } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import MetricFields from '../components/MetricFields.vue'
import MetricTable from '../components/MetricTable.vue'
import MetricDisclosure from '../components/MetricDisclosure.vue'
import MetricViewport from '../components/MetricViewport.vue'
import CarrierOverview from '../components/CarrierOverview.vue'
import { connectionLayout } from '../data/metricsLayout'
import { useMetrics } from '../composables/useMetrics'
import { useMetricsScroll } from '../composables/useMetricsScroll'
import '../styles/metrics.css'

const showInactive = ref(false)
// User intent survives topic expiry and SCC reorder; keys follow native slots.
const expanded = ref<Record<string, boolean>>({ mac: true })
const defaultExpanded = ref(false)
const carrierRevision = ref(0)
const sectionKeys = ['protocol', 'mac', 'measurements', 'rx', 'signals', 'neighbors', 'counters']
const isExpanded = (key: string) => expanded.value[key] ?? defaultExpanded.value
// Only open slow groups are dispatched; an all-collapsed page sends an empty
// list, while an omitted parameter keeps the full legacy set for other callers.
// An open carrier detail needs the slow band group; no dynamic carrier key is
// sent as a section.
const sections = computed(() => {
  const open = sectionKeys.filter(key => isExpanded(key))
  if (defaultExpanded.value || Object.entries(expanded.value).some(([key, value]) => value && key.startsWith('carrier:')))
    open.push('carriers')
  return open.join(',')
})
const { view, hasSnapshot, connected } = useMetrics(() => sections.value)
const connection = computed(() => connectionLayout(view.value.connectionSummary))
const visibleCarriers = computed(() => showInactive.value ? view.value.configuredCarriers : view.value.carrierSlots)
const expansionKeys = computed(() => [...sectionKeys, ...visibleCarriers.value.map(carrier => `carrier:${carrier.key}`)])
const visibleExpansion = computed(() => Object.fromEntries(expansionKeys.value.map(key => [key, isExpanded(key)])))
const allExpanded = computed(() => expansionKeys.value.every(isExpanded))
const pageRoot = ref<HTMLElement | null>(null)
const markUserChange = useMetricsScroll(pageRoot, view)
function setExpanded(key: string, open: boolean) { markUserChange(); if (key.startsWith('carrier:')) carrierRevision.value++; expanded.value[key] = open }
function toggle(key: string) { setExpanded(key, !isExpanded(key)) }
function toggleAll() { markUserChange(); carrierRevision.value++; defaultExpanded.value = !allExpanded.value; expanded.value = {} }
function toggleInactive() { markUserChange(); carrierRevision.value++; showInactive.value = !showInactive.value }
</script>
<template>
  <div ref="pageRoot" class="page-stack metrics-page">
    <StatusCard :title="t('连接概况')" icon="cellular" class="metrics-connection" data-metrics-anchor="connection">
      <template #action><div class="metrics-actions">
        <span role="status" class="metrics-feed-state" :class="{ 'metrics-placeholder': connected }">{{ t(hasSnapshot ? '连接中断' : '等待数据') }}</span>
        <button type="button" class="metrics-toggle" :aria-pressed="allExpanded" @click="toggleAll">{{ t(allExpanded ? '收起全部详情' : '展开全部详情') }}</button>
      </div></template>
      <MetricFields class="connection-summary" :fields="connection.summary" />
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('protocol')" @update:open="setExpanded('protocol', $event)" :title="t('协议与签约信息')" class="connection-protocol">
        <div class="metric-field-groups connection-detail-groups"><section v-for="group in connection.groups" :key="group.key" class="metric-field-group"><h4>{{ t(group.title) }}</h4><MetricFields :fields="group.fields" /></section></div>
      </MetricDisclosure>
    </StatusCard>
    <StatusCard :title="t('载波信息')" icon="layers" class="metrics-carriers" data-metrics-anchor="carriers">
      <template #action><div class="metrics-actions">
        <span class="neutral-badge" :class="{ 'metrics-placeholder': !view.aggregationLabel }" :aria-hidden="!view.aggregationLabel">{{ view.aggregationLabel || t('CA · 已激活 {active} / 已配置 {configured}', { active: 0, configured: 0 }) }}</span>
        <button type="button" class="metrics-toggle" :class="{ 'metrics-placeholder': !view.inactiveCarrierCount && !showInactive }" :disabled="!view.inactiveCarrierCount && !showInactive" :aria-pressed="showInactive" @click="toggleInactive">{{ showInactive ? t('隐藏未激活载波') : t('显示未激活载波') }}<span v-if="view.inactiveCarrierCount"> · {{ view.inactiveCarrierCount }}</span></button>
      </div></template>
      <MetricViewport :ready="hasSnapshot" class="metrics-carrier-window" :label="t('载波信息')" :revision="carrierRevision"><CarrierOverview :carriers="visibleCarriers" :expanded="visibleExpansion" @toggle="toggle" /></MetricViewport>
    </StatusCard>
    <StatusCard :title="t('详细诊断')" icon="chart" class="metrics-diagnostics">
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('mac')" @update:open="setExpanded('mac', $event)" :title="t('MAC 层调度与误块率')" data-metrics-anchor="mac">
        <MetricTable :table="view.macTable" :label="t('MAC 层调度与误块率')" />
      </MetricDisclosure>
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('measurements')" @update:open="setExpanded('measurements', $event)" :title="t('信道与波束测量')" data-metrics-anchor="measurements">
        <div class="metrics-measurement-groups"><section v-for="group in view.measurements" :key="group.key" :data-metric-group="group.key" class="engineering-group"><h4>{{ t(group.title) }}</h4><MetricFields :fields="group.fields" /></section><div v-if="!view.measurements.length" class="engineering-empty">{{ t('暂无数据') }}</div></div>
      </MetricDisclosure>
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('rx')" @update:open="setExpanded('rx', $event)" :title="t('接收路径')" data-metrics-anchor="rx">
        <div class="engineering-groups"><section v-for="table in view.rx" :key="table.key" :data-metric-group="table.key" class="engineering-group"><h4>{{ t(table.title) }}</h4><MetricTable :table="table" :label="'RX · ' + table.title" /></section><div v-if="!view.rx.length" class="engineering-empty">{{ t('暂无数据') }}</div></div>
      </MetricDisclosure>
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('signals')" @update:open="setExpanded('signals', $event)" :title="t('信号与频段')" data-metrics-anchor="signals">
        <div class="engineering-groups"><section v-for="group in view.signals" :key="group.key" :data-metric-group="group.key" class="engineering-group"><h4>{{ t(group.title) }}</h4><MetricFields :fields="group.fields" /></section><div v-if="!view.signals.length" class="engineering-empty">{{ t('暂无数据') }}</div></div>
      </MetricDisclosure>
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('neighbors')" @update:open="setExpanded('neighbors', $event)" :title="t('邻区报告')" :count="view.neighborCount" data-metrics-anchor="neighbors">
        <MetricTable :table="view.neighbors" :label="t('邻区报告')" />
      </MetricDisclosure>
      <MetricDisclosure :ready="hasSnapshot" :open="isExpanded('counters')" @update:open="setExpanded('counters', $event)" :title="t('接入与切换统计')" data-metrics-anchor="counters">
        <MetricTable :table="view.countersTable" :label="t('接入与切换统计')" />
        <MetricFields v-if="view.scg.length || view.rejections.length" class="metrics-diagnostic-fields" :fields="[...view.scg, ...view.rejections]" />
      </MetricDisclosure>
    </StatusCard>
  </div>
</template>
