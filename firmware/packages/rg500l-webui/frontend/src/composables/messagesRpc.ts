export type MessageStatus = 'queued' | 'sending' | 'sent' | 'failed' | 'unknown' | 'received'
export interface SmsMessage {
  id: string; address: string; body: string; direction: 'incoming' | 'outgoing'; status: MessageStatus
  timestamp: number|null; unread?: boolean; incomplete?: boolean; error?: string; attempts?: number; segments?: number; sent_parts?: number
}
export interface Conversation { address: string; preview: string; timestamp: number|null; sequence: number; unread: number; count: number; last_status: MessageStatus }
export interface SmsState { operation_epoch: string; storage_full: boolean; smsc: string; smsc_supported: boolean; smsc_writable:boolean; instance: string; sim: string; revision: number; state: string; available: boolean; can_send:boolean; read_warning?:string; used: number; capacity: number; message_count: number; conversations: Conversation[] }
export interface SmsHistory { messages: SmsMessage[]; has_more: boolean; revision: number }
export interface SmsOperation { id: string; kind: 'send' | 'delete' | 'smsc'; status: 'queued' | 'running' | 'done' | 'failed' | 'unknown'; message_id?: string; error?: string }
export class SmsError extends Error { constructor(message: string, public code = 0) { super(message) } }
let serial = 0
export async function smsRpc<T>(method: string, params: Record<string, unknown> = {}): Promise<T> {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 8000)
  try {
    const response = await fetch('/api/messages', { method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'same-origin', cache: 'no-store', signal: controller.signal,
      body: JSON.stringify({ jsonrpc: '2.0', id: ++serial, method: 'sms.' + method, params }) })
    const data = await response.json()
    if (data.error) throw new SmsError(data.error.message || '短信操作失败', data.error.code)
    if (!response.ok) throw new Error('暂时无法连接短信服务')
    return data.result as T
  } finally { clearTimeout(timer) }
}
export function operationId(generation: number, boot: string): string {
  if (!Number.isSafeInteger(generation) || generation < 1 || !/^[a-f0-9]{32}$/.test(boot)) throw new Error('无效的发送代次')
  const nonce = crypto.getRandomValues(new Uint8Array(8))
  return 'g' + generation + '-' + boot + '-' + Array.from(nonce,n=>n.toString(16).padStart(2,'0')).join('')
}
export function canonicalNumber(input: string): string {
  return input.trim()
}
export function validNumber(input:string) {return /^\+?[0-9]{3,15}$/.test(canonicalNumber(input))}
export function smsLength(body:string) {
  const used=body.length, parts=used<=70 ? Number(used>0) : Math.ceil(used/67)
  const tooLong=parts>8
  return {used,parts,limit:used<=70?70:parts*67,tooLong,valid:used>0 && !tooLong && !/[\u0000\uD800-\uDFFF]/.test(body)}
}
