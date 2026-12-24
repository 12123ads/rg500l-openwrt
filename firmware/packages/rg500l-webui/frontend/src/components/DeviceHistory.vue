<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from 'vue'
import { t, locale } from '../i18n'
import StatusCard from './StatusCard.vue'
import AppSelect from './AppSelect.vue'
import AppButton from './AppButton.vue'
import HistoryMetricChart from './HistoryMetricChart.vue'
import HistoryNetworkChart from './HistoryNetworkChart.vue'
import { useDeviceHistory } from '../composables/useDeviceHistory'
import { frequencyMetrics, temperatureMetrics, signalMetrics, nearestHistoryPoint, type HistoryRange } from '../data/deviceHistory'
const { range, data, loading, error, refresh } = useDeviceHistory()
const id = useId(), selectedTime = ref<number | null | undefined>(null)
const charts = ref<HTMLElement>()
let layoutObserver: ResizeObserver | undefined, layoutFrame = 0
const rsrpMetrics = signalMetrics('rsrp'), rsrqMetrics = signalMetrics('rsrq'), sinrMetrics = signalMetrics('sinr')
const selection = computed({ get: () => String(range.value), set: value => { range.value = Number(value) as HistoryRange } })
const ranges = [{ id: '3600', label: '最近 1 小时' }, { id: '21600', label: '最近 6 小时' }, { id: '86400', label: '最近 24 小时' }, { id: '604800', label: '最近 7 天' }]
const selected = computed(() => data.value && selectedTime.value !== undefined ? selectedTime.value === null ? data.value.points.length - 1 : nearestHistoryPoint(data.value.points, selectedTime.value) : -1)
function select(index: number) { if (index < 0) { selectedTime.value = undefined; return }; const point = data.value?.points[index]; if (point) selectedTime.value = (point.start_ms + point.end_ms) / 2 }
const temperatures = computed(() => temperatureMetrics.filter(metric => data.value?.capabilities.temperatures.includes(metric.id)))
watch(range, () => { selectedTime.value = null })
const current = computed(() => data.value && data.value.status === 'ok' && data.value.clock.trusted)
const stale = computed(() => data.value?.clock.trusted && data.value.latest_sample_ms !== null && data.value.server_time_ms - data.value.latest_sample_ms > 90000)
const latest = computed(() => data.value?.latest_sample_ms && data.value.clock.trusted ? new Intl.DateTimeFormat(locale.value, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' }).format(data.value.latest_sample_ms) : '')
const message = computed(() => {
  if (error.value) return error.value
  if (!data.value) return loading.value ? '正在读取历史记录…' : '暂无历史记录'
  if (!data.value.clock.trusted || data.value.reason === 'clock_untrusted') return '等待设备时间校准后记录历史数据'
  if (data.value.status === 'unavailable') {
    const reason = data.value.reason || data.value.storage.reason
    return reason === 'storage_full' ? '存储空间不足，历史记录已暂停' : reason === 'database_corrupt' || reason === 'database_version' ? '历史记录暂时无法读取，已有数据已保留' : reason === 'query_timeout' || reason === 'database_busy' ? '历史记录暂时繁忙，请重试' : '设备存储暂不可用，历史记录已暂停'
  }
  if (data.value.status === 'empty') return '尚无历史记录，采集后将在这里显示'
  if (stale.value) return '历史记录暂未更新，以下显示已保存的数据'
  return ''
})
function alignChartRows() {
  if (!charts.value) return
  const half = Array.from(charts.value.querySelectorAll<HTMLElement>(':scope > .history-chart:not(.device-history__wide)'))
  const desktop = matchMedia('(min-width:48.01rem)').matches
  for (let index = 0; index < half.length; index += 2) {
    const pair = half.slice(index, index + 2)
    const height = (selector: string) => desktop ? Math.max(0, ...pair.map(chart => chart.querySelector(selector)?.getBoundingClientRect().height || 0)) : 0
    const heading = height('.history-chart__heading-content'), legend = height('.history-chart__legend-content')
    for (const chart of pair) {
      chart.style.setProperty('--history-heading-size', heading + 'px')
      chart.style.setProperty('--history-legend-size', legend + 'px')
      chart.style.setProperty('--history-legend-margin', legend ? '.5rem' : '0px')
    }
  }
}
function observeChartRows() {
  layoutObserver?.disconnect()
  if (CSS.supports('grid-template-rows', 'subgrid') || !charts.value) return
  // Measure natural contents so old browsers also align wrapped headings and legends.
  layoutObserver = new ResizeObserver(() => { cancelAnimationFrame(layoutFrame); layoutFrame = requestAnimationFrame(alignChartRows) })
  layoutObserver.observe(charts.value)
  for (const element of charts.value.querySelectorAll('.history-chart__heading-content, .history-chart__legend-content')) layoutObserver.observe(element)
  alignChartRows()
}
watch([current, () => JSON.stringify(data.value?.capabilities), locale], () => { void nextTick(observeChartRows) }, { flush: 'post' })
onMounted(observeChartRows)
onBeforeUnmount(() => { layoutObserver?.disconnect(); cancelAnimationFrame(layoutFrame) })
</script>
<template>
  <StatusCard class="device-history" title="设备历史" icon="chart">
    <template #action><div class="device-history__range"><label :id="id + '-range'" class="sr-only">{{ t('历史记录时间范围') }}</label><AppSelect v-model="selection" :options="ranges" :labelledby="id + '-range'" /></div></template>
    <div class="device-history__summary"><p>{{ t('每 30 秒记录 · 最多 1440 条（约 12 小时）') }}</p><p v-if="latest">{{ t('最近记录：{time}', { time: latest }) }}</p></div>
    <div v-if="message" class="device-history__notice" :class="{ 'is-error': error || data?.status === 'unavailable' }" role="status"><span>{{ t(message) }}</span><AppButton v-if="!loading && (error || data?.status === 'unavailable')" variant="secondary" @click="refresh">{{ t('重试') }}</AppButton></div>
    <div v-if="current" ref="charts" class="device-history__charts" :aria-busy="loading || undefined">
      <HistoryNetworkChart v-if="data!.capabilities.cellular" class="device-history__wide" :history="data!" :selected="selected" @select="select" />
      <HistoryMetricChart v-if="temperatures.length" class="device-history__wide" title="设备温度" :metrics="temperatures" :history="data!" :selected="selected" @select="select" />
      <HistoryMetricChart v-if="data!.capabilities.soc_frequency" title="处理器频率" :metrics="frequencyMetrics" :history="data!" :selected="selected" @select="select" />
      <HistoryMetricChart v-if="data!.capabilities.cellular" title="RSRP" :metrics="rsrpMetrics" :history="data!" :selected="selected" @select="select" />
      <HistoryMetricChart v-if="data!.capabilities.cellular" title="RSRQ" :metrics="rsrqMetrics" :history="data!" :selected="selected" @select="select" />
      <HistoryMetricChart v-if="data!.capabilities.cellular" title="SINR" :metrics="sinrMetrics" :history="data!" :selected="selected" @select="select" />
    </div>
  </StatusCard>
</template>
<style scoped>
.device-history__range{width:12rem;max-width:100%;min-width:0;margin-inline-start:auto}
.device-history__summary{display:flex;flex-wrap:wrap;justify-content:space-between;gap:.25rem 1rem;margin-bottom:1.25rem;color:var(--text-secondary);font-size:var(--font-sm);line-height:1.5;overflow-wrap:anywhere}.device-history__summary p{margin:0}
.device-history__notice{display:flex;align-items:center;justify-content:space-between;gap:1rem;min-width:0;padding:1rem 0;color:var(--text-secondary);font-size:var(--font-sm);line-height:1.6;overflow-wrap:anywhere}.device-history__notice.is-error{color:var(--danger-text)}
.device-history__charts{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.5rem;min-width:0}.device-history__charts>section{padding-top:1.5rem;border-top:1px solid var(--divider)}.device-history__charts>section:first-child{padding-top:0;border-top:0}.device-history__wide{grid-column:1/-1}
@media(max-width:48rem){.device-history__charts{grid-template-columns:minmax(0,1fr)}}
@supports(grid-template-rows:subgrid){@media(min-width:48.01rem){.device-history__charts>.history-chart:not(.device-history__wide){display:grid;grid-row:span 4;grid-template-rows:subgrid;row-gap:0}}}
@media(max-width:36rem){.device-history :deep(.card-header){flex-wrap:wrap}.device-history__range{width:100%;margin-inline-start:0}.device-history__notice{align-items:flex-start;flex-direction:column}}
</style>
