import type { MetricsSnapshot } from '../data/metrics'
import { rows, number, type Fields } from './core'
import type { Observation } from './live'

export const boardId = 'cyber,rg500l-eu-aa'
export const ratCode = (raw: unknown) => ({'7':4, '11':18, '13':19} as Record<string, number>)[String(raw)]
const valid = (value: unknown, unit = '') => value == null ? undefined : {status:'valid', value, unit}
export function cellularMetrics(radio: Observation | null, registration: Observation | null): MetricsSnapshot | null {
  const source = radio ?? registration
  if (!source) return null
  const detail = radio?.data ?? {}, status = registration?.data ?? {}
  const snapshot: MetricsSnapshot = { schema_version: 1, boot_id: source.boot, radio_epoch: source.generation ?? '',
    radio_tech: ratCode(status.rat) ?? 0, topics: {} }
  function topic(name: string, data: Fields, observation = radio) {
    if (observation && observation.boot === source!.boot && observation.generation === source!.generation)
      snapshot.topics['cellular.' + name] = { status: 'partial', radio_epoch: snapshot.radio_epoch,
        expires_in_ms: observation.ttl, observed_at_ms: observation.stamp, data }
  }
  function measurement(raw: Fields, index: number) {
    const out: Fields = {rat:String(raw.rat).toLowerCase(), index,
      role:raw.role === 'serving' || raw.role === 'PCC' ? 'primary' : raw.role === 'SCC' ? 'secondary' : raw.role}
    for (const key of ['pci','arfcn','band','rsrp','rsrq','sinr','rssi']) {
      out[key] = valid(number(raw[key]), key === 'rsrp' || key === 'rssi' ? 'dBm' : key === 'sinr' || key === 'rsrq' ? 'dB' : '')
    }
    return out
  }
  const cells = rows(detail.cells).map(measurement), carriers = rows(detail.carriers).map(measurement)
  const primary = carriers.filter(c => c.role === 'primary'), secondary = carriers.filter(c => c.role === 'secondary')
  for (const carrier of carriers) carrier.cell = cells.find(c => c.rat === carrier.rat && carrier.pci && c.pci?.value === carrier.pci.value && carrier.arfcn && c.arfcn?.value === carrier.arfcn.value)
  topic('radio.cells', {cells})
  topic('radio.carriers', {primary,secondary})
  const signals: Fields = {}, bands: Fields = {}
  for (const cell of cells.filter(c => c.role === 'primary')) {
    signals[cell.rat] = {...cell, snr:cell.sinr}
    bands[cell.rat] = {...cell, [cell.rat === 'nr' ? 'dl_arfcn' : 'dl_earfcn']:cell.arfcn}
  }
  topic('radio.signal', signals); topic('radio.band', bands)
  topic('radio.presentation', {radio_tech:ratCode(status.rat)}, registration)
  topic('network.operator', {plmn:valid(status.operator || undefined)}, registration)
  return snapshot
}

