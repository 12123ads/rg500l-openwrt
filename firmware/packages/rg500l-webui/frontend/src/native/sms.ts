import { canCall } from '../rpc'
import { native, confirmed, rows, radio, type Fields } from './core'
import type { SmsMessage, Conversation } from '../composables/messagesRpc'

const mobile='rg500l.mobile'
export const nativeId=/^g[1-9]\d*-[a-f0-9]{32}-[a-f0-9]{16}$/
const method=(name:string,p:Fields={})=>native(mobile,name,p)
function smsRow(item:Fields):SmsMessage {
  const legacy=typeof item.time==='string'?Date.parse(item.time.replace(/^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d) ([-+]\d\d:\d\d)$/,'$1T$2$3')):NaN
  const stamp=typeof item.epoch==='number'?item.epoch*1000:legacy
  const incoming=item.direction==='incoming'
  const status=incoming?'received':({accepted:'sent',done:'sent',failed:'failed',cancelled:'failed',sending:'sending',queued:'queued'} as Record<string,SmsMessage['status']>)[item.status]??'unknown'
  return {id:item.id,address:item.number,body:item.text,direction:item.direction,status,timestamp:Number.isFinite(stamp)?stamp:null,unread:incoming && !item.read,
    segments:item.parts,sent_parts:Array.isArray(item.results)?item.results.filter((r:string)=>r==='accepted').length:undefined}
}
export function smsApi() {
  let messages:SmsMessage[]=[], card:Fields|undefined, capacity:Fields|undefined, center:Fields|undefined
  let permissions:Record<string,boolean>|undefined, caps:Fields|undefined, revision:number|undefined
  let conversations:Conversation[]=[],cardError=''
  async function index(readCard:boolean,signal:AbortSignal) {
    if(!permissions) {
      const names=['send','send_generation','send_status','send_list','send_ack','sms','smsc','sms_store','archive','archive_read','archive_delete','sms_delete']
      const grants=await Promise.all(names.map(name=>canCall(mobile,name)))
      permissions=Object.fromEntries(names.map((name,i)=>[name,grants[i]]))
    }
    caps=await method('capabilities')
    if(readCard) await radio(async()=>{
      signal.throwIfAborted()
      cardError=''
      if(permissions!.sms && caps!.ril)try {card=await method('sms');if(card.archive?.error)cardError='卡箱归档未确认'}catch(e){card=undefined;cardError=e instanceof Error?e.message:'卡箱未读取'}
      signal.throwIfAborted()
      if(permissions!.smsc && caps!.ril)center=await method('smsc').catch(()=>undefined)
      signal.throwIfAborted()
      if(permissions!.sms_store && caps!.ril)capacity=await method('sms_store').catch(()=>undefined)
    },signal)
    if(!permissions.archive && !card)throw new Error(cardError || '本账号没有可读取的短信箱')
    const readArchive=(limit:number,offset:number)=>permissions!.archive?method('archive',{query:'',peer:'',limit,offset}):
      Promise.resolve({total:card!.messages.length,revision:undefined,messages:card!.messages.slice(offset,offset+limit).map((m:Fields)=>({...m,parts:m.parts?.length,direction:'incoming',read:true}))} as Fields)
    // A one-row probe obtains the native revision without recopying every
    // message on each poll. Missing revisions never qualify for cache reuse.
    let page=await readArchive(1,0)
    if(!Number.isInteger(page.total)||!Array.isArray(page.messages))throw new Error('短信归档格式无效')
    if(!Number.isSafeInteger(page.revision) || page.revision!==revision || page.total!==messages.length){
      if(page.total>1)page=await readArchive(100,0)
      const all=[...page.messages]
      while(all.length<page.total){
        signal.throwIfAborted()
        const next=await readArchive(100,all.length)
        if(next.revision!==page.revision || next.total!==page.total || !next.messages?.length)throw new Error('归档已变化，请刷新')
        all.push(...next.messages)
      }
      signal.throwIfAborted()
      messages=all.map(smsRow);revision=page.revision
      const peers=new Map<string,Conversation>()
      for(const [seq,m] of messages.entries()){
        let c=peers.get(m.address)
        if(!c){c={address:m.address,preview:m.body,timestamp:m.timestamp,sequence:messages.length-seq,count:0,unread:0,last_status:m.status};peers.set(m.address,c)}
        c.count++;if(m.unread)c.unread++
      }
      conversations=[...peers.values()]
    }
    const can_send=caps.ril===true && caps.send===true && caps.sms_send_operations===true && permissions.send && permissions.send_generation && permissions.send_status
    return {operation_epoch:'',sim:'device-archive',instance:'rg500l',revision,available:true,can_send,state:'ready',read_warning:cardError,
      smsc:center?.address??'',smsc_supported:!!center,smsc_writable:false,used:capacity?.used,capacity:capacity?.max,
      storage_full:capacity && capacity.max>0 && capacity.used>=capacity.max,conversations,message_count:messages.length}
  }
  return async function(methodName:string,p:Fields,signal:AbortSignal) {
    switch(methodName){
      case 'sms.state':return index(p.read_card===true,signal)
      case 'sms.history':{
        const list=messages.filter(m=>m.address===p.address)
        const offset=p.before ? list.findIndex(m=>m.id===p.before)+1 : 0
        if(p.before && offset===0)throw new Error('归档已变化，请刷新')
        return {messages:list.slice(offset,offset+50).reverse(),has_more:offset+50<list.length,revision}
      }
      case 'sms.mark_read':return confirmed(await method('archive_read',{ids:p.ids,read:true}))
      case 'sms.generation':return confirmed(await method('send_generation'))
      case 'sms.send':{
        if(!nativeId.test(p.operation_id))throw new Error('无效的发送操作号')
        const r=confirmed(await method('send',{operation:p.operation_id,number:p.address,text:p.body,confirm:true}))
        if(r.operation!==p.operation_id)throw new Error('设备未确认操作号')
        return r
      }
      case 'sms.operation':{
        if(!nativeId.test(p.operation_id))throw new Error('无效的发送操作号')
        const r=confirmed(await method('send_status',{operation:p.operation_id}))
        if(r.operation!==p.operation_id)throw new Error('设备未确认操作号')
        return {id:r.operation,kind:'send',status:({done:'done',failed:'failed',cancelled:'failed',queued:'queued',sending:'running'} as Fields)[r.status]??'unknown',
          error:r.error || (r.status==='unknown'?'发送结果未知':'')}
      }
      case 'sms.delete':{
        const expected=messages.filter(m=>m.address===p.address).map(m=>m.id)
        if(!expected.length || expected.length!==p.count || revision!==p.revision)throw new Error('会话已变化，请重新确认')
        // Delete only the records printed in the confirmation; never consume a
        // later arrival or an entire unseen peer archive via a broad predicate.
        if(!permissions?.archive_delete)throw new Error('本账号无短信删除权限')
        if(card && (card.truncated || card.skipped || card.pending?.some((m:Fields)=>m.number===p.address)))throw new Error('本次卡箱读取不完整，无法确认会话范围')
        const parts=rows(card?.messages).filter(m=>m.number===p.address && expected.includes(m.id)).flatMap(m=>rows(m.parts))
        if(parts.length) {
          if(!permissions.sms_delete || !caps?.sms_delete)throw new Error('本账号无卡上删除权限')
          if(!parts.every(p=>Number.isInteger(p.id)&&p.id>0&&typeof p.fingerprint==='string'&&/^[0-9a-f]+$/i.test(p.fingerprint)))throw new Error('SIM 槽位读回不完整')
          const result=await radio(()=>method('sms_delete',{messages:parts,confirm:true}),signal)
          if(!result.ok || result.results?.some((r:Fields)=>r.status!=='deleted'))throw new Error('部分卡上记录未确认删除，请重新读取卡箱')
        }
        // Native archive_delete caps per-call IDs. Stop at the first mismatch.
        for(let i=0;i<expected.length;i+=32) {
          const ids=expected.slice(i,i+32),r=confirmed(await method('archive_delete',{ids,all:false,peer:p.address,confirm:true}))
          if(r.deleted!==ids.length)throw new Error('部分归档未确认删除，请重新读取')
        }
        return {deleted:expected.length}
      }
      default:throw new Error(methodName==='sms.smsc.set'?'本机的 Web 接口只支持读取短信中心':'本机不支持此短信操作')
    }
  }
}
