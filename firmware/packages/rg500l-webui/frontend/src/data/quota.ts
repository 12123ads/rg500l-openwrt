export const BYTES_PER_GB = 1_000_000_000
export interface QuotaConfig { enabled: boolean; plan_type: 'monthly' | 'one_time'; limit_bytes: number; warn_bytes: number; alert_phone: string; sms_lang: 'zh-CN' | 'ja' | 'en' }
export interface QuotaSummary {
  enabled: boolean; plan_type: string; used_bytes: number; limit_bytes: number; remaining_bytes: number
  warn_bytes: number; stage: string; cutoff_active: boolean
  month_used_bytes?: number; boot_used_bytes?: number
}
export interface QuotaState {
  revision: number; config: QuotaConfig; reset_policy: string
  usage: QuotaSummary & { one_time_used_bytes?: number; available: boolean; estimated: boolean; clock_ready: boolean; storage_ok: boolean; override_active: boolean; pending: boolean; warning_status: string; error: string }
}
export const gb = (bytes: number) => (bytes / BYTES_PER_GB).toFixed(2)
// Use the same decimal units as the plan editor. Round integer bytes before
// selecting the next unit so the display never stalls at 1000.00 MB.
const usageUnits = ['KB', 'MB', 'GB', 'TB']
export function usageAmount(bytes?: number) {
  if (bytes === undefined || !Number.isSafeInteger(bytes) || bytes < 0) return { value: '—', unit: '' }
  let scale = 1_000, i = 0
  while (i < usageUnits.length - 1 && bytes >= 1_000 * scale - scale / 200) {
    scale *= 1_000
    i++
  }
  const hundredths = Math.round(bytes / (scale / 100))
  return { value: (hundredths / 100).toFixed(2), unit: usageUnits[i] }
}
export function planBalance(state: QuotaState, type: QuotaConfig['plan_type']) {
  if (type === 'monthly') return state.usage.month_used_bytes ?? (state.config.plan_type === type ? state.usage.used_bytes : undefined)
  return state.usage.one_time_used_bytes ?? (state.config.plan_type === type ? state.usage.used_bytes : 0)
}
export const percent = (q: QuotaSummary) => Math.max(0, Math.min(100, q.used_bytes / q.limit_bytes * 100))
export function bytesFromGb(value: string): number | null {
  if (!/^\d{1,7}(?:\.\d{1,9})?$/.test(value.trim())) return null
  const [whole, fraction = ''] = value.trim().split('.')
  const number = Number(whole) * BYTES_PER_GB + Number(fraction.padEnd(9, '0'))
  return Number.isSafeInteger(number) && number >= 0 ? number : null
}
export function editableGb(bytes: number): string {
  const whole = Math.floor(bytes / BYTES_PER_GB), fraction = String(bytes % BYTES_PER_GB).padStart(9, '0').replace(/0+$/, '')
  return String(whole) + (fraction ? '.' + fraction : '')
}
export function quotaSummary(value: unknown): QuotaSummary | null {
  if (!value || typeof value !== 'object') return null
  const q = value as QuotaSummary
  if (typeof q.enabled !== 'boolean' || !['monthly', 'one_time'].includes(q.plan_type) ||
    ![q.used_bytes, q.limit_bytes, q.remaining_bytes, q.warn_bytes].every(n => Number.isSafeInteger(n) && n >= 0) || q.limit_bytes <= 0) return null
  return q
}
