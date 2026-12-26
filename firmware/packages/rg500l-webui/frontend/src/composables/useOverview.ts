import { computed, shallowRef } from 'vue'
import { present } from '../data/overview'
import { operatorDisplay, operatorServing, type OperatorSource } from '../data/operator'
import { sameEpoch, wanQos, type ContextData } from '../data/liveQos'
import { displayIPv6 } from '../data/ipv6'
import type { QuotaSummary } from '../data/quota'
import { native, number, rows, type Fields } from '../native/core'
import { useLiveSource, type Observation } from '../native/live'
import { useVisibleRead } from '../native/visible'
import { carrierActive, ratCode } from '../native/telemetry'
import { quotaData, readQuota } from '../native/quota'

export function useOverview() {
  // The overview dispatches only the groups it consumes. Metrics keep the full
  // radio view by omitting this parameter.
  const host = useLiveSource('host'), radio = useLiveSource('radio', 'overview')
  const quota = shallowRef<QuotaSummary | null>(null)
  // Plan and history settle independently; either read may fail without
  // erasing usage already proven by the other.
  useVisibleRead(signal => Promise.allSettled([
    native('rgstats', 'status', { summary: true }, signal), readQuota(signal),
  ]), ([status, plan]) => {
    quota.value = quotaData(plan.status === 'fulfilled' ? plan.value : null,
      status.status === 'fulfilled' ? status.value : null)
  }, () => { quota.value = null }, 30000)
  const view = computed(() => {
    // The link's own uptime dates this connection; a redial resets it.
    const out = { ...present(null), trafficUptime: null as number | null }, system = host.sample.value, cell = radio.sample.value
    const reference = system ?? cell
    const link = system?.data.link as Fields | undefined
    const registrationObs = host.registration.value
    const registration = registrationObs && sameEpoch(reference, registrationObs) ? registrationObs.data : undefined
    const rf = cell && sameEpoch(reference, cell) ? cell.data : {}
    const cells = rows(rf.cells), carriers = rows(rf.carriers)
    const extras = radio.extras.value
    const extraObservation = (name: string) => {
      const observation = extras[name]
      return observation && sameEpoch(reference, observation) ? observation : undefined
    }
    // Overview values are current only. A slow observation past fresh_ms stays
    // available on the metrics page with its own marker, never as real time.
    const extraData = (name: string) => {
      const observation = extraObservation(name)
      return observation && observation.recent !== true ? observation.data as Fields : undefined
    }
    const extraReg = extraData('network.registration')
    const rat = ratCode(registration?.rat) ?? number(extraReg?.radio_tech)
    const ratKey = rat === 4 ? 'lte' : rat === 18 || rat === 19 ? 'nr' : ''
    const extraBand = extraData('radio.band')
    const extraSignal = extraData('radio.signal')
    const serving = cells.find(c => c.role === 'serving' && (!ratKey || String(c.rat).toLowerCase() === ratKey))
      ?? cells.find(c => c.role === 'primary' && (!ratKey || String(c.rat).toLowerCase() === ratKey))
      ?? (ratKey ? undefined : cells.find(c => c.role === 'serving'))
    out.system = { ...system?.data.system, ...system?.data.resources }
    // The serving operator is the current registration. A verified name for
    // the same PLMN may outlive its sample; a recent registration may not.
    const source = (observation: Observation | undefined, name: unknown): OperatorSource => ({
      name, plmn: observation?.data.plmn, mcc: observation?.data.mcc, mnc: observation?.data.mnc,
      generation: observation?.generation ?? null, stamp: observation?.stamp,
    })
    const extraRegObservation = extraObservation('network.registration')
    const freshRegistration = registrationObs && sameEpoch(reference, registrationObs) ? registrationObs : undefined
    const freshExtras = [
      freshRegistration && source(freshRegistration, freshRegistration.data.operator),
      extraRegObservation && extraRegObservation.recent !== true && source(extraRegObservation, extraRegObservation.data.display_name),
    ].filter((item): item is OperatorSource => !!item).sort((a, b) => (b.stamp ?? 0) - (a.stamp ?? 0))
    const nameSources = [
      extraRegObservation && source(extraRegObservation, extraRegObservation.data.display_name),
      freshRegistration && source(freshRegistration, freshRegistration.data.operator),
    ].filter((item): item is OperatorSource => !!item).sort((a, b) => (b.stamp ?? 0) - (a.stamp ?? 0))
    out.operator = operatorDisplay(operatorServing(freshExtras), ...nameSources)
    const bands = carriers.filter(c => number(c.band) !== null).map(c => (String(c.rat).toUpperCase() === 'LTE' ? 'B' : 'n') + c.band)
    const servingBand = number(serving?.band)
    if (!bands.length && servingBand !== null) bands.push((String(serving?.rat).toUpperCase() === 'LTE' ? 'B' : 'n') + servingBand)
    const bandGroup = ratKey ? extraBand?.[ratKey] as Fields | undefined : undefined
    const extraBandValue = number(bandGroup?.band)
    if (!bands.length && extraBandValue !== null) bands.push(`${ratKey === 'nr' ? 'n' : 'B'}${extraBandValue}`)
    out.bands = bands.join(' + ') || '—'
    out.rat = rat === 18 || rat === 19 ? '5G' : rat === 4 ? '4G' : '—'
    out.nsa = rat === 19; out.nr = rat === 18 || rat === 19
    const fallback = rf.signal && typeof rf.signal === 'object' ? rf.signal as Fields : undefined
    const fallbackRat = String(fallback?.rat ?? '').toUpperCase()
    const fallbackMatches = fallbackRat === 'NR' ? ratKey === 'nr' : fallbackRat === 'LTE' ? ratKey === 'lte' : !ratKey
    // One RAT owns the four values. The RAT-wide slow sample fills only this
    // RAT; an LTE-serving cell never contributes beside an NR group.
    const signalGroup = ratKey ? extraSignal?.[ratKey] as Fields | undefined : undefined
    const extraValues = ['sinr', 'rsrq', 'rssi', 'rsrp'].map(key => number(signalGroup?.[key === 'sinr' ? 'snr' : key]) ?? number(signalGroup?.[key]))
    const base = serving
      ? ['sinr', 'rsrq', 'rssi', 'rsrp'].map(key => number(serving[key]))
      : fallback && fallbackMatches
        ? ['sinr', 'rsrq', 'rssi', 'rsrp'].map(key => number(fallback[key]))
        : ['sinr', 'rsrq', 'rssi', 'rsrp'].map(() => null)
    out.signal = base.map((value, index) => value ?? extraValues[index])
    const secondary = carriers.filter(c => String(c.role).toUpperCase() === 'SCC' || c.role === 'secondary')
    const secondaryStates = secondary.map(carrier => {
      const configured = typeof carrier.configured === 'boolean' ? carrier.configured : carrierActive(carrier.state) !== null
      const active = configured ? (typeof carrier.active === 'boolean' ? carrier.active : carrierActive(carrier.state)) : null
      return { configured, active }
    })
    out.configured = secondaryStates.some(state => state.configured)
    out.active = secondaryStates.some(state => state.configured && state.active === true)
    out.aggregationKnown = Array.isArray(rf.carriers)
    out.aggregationActiveKnown = secondaryStates.length > 0 && secondaryStates.every(state => !state.configured || state.active !== null)
    out.ipv4 = link?.ipv4 || '—'; out.ipv6 = displayIPv6(link?.ipv6)
    const ctx = radio.context.value
    // The collector publishes wan only for an authorized, same-generation
    // session; its absence keeps the overview QoS row hidden.
    const qos = wanQos(ctx ? { boot: ctx.boot, generation: ctx.generation, data: ctx.data as ContextData } : null, reference, link, rat)
    out.qci = qos.qci
    out.qciLabel = qos.qciLabel
    out.ambrDown = qos.down
    out.ambrUp = qos.up
    out.qosVisible = qos.visible
    out.down = number(link?.down); out.up = number(link?.up)
    out.uplink = link?.device ? '蜂窝上行' : '未连接'
    out.trafficInterface = link?.device ? link.device + ':' + link.ifindex : ''
    out.trafficBoot = system ? system.boot + ':' + (system.generation ?? '') : ''
    out.trafficUptime = number(link?.wan_uptime)
    out.identity = out.trafficBoot + ':' + out.trafficInterface
    out.sample = { time: system?.stamp ?? 0, down: out.down, up: out.up, key: out.identity + ':' + system?.stamp }
    out.quota = quota.value
    return out
  })
  return { view, qosVisible: computed(() => view.value.qosVisible) }
}
