<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import StatusCard from '../components/StatusCard.vue'
import { formatDate, t } from '../i18n'
import { call } from '../rpc'

interface Station {
  mac: string
  signal: number | null
  rx_kbps: number | null
  tx_kbps: number | null
  connected_seconds: number | null
}
interface Radio { device: string; ssid: string; channel: number; frequency: number; stations: Station[] }
interface Report { available: boolean; address: string; stale: boolean; updated_at?: number; radios?: Radio[] }
interface Hint { name?: string; ipaddrs?: string[]; ip6addrs?: string[] }

const report = ref<Report>()
const hints = ref<Record<string, Hint>>({})
const failed = ref(false)
let pending: AbortController | undefined
let timer: ReturnType<typeof setInterval> | undefined

async function refresh() {
  if (document.hidden || pending) return
  const abort = new AbortController()
  pending = abort
  const timeout = setTimeout(() => abort.abort(), 8000)
  try {
    const [next, names] = await Promise.all([
      call<Report>('luci.apstatus', 'get_status', {}, abort.signal),
      call<Record<string, Hint>>('luci-rpc', 'getHostHints', {}, abort.signal).catch(() => ({})),
    ])
    if (pending !== abort) return
    report.value = next
    hints.value = Object.fromEntries(Object.entries(names).map(([mac, hint]) => [mac.toUpperCase(), hint]))
    failed.value = false
  } catch {
    if (pending === abort) failed.value = true
  } finally {
    clearTimeout(timeout)
    if (pending === abort) pending = undefined
  }
}
onMounted(() => {
  void refresh()
  timer = setInterval(refresh, 15000)
  document.addEventListener('visibilitychange', refresh)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', refresh)
  pending?.abort()
  pending = undefined
})
const status = computed(() => {
  if (failed.value) return t('读取 AP 状态失败')
  if (!report.value) return t('正在读取…')
  if (!report.value.address) return t('尚未设置 AP 上报地址')
  if (!report.value.available) return t('等待 AP 首次上报')
  return t(report.value.stale ? 'AP 数据已过期，以下为上次记录' : 'AP 上报正常')
})
function addresses(mac: string) {
  const hint = hints.value[mac]
  return [...(hint?.ipaddrs || []), ...(hint?.ip6addrs || [])].join(' · ')
}
function rate(kbps: number | null) {
  return kbps == null ? '—' : (kbps / 1000).toFixed(1) + ' Mbps'
}
</script>

<template>
  <div class="ap-page">
    <StatusCard title="AP 无线客户端" icon="wifi">
      <p class="ap-summary" role="status">{{ status }}</p>
      <p v-if="report?.address" class="ap-meta">
        {{ report.address }}
        <template v-if="report.updated_at"> · {{ t('上次上报') }} {{ formatDate(report.updated_at * 1000, { hour: '2-digit', minute: '2-digit', second: '2-digit', month: 'short', day: 'numeric' }) }}</template>
      </p>
      <p v-if="report?.available && !report.radios?.length">{{ t('AP 未报告无线接口') }}</p>
      <section v-for="radio in report?.radios" :key="radio.device" class="ap-radio">
        <h3>{{ radio.ssid || radio.device }}</h3>
        <p class="ap-meta">{{ radio.frequency }} MHz · {{ t('信道 {channel}', { channel: radio.channel }) }} · {{ t('{count} 台关联设备', { count: radio.stations.length }) }}</p>
        <p v-if="!radio.stations.length">{{ t('没有关联的无线客户端') }}</p>
        <ul v-else>
          <li v-for="station in radio.stations" :key="station.mac">
            <div class="ap-device">
              <strong>{{ hints[station.mac]?.name || station.mac }}</strong>
              <span v-if="hints[station.mac]?.name">{{ station.mac }}</span>
              <span v-if="addresses(station.mac)">{{ addresses(station.mac) }}</span>
            </div>
            <dl>
              <div><dt>{{ t('信号') }}</dt><dd>{{ station.signal == null ? '—' : station.signal + ' dBm' }}</dd></div>
              <div><dt>{{ t('AP 接收 / 发送协商速率') }}</dt><dd>{{ rate(station.rx_kbps) }} / {{ rate(station.tx_kbps) }}</dd></div>
              <div><dt>{{ t('连接时长') }}</dt><dd>{{ station.connected_seconds == null ? '—' : t('{count} 分钟', { count: Math.floor(station.connected_seconds / 60) }) }}</dd></div>
            </dl>
          </li>
        </ul>
      </section>
    </StatusCard>
  </div>
</template>

<style scoped>
.ap-page { width: 100%; max-width: 64rem; margin-inline: auto; }
.ap-summary, .ap-radio h3 { margin: 0; }
.ap-meta, .ap-device span, dt { color: var(--text-secondary); font-size: .875rem; }
.ap-radio { border-top: 1px solid var(--divider); padding-top: 1rem; margin-top: 1rem; }
.ap-radio h3, .ap-device { overflow-wrap: anywhere; }
ul { list-style: none; padding: 0; margin: 0; }
li, dl { display: flex; flex-wrap: wrap; align-items: baseline; gap: .75rem 1.5rem; }
li { border-top: 1px solid var(--divider); padding-block: .8rem; justify-content: space-between; }
.ap-device { display: grid; gap: .2rem; min-width: 0; }
dl, dd { margin: 0; }
dd { margin-top: .25rem; font-variant-numeric: tabular-nums; }
</style>
