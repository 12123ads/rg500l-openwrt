export interface WanBinding { cid?: unknown; device?: unknown; ifindex?: unknown; wan_start_s?: unknown }
export interface QosFlow { cid?: unknown; qci?: unknown; five_qi?: unknown; ambr_downlink_mbps?: unknown; ambr_uplink_mbps?: unknown }
export interface ContextData { wan?: WanBinding; qos?: QosFlow[] }
interface LinkLike { device?: unknown; ifindex?: unknown; observed_at_ms?: unknown; wan_uptime?: unknown }
interface Epoch { boot: string; generation: string | null }
export interface WanQos {
  qci: number | null
  qciLabel: 'QCI' | '5QI'
  down: number | null
  up: number | null
  visible: boolean
}
const number = (value: unknown): number | null => {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  return typeof value === 'string' && /^-?[0-9]+(?:\.[0-9]+)?$/.test(value) && Number.isFinite(Number(value)) ? Number(value) : null
}
const empty = (): WanQos => ({ qci: null, qciLabel: 'QCI', down: null, up: null, visible: false })
export function sameEpoch(reference: Epoch | null, candidate: Epoch | null): boolean {
  return !!reference && !!candidate && reference.boot === candidate.boot && reference.generation === candidate.generation
}

// Overview QoS is shown only when the collector confirms the CID belongs to
// the same WAN session. A flow list alone is not a WAN binding.
export function wanQos(context: (Epoch & { data: ContextData }) | null, system: Epoch | null,
  link: LinkLike | undefined, rat: number | undefined): WanQos {
  if (!context || !system || context.boot !== system.boot || context.generation !== system.generation) return empty()
  const wan = context.data.wan
  const flows = Array.isArray(context.data.qos) ? context.data.qos : []
  const observed = number(link?.observed_at_ms), uptime = number(link?.wan_uptime)
  const linkStart = observed !== null && uptime !== null ? observed / 1000 - uptime : null
  const start = number(wan?.wan_start_s), cid = number(wan?.cid)
  if (typeof wan?.device !== 'string' || wan.device !== link?.device ||
      wan.ifindex == null || String(wan.ifindex) !== String(link?.ifindex) ||
      linkStart === null || start === null || Math.abs(linkStart - start) > 2 || cid === null) return empty()
  const matched = flows.filter(flow => number(flow.cid) === cid)
  const fiveFlows = matched.filter(flow => number(flow.five_qi) !== null)
  const qciFlows = matched.filter(flow => number(flow.qci) !== null)
  const distinct = (rows: QosFlow[], key: 'qci' | 'five_qi' | 'ambr_downlink_mbps' | 'ambr_uplink_mbps') =>
    [...new Set(rows.map(flow => number(flow[key])).filter((value): value is number => value !== null))]
  const five = distinct(fiveFlows, 'five_qi'), qci = distinct(qciFlows, 'qci')
  const useFive = rat === 18 || rat === 19 && five.length > 0 ||
    rat == null && five.length > 0 && qci.length === 0
  const values = useFive ? five : qci
  const category = useFive ? fiveFlows : qciFlows
  const down = distinct(category, 'ambr_downlink_mbps'), up = distinct(category, 'ambr_uplink_mbps')
  const result: WanQos = {
    qci: values.length === 1 ? values[0]! : null,
    qciLabel: useFive ? '5QI' : 'QCI',
    down: down.length === 1 ? down[0]! : null,
    up: up.length === 1 ? up[0]! : null,
    visible: false,
  }
  result.visible = result.qci != null || result.down != null || result.up != null
  return result
}
