// SPDX-License-Identifier: GPL-2.0-only
import { call, canCall, canUci } from './rpc'
import { parseChanges, sameChanges, type UciChange } from './uciChanges'

export { describe, type ChangeRow, type UciChange } from './uciChanges'

export interface SectionEdit { config: string; section: string; values: Record<string, string> }

export class UciDraftError extends Error {
  readonly changes: UciChange[]
  constructor(changes: UciChange[], message = '暂存区包含其它改动，请先在原编辑页处理。') {
    super(message)
    this.changes = changes
  }
}

export async function readChanges(): Promise<UciChange[]> {
  return parseChanges(await call('uci', 'changes'))
}

async function requireMethods(methods: string[]): Promise<void> {
  for (const method of methods)
    if (!await canCall('uci', method)) throw new Error('本账号缺少 UCI ' + method + ' 权限')
}

async function checkValues(edits: SectionEdit[]): Promise<void> {
  for (const edit of edits) {
    const {values} = await call<{values: Record<string, unknown>}>('uci', 'get', {
      config: edit.config, section: edit.section
    })
    for (const [key, value] of Object.entries(edit.values)) {
      // libuci represents clearing a scalar as removing the option.
      if (values?.[key] !== value && !(value === '' && values?.[key] === undefined))
        throw new Error('设备读回的配置与表单不一致，未确认应用。')
    }
  }
}

// Only one operation can change the shared native session from this tab at
// a time. Ownership belongs to each component's transaction, never to a key
// set shared between pages. Native LuCI and other tabs are checked via rpcd.
let operating = false
async function exclusive<T>(run: () => Promise<T>): Promise<T> {
  if (operating) throw new Error('正在处理另一项配置改动')
  operating = true
  try { return await run() } finally { operating = false }
}

export class UciTransaction {
  private snapshot: UciChange[] = []
  private edits: SectionEdit[] = []
  get owned(): boolean { return this.snapshot.length > 0 }

  private async current(): Promise<UciChange[]> {
    const actual = await readChanges()
    if (!sameChanges(actual, this.snapshot)) {
      this.clear()
      throw new UciDraftError(actual, '暂存区已变化，本页停止操作。已有改动保留。')
    }
    return actual
  }

  private clear(): void { this.snapshot = []; this.edits = [] }

  stage(edits: SectionEdit[]): Promise<UciChange[]> {
    return exclusive(async () => {
      const plan = edits.filter(edit => Object.keys(edit.values).length)
      if (!plan.length) throw new Error('没有修改的字段。')
      await requireMethods(['get', 'changes', 'set', 'apply', 'confirm'])
      for (const config of new Set(plan.map(edit => edit.config)))
        if (!await canUci(config, 'read') || !await canUci(config, 'write'))
          throw new Error('本账号不能修改配置 ' + config)

      await this.current()
      if (this.owned) throw new UciDraftError(this.snapshot, '请先应用或放弃本页已经暂存的改动。')
      for (const {config, section, values} of plan) {
        await this.current()
        try {
          await call('uci', 'set', {config, section, values})
        } catch (cause) {
          const actual = await this.current()
          if (this.owned) throw new UciDraftError(actual, '部分字段已暂存。请核对已完成的改动，其余字段未确认。')
          throw cause
        }
        const after = await readChanges()
        const rest = after.filter(row => row.config !== config)
        const beforeRest = this.snapshot.filter(row => row.config !== config)
        const beforeHere = this.snapshot.filter(row => row.config === config)
        const here = after.filter(row => row.config === config)
        const extra = here.slice(beforeHere.length)
        const seen = new Set<string>()
        const matches = extra.every(({tuple: [verb, sec, key, value]}) => {
          if (sec !== section || typeof key !== 'string' || !Object.hasOwn(values, key) || seen.has(key)) return false
          seen.add(key)
          return (verb === 'set' && value === values[key]) || (verb === 'remove' && values[key] === '' && value === undefined)
        })
        if (!sameChanges(rest, beforeRest) || !sameChanges(here.slice(0, beforeHere.length), beforeHere) || !matches) {
          this.clear()
          throw new UciDraftError(after)
        }
        this.snapshot = after
        this.edits.push({config, section, values: {...values}})
      }
      await checkValues(this.edits)
      await this.current()
      if (!this.owned) { this.clear(); throw new Error('设备没有待应用的改动。') }
      return structuredClone(this.snapshot)
    })
  }

  structure(config:string, operation:'add'|'delete'|'order', args:Record<string,unknown>):Promise<string> {
    return exclusive(async()=>{
      await requireMethods([operation,'get','changes','apply','confirm'])
      if(!await canUci(config,'read') || !await canUci(config,'write'))throw new Error('本账号不能修改配置 '+config)
      await this.current()
      const before=this.snapshot
      const result=await call<{section?:string}>('uci',operation,{config,...args})
      const id=operation==='add'?result?.section:String(args.section??'')
      const after=await readChanges()
      const previous=before.filter(row=>row.config===config), here=after.filter(row=>row.config===config)
      const extra=here.slice(previous.length)
      const values=args.values as Record<string,string>|undefined
      const order=args.sections as string[]|undefined
      const own=extra.every(({tuple:[verb,section,key,value]})=>{
        if(operation==='delete')return verb==='remove'&&section===id&&key===undefined
        if(operation==='order')return verb==='order'&&order?.[Number(key)]===section
        return section===id && ((verb==='add'||verb==='set') && key===args.type && value===undefined ||
          verb==='set' && typeof key==='string' && !!values && Object.hasOwn(values,key) && values[key]===value)
      })
      if(!sameChanges(before.filter(r=>r.config!==config),after.filter(r=>r.config!==config)) ||
        !sameChanges(here.slice(0,previous.length),previous) || !own || (operation!=='order' && !extra.length)) {
        this.clear();throw new UciDraftError(after)
      }
      this.snapshot=after
      if(operation==='add' && id && values)this.edits.push({config,section:id,values})
      return id??''
    })
  }

  apply(): Promise<void> {
    return exclusive(async () => {
      await requireMethods(['apply', 'confirm'])
      if (!this.owned) throw new UciDraftError(await readChanges())
      await this.current()
      await checkValues(this.edits)
      await this.current()
      const edits = this.edits
      // A lost reply may follow a successful apply. Do not submit it again.
      this.clear()
      await call('uci', 'apply', {timeout: 30, rollback: true})
      await checkValues(edits)
      await call('uci', 'confirm')
    })
  }

  discard(): Promise<void> {
    return exclusive(async () => {
      if (!this.owned) throw new UciDraftError(await readChanges())
      await this.current()
      if (!await canCall('uci', 'revert'))
        throw new Error('此账号没有按配置撤销的 RPC 权限。暂存改动保留，请在 OpenWrt 后台核对后处理。')
      const configs = new Set(this.snapshot.map(row => row.config))
      for (const config of configs) {
        // Native revert acts on the whole named config. Proceed only while
        // every outstanding tuple in the session is still exactly ours.
        await this.current()
        await call('uci', 'revert', {config})
        this.snapshot = this.snapshot.filter(row => row.config !== config)
        this.edits = this.edits.filter(edit => edit.config !== config)
        await this.current()
      }
    })
  }
}
