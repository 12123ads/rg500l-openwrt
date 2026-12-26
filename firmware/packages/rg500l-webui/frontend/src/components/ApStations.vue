<script setup lang="ts">
import { computed } from 'vue'
import { formatDate, t } from '../i18n'
import type { ApView } from '../data/apWifi'
import SettingsGroup from './SettingsGroup.vue'
const props = defineProps<{ view: ApView; iface: string }>()
const rows = computed(() => props.view.stations[props.iface] || [])
const reportTime = computed(() => props.view.updated && formatDate(props.view.updated * 1000, { hour: '2-digit', minute: '2-digit', second: '2-digit' }))
const rate = (kbps: number | null) => kbps == null ? '—' : (kbps / 1000).toFixed(1)
</script>
<template>
  <SettingsGroup class="ap-stations" :title="t('{count} 台关联设备', { count: rows.length })">
    <p v-if="!view.reported || view.stale" class="ap-note" role="status">{{ !view.address ? t('尚未设置 AP 上报地址') : !view.reported ? t('等待 AP 首次上报') : t('AP 数据已过期，以下为上次记录') }}
      <span v-if="view.reported && reportTime"> · {{ t('上次上报') }} {{ reportTime }}</span>
    </p>
    <p v-else-if="!rows.length" class="ap-note">{{ t('当前没有关联设备') }}</p>
    <ul v-if="rows.length">
      <li v-for="s in rows" :key="s.mac" class="settings-row">
        <div class="ap-client"><strong>{{ s.name || s.mac }}</strong><span v-if="s.name">{{ s.mac }}</span>
          <span v-for="ip in s.addresses" :key="ip">{{ ip }}</span></div>
        <div class="ap-metrics">
          <span v-if="s.signal != null">{{ s.signal }} dBm</span>
          <span v-if="s.rx_kbps != null || s.tx_kbps != null">{{ t('AP 收/发') }} {{ rate(s.rx_kbps) }} / {{ rate(s.tx_kbps) }} Mbps</span>
          <span v-if="s.connected_seconds != null">{{ t('连接时长') }} {{ t('{count} 分钟', { count: Math.floor(s.connected_seconds / 60) }) }}</span>
        </div>
      </li>
    </ul>
  </SettingsGroup>
</template>
<style scoped>
.ap-stations { margin-block-start:var(--layout-gap, 1rem); }
.ap-stations ul { margin:0; padding:0; list-style:none; }
.ap-client, .ap-metrics { display:grid; gap:.2rem; min-width:0; overflow-wrap:anywhere; }
.ap-client strong { color:var(--text); font-size:var(--font-md); font-weight:600; }
.ap-client, .ap-metrics, .ap-note { color:var(--text-secondary); font-size:var(--font-sm); line-height:1.5; }
.ap-metrics { text-align:end; font-variant-numeric:tabular-nums; }
@container settings (max-width:34rem) { .ap-metrics { text-align:start; } }
</style>
