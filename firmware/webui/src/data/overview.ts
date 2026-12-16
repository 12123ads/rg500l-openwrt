export interface Board { hostname?: unknown; kernel?: string }
export interface Info { load?: number[]; memory?: { total?: number; available?: number }; uptime?: number }
export interface Modem {
  modem?: string; state?: string; sim?: string; operator?: string
  rat?: string | number; csq?: unknown; device?: string; rx?: string; tx?: string
}
type Addresses = Array<{ address?: string }>
export interface Wan {
  up?: boolean; pending?: boolean; uptime?: number
  'ipv4-address'?: Addresses; 'ipv6-address'?: Addresses
}
export interface Sample {
  online: boolean; device: string; uptime: number; time: number; rx: string; tx: string
}

export function deviceName(hostname: unknown): string {
  return typeof hostname === 'string' && hostname.trim() || 'RG500L-EU'
}

export function finite(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

export function chartLevel(bps: number): number {
  const scale = [0, 15, 50, 300, 450, 700], value = Math.max(0, bps / 1e6)
  for (let i = 1; i < scale.length; i++) if (value <= scale[i]) return (i - 1 + (value - scale[i-1]) / (scale[i] - scale[i-1])) / 5
  return 1
}

function duration(value: unknown) {
  const s = finite(value)
  if (s === null || s < 0) return '—'
  return [Math.floor(s / 3600), Math.floor(s / 60) % 60, Math.floor(s) % 60]
    .map(n => String(n).padStart(2, '0')).join(':')
}

function addresses(values?: Addresses) {
  return Array.isArray(values) && values.map(v => v?.address).filter(Boolean).join(', ') || '—'
}

function decimal(value: unknown): value is string {
  return typeof value === 'string' && /^\d+$/.test(value)
}

const technologies: Record<string, string> = { 7: '4G LTE', 11: '5G NR', 13: '5G NSA' }
export interface Overview {
  load: string; memory: string; kernel: string; uptime: string
  modem?: string; sim?: string; operator: string; rat: string; csq: string
  online: boolean; device: string; state?: string; connected: string
  v4: string; v6: string; rx: string; tx: string
}

export function overview(board: Board, info: Info, modem: Modem, wan: Wan): Overview {
  const load = finite(info.load?.[0])
  const total = finite(info.memory?.total), available = finite(info.memory?.available)
  const csq = decimal(modem.csq) ? Number(modem.csq) : finite(modem.csq)
  const device = modem.device?.trim() || ''
  const online = wan.up === true && !!device
  return {
    load: load !== null && load >= 0 ? (load / 65535).toFixed(2) : '—',
    memory: total && total > 0 && available !== null && available >= 0 && available <= total
      ? Math.round(100 * (total - available) / total) + '%' : '—',
    kernel: board.kernel || '—', uptime: duration(info.uptime),
    modem: modem.modem, sim: modem.sim, operator: modem.operator || '—',
    rat: technologies[String(modem.rat)] || '—',
    csq: csq !== null && Number.isInteger(csq) && csq >= 0 && csq <= 31 ? String(csq) : '—',
    online, device, state: online ? 'online' : modem.state === 'online' ? 'offline' : modem.state,
    connected: online ? duration(wan.uptime) : '—',
    v4: addresses(wan['ipv4-address']), v6: addresses(wan['ipv6-address']),
    rx: device && decimal(modem.rx) ? modem.rx + ' B' : '—',
    tx: device && decimal(modem.tx) ? modem.tx + ' B' : '—'
  }
}


export function valid(sample: Sample) {
  return sample.online && !!sample.device && Number.isFinite(sample.time) &&
    Number.isFinite(sample.uptime) && sample.uptime >= 0 && decimal(sample.rx) && decimal(sample.tx)
}

export function rates(previous: Sample | null, current: Sample): { down: number | null; up: number | null } {
  const gap = { down: null, up: null }
  if (!previous || !valid(previous) || !valid(current) || previous.device !== current.device ||
      current.uptime < previous.uptime || current.time <= previous.time) return gap
  const seconds = (current.time - previous.time) / 1000
  const down = Number(BigInt(current.rx) - BigInt(previous.rx)) * 8 / seconds
  const up = Number(BigInt(current.tx) - BigInt(previous.tx)) * 8 / seconds
  return down >= 0 && up >= 0 && Number.isFinite(down + up) ? { down, up } : gap
}
