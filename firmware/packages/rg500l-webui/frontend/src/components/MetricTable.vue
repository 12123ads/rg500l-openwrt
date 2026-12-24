<script setup lang="ts">
import { t } from '../i18n'
import { computed, useId } from 'vue'
import MetricValue from './MetricValue.vue'
import { blank, type Table } from '../data/metrics'
const props = defineProps<{ table: Table; label: string; visibleRows?: number }>()
const id = useId()
// Only move a unit into the header when every reported value agrees. Raw
// vendor codes never acquire a physical unit from an adjacent measurement.
const columnUnits = computed(() => Object.fromEntries(props.table.columns.map(column => {
  const values = props.table.rows.map(row => row.values[column.key]).filter(v => v && v.text !== '—')
  const unit = values[0]?.unit
  return [column.key, unit && values.every(v => !v!.raw && v!.unit === unit) ? unit : '']
})))
</script>
<template>
  <div class="metric-table-container"><div class="engineering-scroll" :class="{ 'engineering-scroll--fixed': visibleRows }" :style="visibleRows ? { '--visible-rows': visibleRows } : undefined" :data-metrics-scroll="table.key" role="region" :aria-labelledby="id" tabindex="0">
    <table class="engineering-table" :style="{ '--metric-columns': table.columns.length, '--metric-first-width': '6rem' }">
      <caption :id="id" class="sr-only">{{ t(label) }}</caption>
      <thead><tr><th v-for="column in table.columns" :key="column.key" scope="col"><span>{{ t(column.label) }}</span><span class="engineering-column-unit">{{ columnUnits[column.key] ? t(columnUnits[column.key]) : '\u00a0' }}</span></th></tr></thead>
      <tbody>
        <tr v-for="row in table.rows" :key="row.key" :data-metric-row="row.key"><td v-for="column in table.columns" :key="column.key" :data-column="column.key" :data-omitted="!(column.key in row.values)" :data-unit-in-heading="!!columnUnits[column.key]"><span class="engineering-cell-label">{{ t(column.label) }}</span><MetricValue :value="row.values[column.key] ?? blank()" /></td></tr>
        <tr v-if="!table.rows.length"><td :colspan="table.columns.length" class="engineering-empty">{{ t('暂无数据') }}</td></tr>
      </tbody>
    </table>
  </div></div>
</template>
