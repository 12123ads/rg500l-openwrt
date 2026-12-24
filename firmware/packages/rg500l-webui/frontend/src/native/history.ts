import { historyMetricIds, type HistoryMetricId, type HistoryPoint, type NetworkMode, type HistoryValue } from '../data/deviceHistory'
import { native, rows, number, type Fields } from './core'

const slot=30000
export async function history(p:Fields, signal:AbortSignal) {
  const [s,info,schedule]=await Promise.all([native('rgstats','status',{},signal),native('system','info',{},signal),native('rg500l.mobile','cell_schedule',{},signal)])
  if(![3600,21600,86400,604800].includes(p.range_seconds) || !Number.isInteger(info.unixtime))throw new Error('历史记录区间无效')
  const end=Math.floor(info.unixtime*1000/slot)*slot+slot,start=end-p.range_seconds*1000
  const step=Math.ceil(p.range_seconds/30/360)*slot
  const bins=new Map<number,Map<number,Fields>>(), supported=new Set<HistoryMetricId>()
  let latest:number|null=null
  for(const sample of rows(s.samples)){
    const stamp=number(sample.time)
    if(stamp===null)continue
    latest=Math.max(latest??0,stamp*1000)
    const time=Math.floor(stamp*1000/slot)*slot
    if(time<start || time>=end)continue
    const first=start+Math.floor((time-start)/step)*step
    if(!bins.has(first))bins.set(first,new Map())
    bins.get(first)!.set(time,sample)
  }
  const points:HistoryPoint[]=[]
  for(const [first,bucket] of [...bins].sort((a,b)=>a[0]-b[0])){
    const last=Math.min(end,first+step),expected=(last-first)/slot,values={} as Record<HistoryMetricId,HistoryValue>
    const counts={LTE:0,NR:0,NSA:0,unknown:expected-bucket.size}, observations=new Map<string,number[]>()
    const physical=new Set<string>()
    function add(id:HistoryMetricId,value:unknown,scale=1){
      const n=number(value)
      if(n===null)return
      supported.add(id)
      if(!observations.has(id))observations.set(id,[])
      observations.get(id)!.push(n/scale)
    }
    for(const sample of bucket.values()){
      const mode=({'7':'LTE','11':'NR','13':'NSA'} as Record<string,NetworkMode>)[sample.rat]
      counts[mode??'unknown']++
      add('soc_max',sample.soc_mc,1000)
      for(const c of rows(sample.cells).filter(c=>c.role==='serving')){
        const rat=c.rat==='NR'?'nr':c.rat==='LTE'?'lte':null
        if(!rat)continue
        physical.add(rat+'/'+c.arfcn+'/'+c.pci)
        for(const key of ['rsrp','rsrq','sinr'] as const)add(`${rat}_${key}`,c[key])
      }
    }
    for(const id of historyMetricIds){
      const list=observations.get(id)??[],n=list.length
      values[id]={min:n?Math.min(...list):null,max:n?Math.max(...list):null,mean:n?list.reduce((a,b)=>a+b,0)/n:null,
        count:n,expected,complete:n===expected && (!/^(?:lte|nr)_/.test(id)||physical.size===1)}
    }
    const mode=(['LTE','NR','NSA'] as const).find(k=>counts[k]===expected)??null
    points.push({start_ms:first,end_ms:last,expected,samples:bucket.size,segment:'history',radio_segment:physical.size===1?[...physical][0]!:null,
      network_mode:mode,mode_counts:counts,values})
  }
  const trusted=schedule.clock?.trusted===true
  return {schema_version:1,status:s.ready?points.length?'ok':'empty':'unavailable',reason:trusted?null:'clock_untrusted',server_time_ms:info.unixtime*1000,
    latest_sample_ms:latest,sampling:{interval_seconds:30,retention_days:0.5},storage:{status:s.ready?'ready':'unavailable',reason:null},clock:{trusted},
    capabilities:{soc_frequency:false,temperatures:supported.has('soc_max')?['soc_max']:[],cellular:points.some(p=>p.mode_counts.unknown<p.expected)},
    range:{from_ms:start,to_ms:end,step_ms:step},supported:[...supported],points}
}
