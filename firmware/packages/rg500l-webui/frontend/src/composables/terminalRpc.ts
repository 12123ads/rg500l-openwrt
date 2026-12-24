let sequence = 0
export class TerminalError extends Error {
  constructor(message: string, public code = 0) { super(message) }
}
export function terminalToken() {
  return Array.from(crypto.getRandomValues(new Uint8Array(32)), byte => byte.toString(16).padStart(2, '0')).join('')
}
export function encodeBytes(data: Uint8Array) { return btoa(Array.from(data, byte => String.fromCharCode(byte)).join('')) }
export function decodeBytes(data: string) { return Uint8Array.from(atob(data), char => char.charCodeAt(0)) }
export async function terminalRpc<T>(method: string, params: Record<string, unknown>, signal?: AbortSignal, keepalive = false): Promise<T> {
  const id = ++sequence
  const controller = new AbortController(), abort = () => controller.abort()
  if (signal?.aborted) controller.abort()
  signal?.addEventListener('abort', abort, { once: true })
  const timeout = setTimeout(abort, 6500)
  try {
  const response = await fetch(new URL('api/terminal', document.baseURI), {
    method: 'POST', cache: 'no-store', signal: controller.signal, keepalive,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id, method, params }),
  })
  const value = await response.json()
  if (value.jsonrpc !== '2.0' || value.id !== id || value.error || !response.ok) {
    throw new TerminalError(value.error?.message || '连接暂时不可用', value.error?.code || 0)
  }
  return value.result as T
  } finally { clearTimeout(timeout); signal?.removeEventListener('abort', abort) }
}
