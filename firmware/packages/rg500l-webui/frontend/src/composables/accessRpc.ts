export interface SshInstance {
  id: string; interface: string; port: number; enabled: boolean
  password_auth: boolean; root_password_auth: boolean; gateway_ports: boolean; root_login?: boolean
}
export interface SshKey { id: string; algorithm: string; comment: string; fingerprint: string; valid: boolean; supported: boolean; public_key: string }
export interface AccessSettings {
  password_set: boolean; ssh_available: boolean; instances: SshInstance[]; interfaces: string[]
  revision: string; keys: SshKey[]; keys_revision: string; key_algorithms: string[]
}
export interface AccessSession { password_set: boolean; authenticated: boolean }
export class AccessError extends Error { constructor(message: string, public code = 0) { super(message) } }
let serial = 0
export async function accessRpc<T>(method: string, params: unknown = {}): Promise<T> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 40000)
  try {
    const response = await fetch('/api/access', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'access.' + method, params }) })
    if (!response.ok) throw new AccessError('暂时无法连接管理服务')
    const value = await response.json()
    if (value.error) throw new AccessError(value.error.message || '管理操作失败', value.error.code)
    return value.result as T
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw new AccessError('请求超时，请刷新')
    throw error
  } finally { clearTimeout(timer) }
}
export function normalizeAccess(settings: AccessSettings): AccessSettings {
  return { ...settings, instances: Array.isArray(settings.instances) ? settings.instances : [],
    interfaces: Array.isArray(settings.interfaces) ? settings.interfaces : [], keys: Array.isArray(settings.keys) ? settings.keys : [],
    key_algorithms: Array.isArray(settings.key_algorithms) ? settings.key_algorithms : [] }
}
