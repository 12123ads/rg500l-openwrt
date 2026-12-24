import { computed, ref, shallowRef } from 'vue'
import { present } from '../data/overview'
import { displayIPv6 } from '../data/ipv6'
import type { QuotaSummary } from '../data/quota'
import { native, number, rows, type Fields } from '../native/core'
import { useLiveSource } from '../native/live'
import { useVisibleRead } from '../native/visible'
import { ratCode } from '../native/telemetry'
import { quotaData, readQuota } from '../native/quota'

export function useOverview() {
  const host = useLiveSource('host'), radio = useLiveSource('radio')
  const quota = shallowRef<QuotaSummary | null>(null)
  useVisibleRead(signal => Promise.all([native('rgstats', 'status', {}, signal), readQuota(signal)]),
    ([stats, q]) => { quota.value = quotaData(q, stats) }, () => { quota.value = null }, 30000)
  const qosVisible = ref(false)
  const view = computed(() => {
    const out = present(null), system = host.sample.value, cell = radio.sample.value
    const link = system?.data.link as Fields | undefined
    const registration = host.registration.value?.data
    const rf = cell && (!system || system.boot === cell.boot && system.generation === cell.generation) ? cell.data : {}
    const serving = rows(rf.cells).find(c => c.role === 'serving'), carriers = rows(rf.carriers)
    out.system = { ...system?.data.system, ...system?.data.resources }
    out.operator = registration?.operator || '—'
    out.bands = carriers.filter(c => number(c.band) !== null).map(c => (c.rat === 'LTE' ? 'B' : 'n') + c.band).join(' + ') || '—'
    const rat = ratCode(registration?.rat)
    out.rat = rat === 18 || rat === 19 ? '5G' : rat === 4 ? '4G' : '—'
    out.nsa = rat === 19; out.nr = rat === 18 || rat === 19
    out.signal = ['sinr', 'rsrq', 'rssi', 'rsrp'].map(key => number(serving?.[key]))
    out.configured = carriers.some(c => c.role === 'SCC'); out.aggregationKnown = Array.isArray(rf.carriers)
    out.ipv4 = link?.ipv4 || '—'; out.ipv6 = displayIPv6(link?.ipv6)
    out.down = number(link?.down); out.up = number(link?.up)
    out.uplink = link?.device ? '蜂窝上行' : '未连接'
    out.trafficInterface = link?.device ? link.device + ':' + link.ifindex : ''
    out.trafficBoot = system ? system.boot + ':' + (system.generation ?? '') : ''
    out.identity = out.trafficBoot + ':' + out.trafficInterface
    out.sample = { time: system?.stamp ?? 0, down: out.down, up: out.up, key: out.identity + ':' + system?.stamp }
    out.quota = quota.value
    return out
  })
  return { view, qosVisible }
}
