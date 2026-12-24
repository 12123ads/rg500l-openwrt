export interface MaintenanceState {
  phase: 'idle' | 'uploading' | 'validating' | 'ready' | 'running' | 'rebooting' | 'done' | 'error'
  id?: string; kind?: 'reboot' | 'restore' | 'package'; name?: string; size?: number; received?: number; sha256?: string; error?: string
  package?: {name: string; version: string; architecture: string; unpacked_bytes: number}
  boot_token: string; previous_boot_token?: string; chunk_size: number
  capabilities?: {luci: number | false; luci_protocol?: 'http'|'https'; ipk: boolean; clock: {trusted: boolean; epoch: number; source: string}}
}
let serial = 0
export async function systemRpc<T = MaintenanceState>(method: string, params: unknown = {}, signal?: AbortSignal): Promise<T> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 25000)
  const abort = () => controller.abort()
  if (signal?.aborted) abort(); else signal?.addEventListener('abort', abort, {once: true})
  try {
    const response = await fetch('/api/system', {method: 'POST', credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      headers: {'Content-Type': 'application/json'}, body: JSON.stringify({jsonrpc: '2.0', id: ++serial, method, params})})
    const result = await response.json()
    if (!response.ok || result.error || !result.result) throw new Error(result.error?.message || '系统维护失败，请重试')
    return result.result as T
  } finally {clearTimeout(timer); signal?.removeEventListener('abort', abort)}
}
export async function systemUpload(id: string, offset: number, body: Blob, signal?: AbortSignal): Promise<MaintenanceState> {
  const response = await fetch('/api/system?id=' + encodeURIComponent(id) + '&offset=' + offset, {method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
    headers: {'Content-Type': 'application/octet-stream'}, body})
  const value = await response.json()
  if (!response.ok || value.error || !value.result) throw new Error(value.error?.message || '上传中断，请重试')
  return value.result
}
