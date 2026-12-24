export type ModemKind = 'md1img' | 'md1dsp'
export interface ModemFile {
  name: string; size: number; received: number
  image_size?: number; sha256?: string; image_sha256?: string
  retained?: boolean; signature_valid?: boolean; platform?: string; version?: string; build?: string
}
export interface ModemState {
  phase: 'idle' | 'uploading' | 'validating' | 'ready' | 'starting' | 'upgrading' | 'reboot_required' | 'verifying_boot' | 'recovery_required' | 'error'
  id?: string; files?: Partial<Record<ModemKind, ModemFile>>; error?: string; error_code?: string; partition?: string
  reboot_needed?: boolean; source_slot?: string; target_slot?: string; pair_registered?: boolean; boot_components_equal?: boolean; context_copy?: boolean; boot_token?: string
  chunk_size: number; limits: Record<ModemKind, number>; max_total: number
  last_result?: { phase: 'completed_history' | 'verified' | 'waiting_modem' | 'version_mismatch' | 'rolled_back' | 'interrupted' | 'recovery_required'; source_slot: string; target_slot: string; pending?: boolean; boot_finalized?: boolean; modem_ready?: boolean; expected_version?: string; running_version?: string }
}
let serial = 0
export async function modemUpgradeRpc(method: string, params: unknown = {}, signal?: AbortSignal): Promise<ModemState> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 45000)
  const abort = () => controller.abort()
  if (signal?.aborted) abort(); else signal?.addEventListener('abort', abort, { once: true })
  try {
    const response = await fetch('/api/modem-upgrade', { method: 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
      body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'modem.' + method, params }) })
    const data = await response.json()
    if (data.error) throw new Error(data.error.message || '基带升级操作失败')
    if (!response.ok || !data.result) throw new Error('暂时无法连接设备')
    return data.result
  } finally { clearTimeout(timer); signal?.removeEventListener('abort', abort) }
}
export function uploadModemChunk(id: string, kind: ModemKind, offset: number, body: Blob, signal: AbortSignal,
  progress: (loaded: number) => void): Promise<ModemState> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest(), abort = () => xhr.abort(), cleanup = () => signal.removeEventListener('abort', abort)
    if (signal.aborted) { reject(new DOMException('Upload aborted', 'AbortError')); return }
    xhr.open('POST', `/api/modem-upgrade?id=${encodeURIComponent(id)}&kind=${kind}&offset=${offset}`)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream'); xhr.responseType = 'json'; xhr.timeout = 45000
    xhr.upload.onprogress = event => progress(Math.min(body.size, event.loaded))
    xhr.onload = () => {
      cleanup(); const data = xhr.response
      if (data?.error) reject(new Error(data.error.message || '基带上传失败'))
      else if (xhr.status < 200 || xhr.status >= 300 || !data?.result) reject(new Error('暂时无法连接设备'))
      else resolve(data.result)
    }
    xhr.onerror = xhr.ontimeout = () => { cleanup(); reject(new Error('连接中断，请重试')) }
    xhr.onabort = () => { cleanup(); reject(new DOMException('Upload aborted', 'AbortError')) }
    signal.addEventListener('abort', abort, { once: true }); xhr.send(body)
  })
}
