import table from '../assets/wifi-hanzi.txt?raw'

export type AccessMode = 'deny' | 'allow'
export interface AccessRule { mac: string; note: string }
export interface WifiAccess {
  enabled: boolean
  mode: AccessMode
  allow: AccessRule[]
  deny: AccessRule[]
  unsupported?: boolean
}

export const ruleLimit = 64
// The same UAX #38 kTGH data is installed for the Lua service. Code points,
// not UTF-16 units or bytes, determine how many characters have been used.
const hanzi = new Set(Array.from(table.trim()))
export function validNote(input: string) {
  const chars = Array.from(input)
  return chars.length <= 8 && chars.every(c => /^[a-zA-Z0-9]$/.test(c) || hanzi.has(c))
}
export function validMac(input: string) {
  return input.length === 17 && /^(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}$/.test(input)
    && input !== '00:00:00:00:00:00' && (parseInt(input.slice(0, 2), 16) & 1) === 0
}
export function accessSignature(a?: WifiAccess) {
  if (!a || a.unsupported) return ''
  return JSON.stringify([a.enabled, a.mode, ...[a.allow, a.deny].map(list => list.map(r => [r.mac, r.note]))])
}
export function accessInvalid(a?: WifiAccess) {
  return !!a && !a.unsupported && a.enabled && a.mode === 'allow' && !a.allow.length
}
