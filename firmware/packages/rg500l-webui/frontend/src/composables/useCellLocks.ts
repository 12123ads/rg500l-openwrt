import { computed, ref, shallowRef } from 'vue'
import { native, confirmed, radio, revision, requireRevision, rows, type Fields } from '../native/core'
import { canCall } from '../rpc'
import { useVisibleRead } from '../native/visible'

export type Rat = 'lte' | 'nr'
export type Mode = 'pci' | 'identity'
export type Scope = 'physical' | 'rules'
export type Cell = { arfcn: number; pci: number; band?: number }
export type Observation = Cell & { rat: Rat; cid?: number; rsrp?: number; plmn?: string }
export type Schedule = { all_day: boolean; days?: number[]; start?: string; finish?: string }
export type Rule = Partial<Cell> & { cid?: number; schedule?: Schedule; binding?: Cell }
export type CellState = 'matched' | 'unconfirmed' | 'scheduled' | 'unbound' | 'clock' | 'inactive' | 'active'
type Config = {
  revision: number; enabled: boolean; mode: Mode
  physical: Record<Rat, { enabled: boolean; items: Cell[] }>
  rules: Record<Mode, Record<Rat, Rule[]>>
}
type Job = { revision: number; id?: string; method?: string; phase: 'idle' | 'running' | 'error' | 'done'; error?: string }
type Status = Job & {
  boot: string; config: Config; issue?: string; applied: boolean
  states: Record<Rat, CellState[]>; override: Partial<Record<Rat, boolean>>; matched: Record<Rat, number[]>
  capabilities?: { list: boolean; scan: boolean; serving: boolean; legacy: boolean }
  legacy?: Cell & { rat: Rat; enabled: boolean }
  current?: Partial<Record<Rat, Observation>>
  scan?: { id: string; kind: 'neighbor' | 'offline'; mode: Mode; entries: Observation[] }
}
type Method = 'locks.probe' | 'locks.current' | 'locks.scan' | 'locks.edit' | 'cell.set'
export function useCellLocks(scope:()=>Scope) {
  const status=shallowRef<Status>(),feedback=ref(''),connected=ref(false),pending=ref<Method>(),version=revision()
  const config=computed(()=>status.value?.config),stamp=computed(()=>String(config.value?.revision??''))
  async function read() {
    const c=await native('rg500l.mobile','controls'),schedule=await native('rg500l.mobile','cell_schedule')
    const source=rows(c.list?.cells), rules=rows(schedule.rules)
    const pair=<T,>(make:(rat:Rat)=>T)=>({lte:make('lte'),nr:make('nr')})
    const perRat=(rat:Rat,items:Fields[])=>items.filter(i=>i.rat===rat.toUpperCase())
    const revision=version([c.list,c.single,schedule.revision])
    const physical=pair(r=>({enabled:c.list?.enabled===true && perRat(r,source).length>0,items:perRat(r,source).map(v=>({arfcn:v.arfcn,pci:v.pci,band:v.band}))}))
    const pci=pair(r=>perRat(r,rules).map(v=>({arfcn:v.arfcn,pci:v.pci,schedule:{all_day:v.all_day,days:v.days,start:v.start,finish:v.end}})))
    const state:Status={revision,boot:'',config:{revision,enabled:schedule.enabled===true,mode:'pci',physical,rules:{pci,identity:pair(()=>[])}},
      phase:'idle',applied:false,states:pair(r=>perRat(r,rules).map(()=>schedule.enabled?'unconfirmed':'inactive')),override:{},matched:pair(()=>[]),
      capabilities:{list:await canCall('rg500l.mobile',scope()==='physical'?'set_cells':'cell_schedule_set'),scan:await canCall('rg500l.mobile','detail'),serving:true,legacy:await canCall('rg500l.mobile','lock')}}
    if(c.single?.enabled && ['NR','LTE'].includes(c.single.rat))state.legacy={...c.single,rat:c.single.rat.toLowerCase()}
    if(schedule.manual_override)state.issue='基带列表已被手工接管'
    return {c,schedule,source,rules,state}
  }
  const refresh=useVisibleRead(signal=>radio(read,signal),({state})=>{status.value=state;connected.value=true;feedback.value=''},e=>{connected.value=false;feedback.value=String(e)})
  async function run(method:Method,value?:unknown,expected=stamp.value) {
    if(pending.value || !status.value)return false
    const v=(value??{}) as Fields
    pending.value=method;feedback.value=''
    try {
      return await radio(async()=>{
        const {c,schedule,source,rules,state}=await read()
        status.value=state;requireRevision(String(state.config.revision),expected)
        if(method==='locks.current'||method==='locks.scan'){
          if(v.kind==='offline')throw new Error('此设备未提供断网全小区扫描')
          const d=await native('rg500l.mobile','detail'), cells=rows(d.cells)
          const observed=cells.filter(row=>row.rat==='LTE'||row.rat==='NR').map(row=>({...row,rat:row.rat.toLowerCase() as Rat,arfcn:row.arfcn,pci:row.pci}))
          state.current=Object.fromEntries(observed.filter((_,i)=>cells[i]?.role==='serving').map(row=>[row.rat,row]))
          if(method==='locks.scan')state.scan={id:String(Date.now()),kind:'neighbor',mode:'pci',entries:observed.filter((_,i)=>cells[i]?.role!=='serving')}
          status.value={...state};return true
        }
        if(method==='cell.set' && v.enabled===false && state.legacy?.enabled){
          confirmed(await native('rg500l.mobile','lock',{rat:state.legacy.rat.toUpperCase(),band:0,arfcn:0,pci:0,confirm:true}))
        }else if(method==='locks.edit'){
          if(v.action==='mode')throw new Error('本机按频点及 PCI 锁定，不支持 ECI/NCI 绑定')
          const physical=v.scope==='physical', rat=String(v.rat).toUpperCase(), next=(physical?source:rules).map(item=>({...item}))
          const indices=next.map((row,i)=>row.rat===rat?i:-1).filter(i=>i>=0)
          let enabled=schedule.enabled
          if(v.action==='power'){
            if(physical){
              if(v.enabled || !window.confirm('本机停用此制式的物理锁需要清除此制式的列表。确定清除？'))return false
              for(const i of indices.reverse())next.splice(i,1)
            }else enabled=v.enabled===true
          }else{
            const idx=v.index==null?undefined:indices[v.index-1]
            if(v.index!=null && idx===undefined)throw new Error('小区已变化，请刷新')
            if(v.action==='remove' && idx!==undefined)next.splice(idx,1)
            else if(v.action==='save'){
              if(!['LTE','NR'].includes(rat) || !Number.isInteger(v.item?.arfcn) || !Number.isInteger(v.item?.pci))throw new Error('本机需要已知频点与 PCI')
              const item:Fields={rat,arfcn:v.item.arfcn,pci:v.item.pci}
              if(!physical){
                const used=new Set(next.map(r=>r.id));let n=1;while(used.has('r'+n))n++
                item.id=idx===undefined?'r'+n:next[idx]!.id
                const plan=v.item.schedule
                item.all_day=plan.all_day;item.days=plan.all_day?(idx===undefined?[1,2,3,4,5,6,7]:next[idx]!.days):plan.days
                item.start=plan.all_day?'':plan.start;item.end=plan.all_day?'':plan.finish
              }
              if(idx===undefined)next.push(item);else next[idx]=item
            }else throw new Error('本机不支持此规则操作')
          }
          if(physical){
            if(c.list?.source!=='accepted' || !Array.isArray(c.list.cells))throw new Error('尚未取得已接受的完整小区列表')
            confirmed(await native('rg500l.mobile','set_cells',{cells:next.map(({rat,arfcn,pci})=>({rat,arfcn,pci})),confirm:true}))
          }else confirmed(await native('rg500l.mobile','cell_schedule_set',{rules:next,enabled,revision:schedule.revision,confirm:true}))
        }else throw new Error('本机不支持此锁定操作')
        status.value=(await read()).state;return true
      })
    }catch(e){feedback.value=e instanceof Error?e.message:String(e);return false}finally{pending.value=undefined}
  }
  return {status,config,stamp,feedback,connected,busy:computed(()=>!!pending.value),scanning:computed(()=>pending.value==='locks.scan'),pending,run,refresh}
}
