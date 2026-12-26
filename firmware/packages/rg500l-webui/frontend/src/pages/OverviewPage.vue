<script setup lang="ts">
import { t, locale } from '../i18n'
import { computed } from 'vue'
import AppIcon, { type IconName } from '../components/AppIcon.vue'
import TrafficChart from '../components/TrafficChart.vue'
import AnimatedNumber from '../components/AnimatedNumber.vue'
import { useOverview } from '../composables/useOverview'
import CellularUsage from '../components/CellularUsage.vue'
import { display, finite } from '../data/overview'
const { view, qosVisible } = useOverview()
const resources = computed(() => [
  { title: 'CPU 占用率', icon: 'cpu' as IconName, value: view.value.system.cpu_percent, unit: '%', progress: true },
  { title: '内存使用率', icon: 'memory' as IconName, value: view.value.system.memory_percent, unit: '%', progress: true },
  { title: '芯片温度', icon: 'temperature' as IconName, value: view.value.system.temperature_c, unit: '°C', progress: false },
])
const uptime = computed(() => {
  const seconds = finite(view.value.system.uptime_seconds)
  if (seconds === null) return null
  const minutes = Math.floor(seconds / 60), hours = Math.floor(minutes / 60)
  return hours >= 24 ? [[Math.floor(hours / 24), '天'], [hours % 24, '小时']] : [[hours, '小时'], [minutes % 60, '分钟']]
})
</script>
<template>
  <div class="live-overview">
    <section v-memo="[view.system, locale]" class="resource-grid" :aria-label="t('设备资源')">
      <article v-for="item in resources" :key="item.title" class="resource-card">
        <div class="resource-heading"><AppIcon :name="item.icon" :size="16" /><span>{{ t(item.title) }}</span></div>
        <div class="resource-reading"><AnimatedNumber :value="item.value" :decimals="1" fixed /><span>{{ t(item.unit) }}</span></div>
        <div v-if="item.progress" class="resource-progress" aria-hidden="true"><span :style="{ width: `${Math.max(0, Math.min(100, item.value ?? 0))}%` }" /></div>
      </article>
      <article class="resource-card">
        <div class="resource-heading"><AppIcon name="clock" :size="16" /><span>{{ t('运行时间') }}</span></div>
        <div class="resource-reading uptime-reading"><template v-if="uptime"><span v-for="(part, i) in uptime" :key="i" class="uptime-part"><strong>{{ part[0] }}</strong><span>{{ t(part[1]) }}</span></span></template><strong v-else>—</strong></div>
      </article>
    </section>
    <div class="overview-details">
      <section class="network-card" :aria-label="t('蜂窝网络')">
        <header class="network-heading">
          <strong class="operator-name">{{ view.operator }}</strong>
          <div class="network-identity">
            <span class="band-list">{{ view.bands }}</span>
            <span class="rat-label">
              <span class="rat-label__main">{{ view.rat }}</span>
              <sup v-if="view.nsa || view.configured" class="rat-label__details">
                <span v-if="view.nsa" class="nsa-label">NSA</span>
                <span v-if="view.configured" class="ca-mark" :class="{ 'ca-active': view.active }" :aria-label="view.active ? t('载波聚合已激活') : t('载波聚合已配置')">+</span>
              </sup>
            </span>
          </div>
        </header>
        <dl class="signal-grid"><div v-for="(label, i) in ['SINR', 'RSRQ', 'RSSI', 'RSRP']" :key="label"><dt>{{ t(label) }}</dt><dd><AnimatedNumber :value="view.signal[i]" :decimals="1" /></dd></div></dl>
        <dl v-show="qosVisible" class="subscription-grid">
          <div><dt><AppIcon name="download" :size="12" />{{ t('AMBR 下行') }}</dt><dd><AnimatedNumber :value="view.ambrDown" :decimals="2" /><span>Mbps</span></dd></div>
          <div><dt><AppIcon name="upload" :size="12" />{{ t('AMBR 上行') }}</dt><dd><AnimatedNumber :value="view.ambrUp" :decimals="2" /><span>Mbps</span></dd></div>
          <div><dt>{{ t(view.qciLabel) }}</dt><dd>{{ display(view.qci) }}</dd></div>
        </dl>
        <dl class="address-list"><div><dt>IPv4</dt><dd>{{ view.ipv4 }}</dd></div><div><dt>IPv6</dt><dd>{{ view.ipv6 }}</dd></div></dl>
        <CellularUsage :quota="view.quota" />
      </section>
      <section class="network-card traffic-card" :aria-label="t('网络速率')">
        <header class="traffic-heading">

          <div class="traffic-readings">
            <div class="traffic-reading"><AppIcon name="download" :size="20" /><span class="sr-only">{{ t('下行') }}</span><AnimatedNumber :value="view.down" :scale="1000000" :decimals="2" fixed /><span class="rate-unit">Mbps</span></div>
            <div class="traffic-reading traffic-reading--up"><AppIcon name="upload" :size="20" /><span class="sr-only">{{ t('上行') }}</span><AnimatedNumber :value="view.up" :scale="1000000" :decimals="2" fixed /><span class="rate-unit">Mbps</span></div>
          </div>
          <span class="uplink-badge">{{ t(view.uplink) }}</span>
        </header>
        <div class="traffic-canvas"><TrafficChart :down="view.down" :up="view.up" :network="view.trafficInterface" :boot="view.trafficBoot" :uptime="view.trafficUptime" /></div>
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
.resource-reading { display:grid; grid-template-columns:minmax(0,1fr) auto minmax(0,1fr); align-items:baseline; column-gap:.25rem; margin-top:.5rem; line-height:1.4; font-variant-numeric:tabular-nums; }
.resource-reading > strong { grid-column:2; }
.resource-reading > span { grid-column:3; justify-self:start; }
.resource-reading strong { min-width:0; text-align:center; font-size:1.75rem; font-weight:600; font-variant-numeric:tabular-nums; letter-spacing:-.02em; }
.resource-reading span { font-size:var(--data-unit-size); color:var(--text-secondary); }
.resource-progress { position:absolute; left:1.25rem; right:1.25rem; bottom:1rem; height:3px; background:var(--divider); border-radius:2px; overflow:hidden; }
.resource-progress span { display:block; height:100%; background:var(--accent); transition:width .3s ease; }
.uptime-reading { display:flex; justify-content:center; flex-wrap:wrap; gap:.5rem; }.uptime-part { display:inline-flex; align-items:baseline; gap:.2rem; }.uptime-part strong { color:var(--text); }
.overview-details { display:grid; grid-template-columns:repeat(12,minmax(0,1fr)); gap:var(--layout-gap); align-items:stretch; }
.network-card { grid-column:span 6; padding:var(--card-inset); display:flex; flex-direction:column; container:network / inline-size; }
.network-heading { display:flex; align-items:baseline; flex-wrap:wrap; gap:.5rem 1rem; }
.operator-name { flex:1 1 6em; min-width:0; font-size:1.25rem; line-height:1.5; font-weight:600; overflow-wrap:anywhere; }
.network-identity { display:flex; align-items:baseline; justify-content:flex-end; flex-wrap:wrap; min-width:0; max-width:100%; margin-left:auto; gap:.4rem .75rem; text-align:right; }
.band-list { min-width:0; overflow-wrap:anywhere; color:var(--text-secondary); font-size:var(--data-label-size); line-height:1.6; }
.rat-label { display:inline-flex; align-items:flex-start; flex:0 0 auto; font-size:1.375rem; line-height:1.5; font-weight:650; letter-spacing:-.035em; white-space:nowrap; }
.rat-label__main { display:block; }.rat-label__details { display:inline-flex; align-items:flex-start; gap:.2em; margin:.06em 0 0 .22em; font-size:var(--data-unit-size); line-height:1.1; letter-spacing:0; color:var(--text-secondary); }
.ca-mark { color:var(--text-tertiary); font-size:1.25em; line-height:.88; }.ca-mark.ca-active { color:var(--accent-text); }
.signal-grid { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:.75rem; padding:1.5rem 0; text-align:center; }
.signal-grid > div,.subscription-grid > div { min-width:0; }
.signal-grid dt,.subscription-grid dt { font-size:var(--data-label-size); color:var(--text-secondary); }
.signal-grid dd { font-size:1.25rem; font-weight:600; margin-top:.25rem; }
.subscription-grid { display:grid; grid-template-columns:1fr 1fr .5fr; gap:1rem; padding:1rem 0; border-top:1px solid var(--divider); text-align:center; }
.subscription-grid dt { display:flex; align-items:center; justify-content:center; gap:.3rem; }
.subscription-grid dd { font-size:var(--data-value-size); font-weight:600; margin-top:.25rem; }.subscription-grid dd span { margin-left:.25rem; font-size:var(--data-unit-size); font-weight:400; color:var(--text-secondary); }
.address-list { margin-top:auto; padding-top:1rem; border-top:1px solid var(--divider); display:grid; gap:.625rem; }
.address-list > div { display:grid; grid-template-columns:3rem minmax(0,1fr); gap:.75rem; align-items:baseline; }
.address-list dt { font-size:var(--data-label-size); color:var(--text-secondary); }.address-list dd { font-size:var(--font-sm); font-weight:500; text-align:right; overflow-wrap:anywhere; }
.traffic-card { min-height:19rem; }.traffic-heading { display:flex; align-items:center; justify-content:space-between; gap:1rem; flex-wrap:wrap; }
.traffic-readings { display:flex; align-items:center; gap:1.5rem; flex-wrap:wrap; }.traffic-reading { display:flex; align-items:baseline; gap:.3rem; white-space:nowrap; }
.traffic-reading > .app-icon { align-self:center; color:var(--accent-text); }.traffic-reading--up > .app-icon { color:var(--upload); }
.traffic-reading strong { min-width:0; text-align:right; font-size:1.375rem; font-weight:600; letter-spacing:-.02em; }.rate-unit { color:var(--text-secondary); font-size:var(--data-unit-size); }
.uplink-badge { color:var(--text-secondary); background:var(--surface-subtle); padding:.25rem .5rem; border-radius:.375rem; font-size:var(--font-xs); white-space:nowrap; }
.traffic-canvas { position:relative; flex:1; min-height:10rem; margin-top:1.5rem; }.traffic-canvas :deep(.traffic-plot) { position:absolute; inset:0; }
@container overview (max-width:44rem) { .overview-details { grid-template-columns:repeat(8,minmax(0,1fr)); }.network-card { grid-column:1/-1; }.resource-grid { grid-template-columns:repeat(2,minmax(0,1fr)); } }
@container overview (max-width:20rem) { .resource-grid { gap:.75rem; }.resource-card { padding:1rem .5rem 1.5rem; }.resource-heading { flex-wrap:wrap; gap:.25rem; }.resource-reading strong { font-size:1.5rem; } }
@container overview (max-width:13rem) { .resource-grid { grid-template-columns:minmax(0,1fr); } }
@container network (max-width:18rem) { .signal-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }.subscription-grid { grid-template-columns:repeat(2,minmax(0,1fr)); }.subscription-grid > div:last-child:nth-child(odd) { grid-column:1/-1; }.traffic-readings { gap:.75rem; } }
@container network (max-width:12rem) { .signal-grid,.subscription-grid { grid-template-columns:minmax(0,1fr); }.subscription-grid dd { display:flex; flex-wrap:wrap; align-items:baseline; justify-content:center; gap:.25rem; } .traffic-reading { flex-wrap:wrap; white-space:normal; }.address-list > div { grid-template-columns:minmax(0,1fr); gap:.25rem; } }
</style>
