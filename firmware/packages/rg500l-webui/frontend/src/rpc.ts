// SPDX-License-Identifier: GPL-2.0-only
export interface Session {
  username: string
}

interface NativeSession extends Session {
  sid: string
  token: string
}

export class RpcError extends Error {
  readonly code: number

  constructor(code: number, message: string) {
    super(message)
    this.name = 'RpcError'
    this.code = code
  }
}

const base = '/cgi-bin/luci/admin/rg500l-webui'
let active: NativeSession | null = null
let nextId = 1

async function request(url: string, options: RequestInit = {}): Promise<Response> {
  try {
    return await fetch(url, {
      ...options, mode: 'same-origin', credentials: 'same-origin',
      cache: 'no-store', referrerPolicy: 'no-referrer'
    })
  } catch {
    options.signal?.throwIfAborted()
    throw new RpcError(0, '无法连接设备')
  }
}

async function readJson(response: Response) {
  if (!response.ok) throw new RpcError(response.status, `设备返回 HTTP ${response.status}`)
  try {
    return await response.json()
  } catch {
    throw new RpcError(502, '设备未返回有效的 JSON')
  }
}

export interface LiveQuery { view?: 'overview'; sections?: string }

export async function liveFrame<T>(source: 'host' | 'radio', signal: AbortSignal, query: LiveQuery = {}): Promise<T> {
  const params = new URLSearchParams()
  if (query.view) params.set('view', query.view)
  if (query.sections !== undefined) params.set('sections', query.sections)
  const suffix = params.toString()
  const response = await request(base + '/live/' + source + (suffix ? '?' + suffix : ''), { signal, headers: { Accept: 'application/json' } })
  signal.throwIfAborted()
  if (response.status === 403 && response.headers.get('X-LuCI-Login-Required') === 'yes') {
    active = null
    window.dispatchEvent(new Event('rg500l-session-expired'))
    throw new RpcError(401, '登录已过期')
  }
  return readJson(response)
}

async function readSession(body?: URLSearchParams, signal?: AbortSignal): Promise<NativeSession | null> {
  const response = await request(base + '/session', {
    method: body ? 'POST' : 'GET', body, signal, headers: { Accept: 'application/json' }
  })
  if (response.status === 403 && response.headers.get('X-LuCI-Login-Required') === 'yes') {
    const wasAuthenticated=active!==null
    active = null
    if(wasAuthenticated)window.dispatchEvent(new Event('rg500l-session-expired'))
    return null
  }
  const data = await readJson(response)
  if (typeof data?.username !== 'string' || !data.username ||
      typeof data.sid !== 'string' || !data.sid || typeof data.token !== 'string' || !data.token)
    throw new RpcError(502, '无法读取认证会话')
  active = { username: data.username, sid: data.sid, token: data.token }
  return active
}

// cgi-io uses the same per-user session ACL as LuCI's firmware uploader.
// Keep the credential inside the transport and the destination app-generated.
export async function uploadFirmware(path:string, file:Blob, signal?:AbortSignal, progress?:(bytes:number)=>void) {
  if(!/^\/tmp\/rg500l-webui-[0-9a-f]{32}\.bin$/.test(path))throw new Error('无效的暂存路径')
  const session=active ?? await readSession()
  if(!session)throw new RpcError(401,'请先登录')
  const data=new FormData()
  data.append('sessionid',session.sid);data.append('filename',path);data.append('filedata',file,'firmware.bin')
  return new Promise<{sha256sum:string;size:number}>((resolve,reject)=>{
    const xhr=new XMLHttpRequest(),abort=()=>xhr.abort()
    if(signal?.aborted){reject(new DOMException('Aborted','AbortError'));return}
    xhr.open('POST','/cgi-bin/cgi-upload');xhr.responseType='json'
    xhr.upload.onprogress=e=>progress?.(Math.min(file.size,e.loaded))
    xhr.onload=()=>{
      if(xhr.status!==200 || xhr.response?.size!==file.size || !/^[a-f0-9]{64}$/.test(xhr.response?.sha256sum))
        reject(new RpcError(xhr.status,'固件上传未确认'))
      else resolve(xhr.response)
    }
    xhr.onabort=()=>reject(new DOMException('Aborted','AbortError'))
    xhr.onerror=()=>reject(new RpcError(0,'上传连接中断'))
    xhr.onloadend=()=>signal?.removeEventListener('abort',abort)
    signal?.addEventListener('abort',abort,{once:true});xhr.send(data)
  })
}

export async function getSession(): Promise<Session | null> {
  const session = await readSession()
  return session ? { username: session.username } : null
}

export async function login(username: string, password: string): Promise<Session> {
  const session = await readSession(new URLSearchParams({ luci_username: username, luci_password: password }))
  if (!session) throw new RpcError(401, '登录未通过，请核对凭据或在 OpenWrt 后台完成附加认证')
  return { username: session.username }
}

export async function logout(): Promise<void> {
  const session = await readSession()
  if (!session) return
  const response = await request(base + '/logout', {
    method: 'POST', body: new URLSearchParams({ token: session.token }), redirect: 'manual'
  })
  if (response.type !== 'opaqueredirect' && !response.ok)
    throw new RpcError(response.status, '退出未成功')
  if (await readSession()) throw new RpcError(403, '设备仍保留当前会话')
}

export async function call<T = Record<string, unknown>>(
  object: string, method: string, args: Record<string, unknown> = {}, signal?: AbortSignal
): Promise<T> {
  const session = active ?? await readSession(undefined, signal)
  if (!session) throw new RpcError(401, '请先登录')
  const id = nextId++
  const response = await request('/ubus/', {
    method: 'POST', redirect: 'error', signal, headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id, method: 'call', params: [session.sid, object, method, args] })
  })
  const reply = await readJson(response)
  if (reply?.id !== id || reply.jsonrpc !== '2.0' ||
      (!reply.error && !Array.isArray(reply.result)))
    throw new RpcError(502, '设备返回的 RPC 响应无效')
  const code = reply.error?.code ?? reply.result[0]
  if (code === 0) return reply.result[1] as T
  if (code === -32001 || code === -32002 || code === 6) {
    // rpcd can report a denied call for both an expired session and a valid
    // restricted account. Recheck the cookie, but never replay the operation.
    if (!await readSession(undefined, signal)) throw new RpcError(401, '登录已过期')
  }
  throw new RpcError(code, reply.error?.message || `设备 RPC 返回 ${code}`)
}

async function access(scope: 'ubus' | 'uci', object: string, permission: string): Promise<boolean> {
  const query = new URLSearchParams({ scope, object, permission })
  const response = await request(base + '/session?' + query, { headers: { Accept: 'application/json' } })
  if (response.status === 403 && response.headers.get('X-LuCI-Login-Required') === 'yes') {
    active = null
    throw new RpcError(401, '登录已过期')
  }
  return (await readJson(response))?.access === true
}

export function canCall(object: string, method: string): Promise<boolean> {
  return access('ubus', object, method)
}

export function canUci(config: string, mode: 'read' | 'write'): Promise<boolean> {
  return access('uci', config, mode)
}
