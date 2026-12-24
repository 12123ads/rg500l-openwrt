export const historyMetricIds = ['soc_frequency_mhz', 'soc_max', 'nrpa_ntc', 'ltepa_ntc', 'rf_ntc', 'pmic6361_temp', 'infra', 'lte_rsrp', 'lte_rsrq', 'lte_sinr', 'nr_rsrp', 'nr_rsrq', 'nr_sinr'] as const
export type HistoryMetricId = typeof historyMetricIds[number]
export type NetworkMode = 'LTE' | 'NSA' | 'NR'
export type HistoryRange = 3600 | 21600 | 86400 | 604800
export interface HistoryValue { min: number | null; max: number | null; mean: number | null; count: number; expected: number; complete: boolean }
export interface HistoryPoint {
  start_ms: number; end_ms: number; segment: string | null; radio_segment: string | null; samples: number; expected: number
  network_mode: NetworkMode | null
  mode_counts: Record<NetworkMode | 'unknown', number>
  values: Record<HistoryMetricId, HistoryValue>
}
export interface DeviceHistory {
  schema_version: 1; status: 'ok' | 'empty' | 'unavailable'; reason: string | null
  server_time_ms: number; latest_sample_ms: number | null
  sampling: { interval_seconds: 30; retention_days: 0.5 }
  storage: { status: 'ready' | 'unavailable'; reason: string | null }; clock: { trusted: boolean }
  capabilities: { soc_frequency: boolean; temperatures: HistoryMetricId[]; cellular: boolean }
  range: { from_ms: number; to_ms: number; step_ms: number }
  supported: HistoryMetricId[]; points: HistoryPoint[]
}
export interface HistoryMetric { id: HistoryMetricId; label: string; unit: 'MHz' | '°C' | 'dBm' | 'dB'; tone: number; dash?: string }
export const frequencyMetrics: HistoryMetric[] = [{ id: 'soc_frequency_mhz', label: '处理器频率', unit: 'MHz', tone: 0 }]
export const temperatureMetrics: HistoryMetric[] = [
  { id: 'soc_max', label: '处理器温度', unit: '°C', tone: 0 },
  { id: 'nrpa_ntc', label: '5G PA温度', unit: '°C', tone: 1, dash: '7 3' },
  { id: 'ltepa_ntc', label: '4G PA温度', unit: '°C', tone: 2, dash: '3 3' },
  { id: 'rf_ntc', label: '射频IC温度', unit: '°C', tone: 3, dash: '10 3 2 3' },
  { id: 'pmic6361_temp', label: '电源管理芯片温度', unit: '°C', tone: 4, dash: '2 4' },
  { id: 'infra', label: '内存温度', unit: '°C', tone: 5, dash: '10 5' },
]
export function signalMetrics(metric: 'rsrp' | 'rsrq' | 'sinr'): HistoryMetric[] {
  return [
    { id: `lte_${metric}`, label: 'LTE / NSA 锚点', unit: metric === 'rsrp' ? 'dBm' : 'dB', tone: 0 },
    { id: `nr_${metric}`, label: 'NR', unit: metric === 'rsrp' ? 'dBm' : 'dB', tone: 1, dash: '6 3' },
  ]
}
function object(value: unknown): Record<string, unknown> { if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('历史记录数据无效'); return value as Record<string, unknown> }
function finite(value: unknown): number { if (typeof value !== 'number' || !Number.isFinite(value)) throw new Error('历史记录数据无效'); return value }
function integer(value: unknown, min = 0): number { const result = finite(value); if (!Number.isSafeInteger(result) || result < min) throw new Error('历史记录数据无效'); return result }
function nullableNumber(value: unknown): number | null { return value === null ? null : finite(value) }
function nullableString(value: unknown): string | null { if (value === null) return null; if (typeof value !== 'string' || value.length > 128) throw new Error('历史记录数据无效'); return value }
function boolean(value: unknown): boolean { if (typeof value !== 'boolean') throw new Error('历史记录数据无效'); return value }
const modes = ['LTE', 'NSA', 'NR'] as const
const cellularMetric = (id: HistoryMetricId) => id.startsWith('lte_') || id.startsWith('nr_')
/** Treat missing or inconsistent data as unavailable, never as a measured zero. */
export function decodeHistory(raw: unknown): DeviceHistory {
  const data = object(raw), range = object(data.range), sampling = object(data.sampling), storage = object(data.storage), clock = object(data.clock), capabilities = object(data.capabilities)
  if (data.schema_version !== 1 || !['ok', 'empty', 'unavailable'].includes(String(data.status)) || !['ready', 'unavailable'].includes(String(storage.status)) || sampling.interval_seconds !== 30 || sampling.retention_days !== 0.5) throw new Error('历史记录数据无效')
  const from = integer(range.from_ms), to = integer(range.to_ms), step = integer(range.step_ms, 30000)
  if (to < from || to - from > 604800000 || step % 30000 || step > 604800000 || !Array.isArray(data.points) || data.points.length > 720 || !Array.isArray(data.supported)) throw new Error('历史记录数据无效')
  if (!Array.isArray(capabilities.temperatures) || capabilities.temperatures.some(id => !temperatureMetrics.some(metric => metric.id === id))) throw new Error('历史记录数据无效')
  let previousEnd = from
  const points = data.points.map((rawPoint): HistoryPoint => {
    const point = object(rawPoint), values = object(point.values), counts = object(point.mode_counts)
    const start = integer(point.start_ms), end = integer(point.end_ms), expected = integer(point.expected, 1), samples = integer(point.samples)
    if (start < previousEnd || start < from || end <= start || end > to || end - start > step || samples > expected || expected > 20160) throw new Error('历史记录数据无效')
    previousEnd = end
    const segment = nullableString(point.segment), radio_segment = nullableString(point.radio_segment), network = point.network_mode
    if (network !== null && !modes.includes(network as NetworkMode)) throw new Error('历史记录数据无效')
    const parsed = Object.fromEntries(historyMetricIds.map(id => {
      const v = object(values[id]), min = nullableNumber(v.min), max = nullableNumber(v.max), mean = nullableNumber(v.mean), count = integer(v.count)
      const complete = boolean(v.complete)
      if (integer(v.expected) !== expected || count > samples || (count === 0 ? min !== null || max !== null || mean !== null : min === null || max === null || mean === null || Math.max(Math.abs(min), Math.abs(max), Math.abs(mean)) > 1000000 || min > max || mean < min - 1e-7 || mean > max + 1e-7) || (complete && (count !== expected || !segment || (cellularMetric(id) && !radio_segment)))) throw new Error('历史记录数据无效')
      return [id, { min, max, mean, count, expected, complete }]
    })) as Record<HistoryMetricId, HistoryValue>
    const mode_counts = Object.fromEntries([...modes, 'unknown'].map(mode => [mode, integer(counts[mode])])) as HistoryPoint['mode_counts']
    if (Object.values(mode_counts).reduce((a, b) => a + b, 0) !== expected || (network && (!segment || samples !== expected || mode_counts[network as NetworkMode] !== expected))) throw new Error('历史记录数据无效')
    return { start_ms: start, end_ms: end, segment, radio_segment, samples, expected, network_mode: network as NetworkMode | null, mode_counts, values: parsed }
  })
  return {
    schema_version: 1, status: data.status as DeviceHistory['status'], reason: nullableString(data.reason), server_time_ms: integer(data.server_time_ms), latest_sample_ms: data.latest_sample_ms === null ? null : integer(data.latest_sample_ms),
    sampling: { interval_seconds: 30, retention_days: 0.5 }, storage: { status: storage.status as 'ready' | 'unavailable', reason: nullableString(storage.reason) }, clock: { trusted: boolean(clock.trusted) },
    capabilities: { soc_frequency: boolean(capabilities.soc_frequency), temperatures: [...new Set(capabilities.temperatures)] as HistoryMetricId[], cellular: boolean(capabilities.cellular) },
    range: { from_ms: from, to_ms: to, step_ms: step }, supported: historyMetricIds.filter(id => (data.supported as unknown[]).includes(id)), points,
  }
}
export interface ChartBounds { min: number; max: number; ticks: number[] }
export function chartBounds(points: HistoryPoint[], ids: HistoryMetricId[], unit: HistoryMetric['unit']): ChartBounds {
  const extrema = (completeOnly: boolean) => points.flatMap(point => ids.flatMap(id => point.values[id].count > 0 && (!completeOnly || point.values[id].complete) && point.values[id].min !== null ? [point.values[id].min!, point.values[id].max!] : []))
  let values = extrema(true)
  if (!values.length) values = extrema(false)
  if (!values.length) return { min: 0, max: 1, ticks: [] }
  const low = Math.min(...values), high = Math.max(...values), extent = Math.max(high - low, unit === 'MHz' ? 200 : 5)
  const rough = extent / 3, magnitude = 10 ** Math.floor(Math.log10(rough)), normalized = rough / magnitude
  const step = (normalized <= 1 ? 1 : normalized <= 2 ? 2 : normalized <= 5 ? 5 : 10) * magnitude
  const min = Math.floor((low - extent * .08) / step) * step, max = Math.ceil((high + extent * .08) / step) * step
  const ticks = Array.from({ length: Math.min(9, Math.round((max - min) / step) + 1) }, (_, i) => min + step * i)
  return { min, max, ticks }
}
export interface ChartGeometry { width: number; height: number; left: number; right: number; top: number; bottom: number }
export function chartX(time: number, range: DeviceHistory['range'], box: ChartGeometry): number { return box.left + (time - range.from_ms) / Math.max(1, range.to_ms - range.from_ms) * (box.width - box.left - box.right) }
export function chartY(value: number, bounds: ChartBounds, box: ChartGeometry): number { return box.height - box.bottom - (value - bounds.min) / Math.max(1e-9, bounds.max - bounds.min) * (box.height - box.top - box.bottom) }
export function metricSegments(points: HistoryPoint[], id: HistoryMetricId): HistoryPoint[][] {
  const groups: HistoryPoint[][] = []
  const segment = (point: HistoryPoint) => cellularMetric(id) ? point.radio_segment : point.segment
  let previous: HistoryPoint | undefined
  for (const point of points) {
    if (!point.values[id].complete || point.values[id].mean === null || !segment(point)) { previous = undefined; continue }
    if (!previous || previous.end_ms !== point.start_ms || segment(previous) !== segment(point)) groups.push([])
    groups[groups.length - 1]!.push(point); previous = point
  }
  return groups
}
export function metricPaths(points: HistoryPoint[], id: HistoryMetricId, range: DeviceHistory['range'], bounds: ChartBounds, box: ChartGeometry) {
  const xy = (point: HistoryPoint, value: number) => `${chartX((point.start_ms + point.end_ms) / 2, range, box).toFixed(2)},${chartY(value, bounds, box).toFixed(2)}`
  return metricSegments(points, id).map(group => ({
    line: group.map((point, i) => `${i ? 'L' : 'M'}${xy(point, point.values[id].mean!)}`).join(' '),
    envelope: group.length > 1 ? 'M' + group.map(point => xy(point, point.values[id].max!)).join(' L') + ' L' + [...group].reverse().map(point => xy(point, point.values[id].min!)).join(' L') + ' Z' : '',
    single: group.length === 1 ? { x: chartX((group[0]!.start_ms + group[0]!.end_ms) / 2, range, box), y: chartY(group[0]!.values[id].mean!, bounds, box) } : null,
  }))
}
export function nearestHistoryPoint(points: HistoryPoint[], time: number): number {
  if (!points.length) return -1
  let low = 0, high = points.length - 1
  while (low < high) { const middle = Math.floor((low + high) / 2); if (points[middle]!.end_ms <= time) low = middle + 1; else high = middle }
  return low
}
