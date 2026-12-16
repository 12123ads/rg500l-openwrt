<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import AppIcon from '../components/AppIcon.vue'
import TrafficChart from '../components/TrafficChart.vue'
import AnimatedNumber from '../components/AnimatedNumber.vue'
import type { Panel } from '../composables/useOverview'

const { panel } = defineProps<{ panel: Panel }>()
const { view, speed, error, labels } = panel
const resources = [
  ['load', '1 分钟负载', 'cpu'], ['memory', '内存使用率', 'memory'],
  ['kernel', '内核版本', 'kernel'], ['uptime', '运行时间', 'clock']
] as const
const controls = [['up', '连接'], ['down', '断开'], ['redial', '重拨']] as const
const channels = [['down', '下行'], ['up', '上行']] as const
const details = computed(() => {
  const v = view.value
  return [
    ['基带', t(labels[v.modem ?? ''] || '—')],
    ['SIM', t(v.sim === 'ready' ? '就绪' : v.sim === 'locked' ? '已锁定' : '—')],
    ['CSQ', v.csq], ['连接状态', t(labels[v.state ?? ''] || '—')],
    ['蜂窝接口', v.device || '—'], ['本次在线', v.connected],
    ['IPv4', v.v4], ['IPv6', v.v6], ['累计接收', v.rx], ['累计发送', v.tx]
  ]
})
</script>
<template>
  <div class="live-overview">
    <p v-if="error" role="alert">{{ t(error) }} <button @click="panel.refresh">{{ t('重试') }}</button></p>
    <section class="resource-grid" :aria-label="t('设备资源')">
      <article v-for="[key, title, icon] in resources" :key="key" class="resource-card" :data-resource="key">
        <div class="resource-heading"><AppIcon :name="icon" :size="16" />{{ t(title) }}</div>
        <strong class="resource-reading">{{ view[key] }}</strong>
      </article>
    </section>
    <div class="overview-details">
      <section class="network-card" :aria-label="t('蜂窝网络')">
        <div class="network-heading">
          <strong class="operator-name">{{ view.operator === '—' ? t('蜂窝网络') : view.operator }}</strong>
          <span class="rat-label">{{ view.rat }}</span>
        </div>
        <dl class="address-list">
          <div v-for="[title, value] in details" :key="title"><dt>{{ t(title) }}</dt><dd>{{ value }}</dd></div>
        </dl>
        <div class="link-controls">
          <button v-for="[method, label] in controls" :key="method" :disabled="panel.disabled(method)"
            @click="panel.run(method)">{{ t(label) }}</button>
        </div>
      </section>
      <section class="network-card traffic-card">
        <div class="traffic-heading"><strong>{{ t('接口估算速率') }}</strong>{{ view.device }}</div>
        <div class="traffic-readings">
          <div v-for="[key, title] in channels" :key="key" :class="['traffic-reading', 'traffic-reading--' + key]">
            <AppIcon :name="key" :size="18" /><span>{{ t(title) }}</span>
            <AnimatedNumber :value="speed[key]" :scale="1000000" :decimals="2" fixed />
            <span class="rate-unit">Mbps</span>
          </div>
        </div>
        <div class="traffic-canvas">
          <TrafficChart v-if="speed.down !== null" :source="view.device" :down="speed.down" :up="speed.up" />
        </div>
      </section>
    </div>
  </div>
</template>
<style scoped>
.live-overview { display:grid; gap:var(--layout-gap); font-variant-numeric:tabular-nums; container:overview / inline-size; }
.resource-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:var(--layout-gap); }
.resource-card,.network-card { min-width:0; background:var(--surface); border:1px solid var(--border); border-radius:var(--card-radius); box-shadow:var(--shadow-card); }
.resource-card { position:relative; padding:1.25rem 1rem 1.75rem; text-align:center; }
.resource-heading { display:flex; align-items:center; justify-content:center; gap:.5rem; color:var(--text-secondary); font-size:.875rem; font-weight:500; line-height:1.5; }
.overview-details { display:grid; grid-template-columns:repeat(12,minmax(0,1fr)); gap:var(--layout-gap); align-items:stretch; }
.network-card { grid-column:span 6; padding:var(--card-inset); display:flex; flex-direction:column; container:network / inline-size; }
.network-heading { display:flex; align-items:baseline; flex-wrap:wrap; gap:.5rem 1rem; }
.operator-name { flex:1 1 6em; min-width:0; font-size:1.25rem; line-height:1.5; font-weight:600; overflow-wrap:anywhere; }
.rat-label { display:inline-flex; align-items:flex-start; flex:0 0 auto; font-size:1.375rem; line-height:1.5; font-weight:650; letter-spacing:-.035em; white-space:nowrap; }
.address-list > div { display:grid; grid-template-columns:minmax(5rem,auto) minmax(0,1fr); gap:.75rem; align-items:baseline; }
.address-list dt { font-size:var(--data-label-size); color:var(--text-secondary); }.address-list dd { font-size:var(--font-sm); font-weight:500; text-align:right; overflow-wrap:anywhere; }
.traffic-card { min-height:19rem; }.traffic-heading { display:flex; align-items:center; justify-content:space-between; gap:1rem; flex-wrap:wrap; }
.traffic-readings { display:flex; align-items:center; gap:1.5rem; flex-wrap:wrap; }.traffic-reading { display:flex; align-items:baseline; gap:.3rem; white-space:nowrap; }
.traffic-reading > .app-icon { align-self:center; color:var(--accent-text); }.traffic-reading--up > .app-icon { color:var(--upload); }
.traffic-reading strong { min-width:0; text-align:right; font-size:1.375rem; font-weight:600; letter-spacing:-.02em; }.rate-unit { color:var(--text-secondary); font-size:var(--data-unit-size); }
.traffic-canvas { position:relative; flex:1; min-height:10rem; margin-top:1.5rem; }.traffic-canvas :deep(.traffic-plot) { position:absolute; inset:0; }
@container overview (max-width:44rem) { .overview-details { grid-template-columns:repeat(8,minmax(0,1fr)); }.network-card { grid-column:1/-1; }.resource-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@container overview (max-width:20rem) { .resource-grid { gap:.75rem; }.resource-card { padding:1rem .5rem 1.5rem; }.resource-heading { flex-wrap:wrap; gap:.25rem; }.resource-reading { font-size:1.5rem; } }
@container overview (max-width:13rem) { .resource-grid { grid-template-columns:minmax(0,1fr); } }
.resource-reading { display:block; margin-top:.5rem; font-size:clamp(1.15rem,2vw,1.65rem); overflow-wrap:anywhere; }
.address-list { display:grid; gap:.6rem; padding-block:1rem; }
.traffic-readings { margin-top:1.5rem; }
.link-controls { display:flex; gap:.5rem; flex-wrap:wrap; margin-top:auto; }
@media(max-width:60rem) {
  .resource-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }
  .network-card { grid-column:1/-1; }
}
</style>
