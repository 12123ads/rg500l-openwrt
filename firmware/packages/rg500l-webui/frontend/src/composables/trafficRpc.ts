import type { QuotaState } from '../data/quota'
let serial = 0
export class TrafficError extends Error { constructor(message: string, public code = 0) { super(message) } }
export async function trafficRpc(method: string, params: unknown = {}): Promise<QuotaState> {
  const abort = new AbortController(), timer = setTimeout(() => abort.abort(), 8000)
  try {
    const r = await fetch('/api/traffic', { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', cache: 'no-store', signal: abort.signal,
      body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'traffic.' + method, params }) })
    if (!r.ok) throw new TrafficError('流量服务暂不可用')
    const j = await r.json()
    if (j.error) throw new TrafficError(j.error.message || '流量操作失败', j.error.code)
    if (!j.result?.config || !j.result?.usage || !Number.isSafeInteger(j.result.revision)) throw new TrafficError('流量服务暂不可用')
    return j.result
  } catch (e) {
    if (e instanceof TrafficError) throw e
    throw new TrafficError('流量服务暂不可用')
  } finally { clearTimeout(timer) }
}
