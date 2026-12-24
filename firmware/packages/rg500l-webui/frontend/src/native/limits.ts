import { canCall } from '../rpc'
import { native, confirmed, rows, requireRevision, type Fields } from './core'

export async function limits(method:string,p:Fields) {
  const object='rg500l.ratelimit'
  if(method==='save'){
    if(!Array.isArray(p.rules))throw new Error('无效的限速配置')
    const rules=p.rules.map((r:Fields)=>{
      if(r.enabled!==true)throw new Error('此设备支持全局开关和规则时段，不支持单条保留停用')
      if(r.name && r.name!==r.hint)throw new Error('本机按 MAC 和接口保存规则，不支持写入设备备注')
      if(!['lan','usb'].includes(r.network))throw new Error('请选择 LAN 或 USB 接口')
      const all=r.schedule.all_day
      return {network:r.network,mac:String(r.mac).trim().replaceAll('-',':').toLowerCase(),up_kbit:r.upload,down_kbit:r.download,
        days:all?[]:r.schedule.days,start:all?'':r.schedule.start,end:all?'':r.schedule.finish}
    })
    confirmed(await native(object,'save',{revision:p.expected_revision,enabled:p.enabled,rules,confirm:true}))
  }else if(method!=='status')throw new Error('不支持此限速操作')
  const [s,hints,writable]=await Promise.all([native(object,'status'),native('luci-rpc','getHostHints').catch(()=>({} as Fields)),canCall(object,'save')])
  requireRevision(typeof s.revision,'string')
  const clients=Object.entries(hints).map(([mac,hint])=>({mac:mac.toLowerCase(),name:hint.name??''}))
  const byMac=new Map(clients.map(c=>[c.mac,c.name]))
  const rules=rows(s.rules).map((r,i)=>({id:String(i),name:byMac.get(r.mac)??'',hint:byMac.get(r.mac)??'',network:r.network,mac:r.mac,enabled:true,
    upload:r.up_kbit,download:r.down_kbit,schedule:{all_day:r.days.length===0,days:r.days,start:r.start,finish:r.end}}))
  const states=Object.fromEntries(rows(s.rules).map((r,i)=>[String(i),!s.enabled?'disabled':r.active===true?'active':r.active===false?'scheduled':s.state==='waiting_clock' && r.days?.length?'clock_waiting':'']))
  return {available:writable,reason:writable?'':'本账号没有限速设置权限',applied:['active','disabled','idle','waiting_clock'].includes(s.state),
    states,clients,config:{revision:s.revision,enabled:s.enabled,rules},error:s.error??''}
}
