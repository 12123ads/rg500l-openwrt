export const aboutFields = ['manufacturer', 'model', 'sn', 'imei', 'mac', 'module_model', 'version', 'firmware_build_time', 'baseband', 'baseband_build_time'] as const
export type AboutField = typeof aboutFields[number]
export type StorageState = 'ok' | 'not_mounted' | 'shared' | 'temporary' | 'read_only' | 'unavailable'
export type StorageInfo = {
  path: '/overlay' | '/data'; state: StorageState; mounted: boolean
  total_bytes: number | null; used_bytes: number | null; free_bytes: number | null; used_percent: number | null
}
export type AboutInfo = Record<AboutField, string | null> & { storage: { overlay: StorageInfo; data: StorageInfo } }
function emptyStorage(path: StorageInfo['path']): StorageInfo { return { path, state: 'unavailable', mounted: false, total_bytes: null, used_bytes: null, free_bytes: null, used_percent: null } }
export function emptyAbout(): AboutInfo {
  return { ...Object.fromEntries(aboutFields.map(key => [key, null])) as Record<AboutField, null>, storage: { overlay: emptyStorage('/overlay'), data: emptyStorage('/data') } }
}
function object(value: unknown): Record<string, unknown> { return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : {} }
const bytes = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
export function normalizeAbout(value: unknown): AboutInfo {
  const result = emptyAbout(), raw = object(value)
  for (const key of aboutFields) { const v = raw[key]; if (typeof v === 'string' && v.length > 0 && v.length <= 256 && !/[\u0000-\u001f\u007f]/.test(v)) result[key] = v }
  // Also normalize the legacy seven-field response during a rolling package update.
  const mac = result.mac
  if (mac && /^(?:[\da-f]{12}|(?:[\da-f]{2}:){5}[\da-f]{2}|(?:[\da-f]{2}-){5}[\da-f]{2})$/i.test(mac)) {
    const hex = mac.replace(/[:-]/g, '').toUpperCase()
    result.mac = hex !== '000000000000' && !(parseInt(hex.slice(0, 2), 16) & 1) ? hex.match(/../g)!.join('-') : null
  } else result.mac = null
  for (const key of ['overlay', 'data'] as const) {
    const v = object(object(raw.storage)[key]), disk = result.storage[key]
    if (['not_mounted', 'shared', 'temporary'].includes(String(v.state))) disk.state = v.state as StorageState
    const { total_bytes: total, used_bytes: used, free_bytes: free } = v
    if (v.path !== disk.path || v.mounted !== true || !['ok', 'read_only'].includes(String(v.state)) || !bytes(total) || total === 0 || !bytes(used) || !bytes(free) || used + free !== total) continue
    Object.assign(disk, { state: v.state, mounted: true, total_bytes: total, used_bytes: used, free_bytes: free, used_percent: used / total * 100 })
  }
  return result
}
// Match the firmware-size display convention already used by System Upgrade.
export function storageMb(value: number | null) { return value === null ? '—' : (value / 1048576).toFixed(1) }
export function storageStatus(state: StorageState) {
  return { ok: '', not_mounted: '未挂载', shared: '共享文件系统', temporary: '临时存储', read_only: '只读', unavailable: '暂不可用' }[state]
}
