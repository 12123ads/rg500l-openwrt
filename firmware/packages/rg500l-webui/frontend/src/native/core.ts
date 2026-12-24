import { call, canCall, canUci, RpcError } from '../rpc'
import { UciTransaction, type SectionEdit } from '../uci'

export type Fields = Record<string, any>

export function unavailable(detail: string): never {
  throw new Error('此设备未提供' + detail)
}

export function checked<T extends Fields>(result: T): T {
  if (!result || result.ok === false || result.error && result.ok !== true)
    throw new Error(result?.error || '设备未确认操作')
  return result
}

export async function native(object: string, method: string, args: Fields = {}, signal?: AbortSignal): Promise<Fields> {
  return checked(await call<Fields>(object, method, args, signal))
}

export function confirmed(result: Fields) {
  if (result.ok !== true) throw new Error('设备未确认操作')
  return result
}

export function rows(value: unknown): Fields[] {
  return Array.isArray(value) ? value.filter(v => typeof v === 'object' && v !== null && !Array.isArray(v)) : []
}

export function number(value: unknown): number | null {
  if (typeof value === 'number') return Number.isFinite(value) ? value : null
  return typeof value === 'string' && /^-?[0-9]+(?:\.[0-9]+)?$/.test(value) && Number.isFinite(Number(value)) ? Number(value) : null
}

export async function section(config: string, section?: string): Promise<Fields> {
  const { values } = await call<Fields>('uci', 'get', section ? {config, section} : {config})
  if (!values || typeof values !== 'object') throw new Error(config + ' 配置不可用')
  return values
}

export async function editUci(edits: SectionEdit[]) {
  const transaction = new UciTransaction()
  if (!edits.some(edit => Object.keys(edit.values).length)) return
  await transaction.stage(edits)
  await transaction.apply()
}

export function diff(baseline: Fields, proposed: Fields) {
  const values: Record<string,string> = {}
  for (const [key, value] of Object.entries(proposed)) {
    if (value === undefined) continue
    if (String(value) !== String(baseline[key] ?? '')) values[key] = String(value)
  }
  return values
}

// A backend without revision numbers is compared byte-for-byte against its
// last read. Revisions are scoped to this login and never stand in for a native
// revision on backends that already accept one.
export function revision() {
  let serial = 0, encoded: string | undefined
  return (value: unknown) => {
    const next = JSON.stringify(value)
    if (encoded !== next) { encoded = next; serial++ }
    return serial
  }
}

export function requireRevision(actual: unknown, expected: unknown) {
  if (actual !== expected) throw new Error('设备配置已变化，请刷新后重新编辑')
}

export async function mayWrite(object: string, method: string) {
  if (!await canCall(object, method)) throw new RpcError(403, '本账号没有此操作的权限')
}

export async function mayEdit(config: string) {
  return await canUci(config, 'read') && await canUci(config, 'write')
}

let rfQueue: Promise<unknown> = Promise.resolve()
export function radio<T>(work: () => Promise<T>, signal?: AbortSignal): Promise<T> {
  const task = rfQueue.then(() => { signal?.throwIfAborted(); return work() })
  rfQueue = task.catch(() => undefined)
  return task
}
