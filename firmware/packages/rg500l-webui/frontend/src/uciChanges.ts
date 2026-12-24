// SPDX-License-Identifier: GPL-2.0-only
export interface UciChange {
  config: string
  tuple: [string, string, ...(string | number)[]]
}

export interface ChangeRow { key: string; value: string }

const actions: Record<string, true> = {
  set:true, add:true, remove:true, order:true, rename:true, 'list-add':true, 'list-del':true
}

function object(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

// Preserve the verb, order, duplicate entries and values. A section removal
// or reordering is just as much an outstanding edit as a changed option.
export function parseChanges(reply: unknown): UciChange[] {
  if (!object(reply) || !object(reply.changes)) throw new Error('无法核对本会话的全部 UCI 暂存改动')
  const changes: UciChange[] = []
  for (const config of Object.keys(reply.changes).sort()) {
    const entries = reply.changes[config]
    if (!Array.isArray(entries)) throw new Error('设备返回了无法核对的 UCI 改动')
    for (const tuple of entries) {
      if (!Array.isArray(tuple) || tuple.length < 2 || tuple.length > 4 ||
          !Object.hasOwn(actions, tuple[0]) || typeof tuple[1] !== 'string' ||
          tuple.slice(2).some(x => typeof x !== 'number' && typeof x !== 'string'))
        throw new Error('设备返回了无法核对的 UCI 操作')
      changes.push({config, tuple: [...tuple] as UciChange['tuple']})
    }
  }
  return changes
}

export function sameChanges(a: UciChange[], b: UciChange[]): boolean {
  return JSON.stringify(a) === JSON.stringify(b)
}

// Display scalar values only for known non-sensitive board controls. Unknown
// configurations can hold keys, phone numbers or other private values.
export function describe(changes: UciChange[]): ChangeRow[] {
  return changes.map(({config, tuple: [verb, section, option, value]}) => {
    const hasOption = typeof option === 'string' && (value !== undefined || verb === 'remove')
    const key = [config, section, ...(hasOption ? [option] : [])].join('.')
    const visible = (config === 'network' && section === 'wan' && /^(apn|auth|iptype|roaming|mtu)$/.test(String(option))) ||
      (config === 'rg_ports' && /^(mode|at|adb)$/.test(String(option))) ||
      (config === 'firewall' && section === 'usb_wan' && option === 'enabled') ||
      (config === 'rg500l' && section === 'quota' && /^(enabled|mode|bytes|warn_bytes|pause|alert|alert_lang)$/.test(String(option))) ||
      (config === 'rg_panel' && /^(mode|start|end|(?:reset|wps)_(?:short|long))$/.test(String(option)))
    return {key, value: verb === 'remove' ? '移除' : visible && verb === 'set' && value !== undefined
      ? String(value) : verb + '（值隐藏）'}
  })
}
