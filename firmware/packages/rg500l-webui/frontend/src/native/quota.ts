import type { QuotaSummary, QuotaState, QuotaConfig } from '../data/quota'
import { call } from '../rpc'
import { native, section, number, revision, requireRevision, editUci, diff, type Fields } from './core'

function bytes(v:unknown) {const n=number(v);return n!==null && Number.isSafeInteger(n) && n>=0?n:undefined}
function pair(s:Fields|null,rxKey:string,txKey:string) {
  const rx=bytes(s?.[rxKey]), tx=bytes(s?.[txKey])
  return s?.ready===true && rx!==undefined && tx!==undefined && Number.isSafeInteger(rx+tx)?rx+tx:undefined
}
// period_rx/period_tx describe a named billing period. An unknown period is
// not a measured zero and must stay blank.
const monthly=(s:Fields|null)=>typeof s?.period==='string' && s.period ? pair(s,'period_rx','period_tx') : undefined
// boot_rx/boot_tx are the only boot-scoped counters. They stay absent when the
// backend cannot prove the interval; rx/tx or interface counters never stand in.
const bootUsed=(s:Fields|null)=>pair(s,'boot_rx','boot_tx')
// The read method reports meter readiness and the native gate in its payload.
export async function readQuota(signal?: AbortSignal) {
  const q=await call<Fields>('rgstats','quota',{},signal)
  if(typeof q?.enabled!=='boolean' || typeof q.ok!=='boolean' ||
     !['open','hold','unknown'].includes(q.gate) || !['open','hold','unknown'].includes(q.quota_gate))
    throw new Error(q?.error || '流量服务暂不可用')
  return q
}
// Plan and status are settled independently: a quota RPC failure must not hide
// usage already obtained from rgstats.status, and vice versa.
export function quotaData(q:Fields|null, s:Fields|null):QuotaSummary|null {
  const plan=q && typeof q.enabled==='boolean'?q:null
  const month=monthly(s), boot=bootUsed(s)
  if(!plan && month===undefined && boot===undefined)return null
  const enabled=plan?.enabled===true
  return {enabled, plan_type:plan?.mode==='once'?'one_time':'monthly', month_used_bytes:month,
    ...(boot!==undefined?{boot_used_bytes:boot}:{}),
    used_bytes:bytes(plan?.used) ?? (enabled ? NaN : month ?? NaN),limit_bytes:bytes(plan?.bytes) ?? NaN,
    remaining_bytes:bytes(plan?.remaining) ?? NaN,warn_bytes:bytes(plan?.warn_bytes)??NaN,
    cutoff_active:plan?(plan.quota_gate==='hold' || (plan.gate==='hold' && plan.quota_gate!=='open')):false,
    stage:plan?(plan.over===true?'limit':plan.warning===true?'warning':plan.enabled && plan.over!==false?'unknown':'normal'):'unknown'}
}
export function quotaApi() {
  const version=revision()
  async function read() {
    const [q,s,c]=await Promise.all([readQuota(),native('rgstats','status',{summary:true}),section('rg500l','quota')])
    const config:QuotaConfig={enabled:c.enabled==='1',plan_type:c.mode==='once'?'one_time':'monthly',limit_bytes:bytes(c.bytes)??0,
      warn_bytes:bytes(c.warn_bytes)??0,alert_phone:c.alert==='1'?c.alert_number??'':'',sms_lang:c.alert_lang==='en'?'en':'zh-CN'}
    const summary=quotaData(q,s)
    if(!summary)throw new Error('流量服务暂不可用')
    const day=s.billing
    const state:QuotaState={revision:version([c,q.period,day]),config,
      reset_policy:Number.isInteger(day) && day>=1 && day<=31?String(day):'',
      usage:{...summary,available:s.ready===true && q.ok,estimated:q.gap!=null && q.gap!=='none',
        clock_ready:q.clock==='ok' || (!q.enabled && !!s.period),storage_ok:s.persistent===true && q.error!=='storage',
        override_active:q.exempt===true,pending:q.network==='pending' || q.error==='waiting',warning_status:q.warn_notice??'',error:q.error??''}}
    return {q,c,state}
  }
  return async function(method:string,p:Fields) {
    const {q,c,state}=await read()
    if(method==='traffic.get')return state
    requireRevision(state.revision,p.revision)
    if(method==='traffic.config.set'){
      const v=p.config as QuotaConfig
      if(!v || !['monthly','one_time'].includes(v.plan_type) || !Number.isSafeInteger(v.limit_bytes) || v.limit_bytes<1 ||
        !Number.isSafeInteger(v.warn_bytes) || v.warn_bytes<0 || v.warn_bytes>v.limit_bytes)throw new Error('流量阈值无效')
      if(v.alert_phone && !/^\+[0-9]{3,15}$/.test(v.alert_phone))throw new Error('提醒号码需要国际区号')
      if(v.sms_lang==='ja' && (v.alert_phone || state.config.sms_lang!==v.sms_lang))throw new Error('此设备短信提醒支持中文和英文')
      const used=v.plan_type==='monthly'?state.usage.month_used_bytes:q.mode==='once'?bytes(q.used):undefined
      if(v.enabled && used!==undefined && used>=v.limit_bytes && !p.confirm_over_limit)throw Object.assign(new Error('当前用量已达到此上限'),{code:-32012})
      const mapped:Fields={}
      if(v.enabled!==state.config.enabled)mapped.enabled=v.enabled?'1':'0'
      if(v.limit_bytes!==state.config.limit_bytes)mapped.bytes=v.limit_bytes
      if(v.warn_bytes!==state.config.warn_bytes)mapped.warn_bytes=v.warn_bytes
      if(v.plan_type!==state.config.plan_type)mapped.mode=v.plan_type==='one_time'?'once':'monthly'
      if(v.alert_phone!==state.config.alert_phone){mapped.alert=v.alert_phone?'1':'0';if(v.alert_phone)mapped.alert_number=v.alert_phone}
      if(v.sms_lang!==state.config.sms_lang)mapped.alert_lang=v.sms_lang==='en'?'en':'zh'
      await editUci([{config:'rg500l',section:'quota',values:diff(c,mapped)}])
    }else if(method==='traffic.calibrate' || method==='traffic.resume'){
      if(!q.enabled || !Number.isInteger(q.revision) || !q.period)throw new Error('当前账期未准备好')
      await native('rgstats',method==='traffic.calibrate'?'quota_calibrate':'quota_resume',{mode:q.mode,period:q.period,
        revision:q.revision,confirm:true,...(method==='traffic.calibrate'?{used:String(p.bytes)}:{})})
    }else throw new Error('本机不支持此配额操作')
    return (await read()).state
  }
}
