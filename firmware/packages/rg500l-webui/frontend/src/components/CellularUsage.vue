<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import { percent, usageAmount, type QuotaSummary } from '../data/quota'
import AppIcon from './AppIcon.vue'

const props = defineProps<{ quota: QuotaSummary | null }>()
const month = computed(() => usageAmount(props.quota?.month_used_bytes))
const boot = computed(() => usageAmount(props.quota?.boot_used_bytes))
const plan = computed(() => {
  const q = props.quota
  if (!q?.enabled) return null
  return {
    used: usageAmount(q.used_bytes), limit: usageAmount(q.limit_bytes), remaining: usageAmount(q.remaining_bytes),
    progress: percent(q),
  }
})
</script>

<template>
  <div class="network-usage">
    <RouterLink v-if="quota && plan" to="/cellular/traffic" class="network-quota" :class="'is-' + quota.stage">
      <div class="network-quota__row">
        <span class="usage-plan">
          {{ quota.plan_type === 'monthly' ? t('本期已用') : t('累计已用') }}
          <span><strong>{{ plan.used.value }}</strong> {{ plan.used.unit }} /</span>
          <span><strong>{{ plan.limit.value }}</strong> {{ plan.limit.unit }}</span>
        </span>
        <span class="network-quota__end">{{ t('剩余') }} <strong>{{ plan.remaining.value }}</strong> {{ plan.remaining.unit }} <AppIcon name="chevronRight" :size="14" /></span>
      </div>
      <div class="network-quota__bar" role="progressbar" :aria-label="t('流量限制')" :aria-valuenow="Number(plan.progress.toFixed(2))"
        :aria-valuetext="plan.used.value + ' ' + plan.used.unit + ' / ' + plan.limit.value + ' ' + plan.limit.unit">
        <span :style="{ width: plan.progress + '%' }"></span>
      </div>
    </RouterLink>
    <dl v-else class="usage-totals">
      <div><dt>{{ t('本月已用流量') }}</dt><dd>{{ month.value }}<span v-if="month.unit">{{ month.unit }}</span></dd></div>
      <div><dt>{{ t('本次开机已用流量') }}</dt><dd>{{ boot.value }}<span v-if="boot.unit">{{ boot.unit }}</span></dd></div>
    </dl>
  </div>
</template>

<style scoped>
.network-usage { margin-top:1rem; padding-top:.875rem; border-top:1px solid var(--divider); font-variant-numeric:tabular-nums; color:var(--text-secondary); }
.usage-totals { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:1rem; text-align:center; }
.usage-totals dt { font-size:var(--data-label-size); }
.usage-totals dd { color:var(--text); font-size:var(--data-value-size); font-weight:600; margin-top:.25rem; }
.usage-totals dd span { margin-left:.25rem; font-size:var(--data-unit-size); font-weight:400; color:var(--text-secondary); }
.network-quota { display:block; color:inherit; font-size:var(--font-sm); }
.network-quota__bar { height:3px; border-radius:2px; overflow:hidden; background:var(--divider); }
.network-quota__bar span { display:block; height:100%; background:var(--accent); }
.is-warning .network-quota__bar span { background:var(--warning-text); }
.is-cutoff .network-quota__bar span { background:var(--danger-fill); }
.network-quota__row,.usage-plan,.network-quota__end { display:flex; align-items:baseline; flex-wrap:wrap; gap:.25rem; }
.network-quota__row { margin-bottom:.625rem; justify-content:space-between; gap:.375rem .75rem; }
.network-quota strong { color:var(--text); font-weight:600; }
.network-quota__end { margin-left:auto; }
.network-quota__end .app-icon { align-self:center; }
@container network (max-width:16rem) {
  .usage-totals { grid-template-columns:minmax(0,1fr); gap:.625rem; text-align:left; }
  .usage-totals > div { display:flex; align-items:baseline; flex-wrap:wrap; gap:.25rem .75rem; }
  .usage-totals dd { margin:0 0 0 auto; }
}
</style>
