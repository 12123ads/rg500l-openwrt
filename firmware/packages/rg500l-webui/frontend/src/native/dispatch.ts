import { RpcError, call, canCall } from '../rpc'
import { native, radio, rows, unavailable, type Fields } from './core'
import { deviceApi } from './device'
import { quotaApi } from './quota'
import { serviceApi } from './services'
import { cellularApi } from './cellular'
import { limits } from './limits'
import { smsApi } from './sms'
import { history } from './history'
import { apWifiApi } from './apWifi'
import { boardId } from './telemetry'

export interface Adapter {request(url:URL,request:Request):Promise<Response>;close():void}
export function makeAdapter(user:string):Adapter {
  const device=deviceApi(),traffic=quotaApi(),services=serviceApi(user),cell=cellularApi(),sms=smsApi()
  const apWifi=apWifiApi()
  const lifetime=new AbortController()
  let moduleInfo:Fields|undefined,imeiInfo:Fields|undefined,snInfo:Fields|undefined
  async function about(signal:AbortSignal){
    const b=await device.identity()
    if(!moduleInfo?.manufacturer && await canCall('rgmodule','info'))moduleInfo=await radio(()=>native('rgmodule','info'),signal)
    if(!snInfo?.sn && await canCall('rgmodule','sn'))snInfo=await radio(()=>call<Fields>('rgmodule','sn'),signal)
    if(!imeiInfo && await canCall('rgmodule','imei'))imeiInfo=await radio(()=>native('rgmodule','imei'),signal)
    const [mounts,lan]=await Promise.all([native('luci','getMountPoints').catch(()=>({} as Fields)),native('network.device','status',{name:'br-lan'}).catch(()=>({} as Fields))])
    const storage:Fields={}
    for(const path of ['/overlay','/data']){
      const m=rows(mounts.result).find(v=>v.mount===path)
      if(m?.size>0 && m?.free>=0)storage[path.slice(1)]={path,state:'ok',mounted:true,total_bytes:m!.size,free_bytes:m!.free,used_bytes:m!.size-m!.free}
      else if(Array.isArray(mounts.result))storage[path.slice(1)]={path,state:'not_mounted',mounted:false}
    }
    return {manufacturer:moduleInfo?.manufacturer,sn:snInfo?.sn,model:b.model,module_model:moduleInfo?.model,version:b.release?.description,baseband:moduleInfo?.revision,
      firmware_build_time:b.release?.builddate?new Date(Number(b.release.builddate)*1000).toISOString():null,imei:imeiInfo?.imei,mac:lan.macaddr,storage}
  }
  async function system(method:string,p:Fields){
    if(method==='system.clock.set'){
      if(!p.confirm||!Number.isSafeInteger(p.epoch))throw new Error('请选择有效时间并确认')
      await native('luci','setLocaltime',{localtime:p.epoch})
      const read=await native('luci','getUnixtime')
      if(Math.abs(read.result-p.epoch)>5)throw new Error('设备时间未确认')
    }else if(method!=='system.status' && method!=='system.reboot')return unavailable('IPK 安装协议')
    const [t,s,boot]=await Promise.all([native('luci','getUnixtime'),native('rg500l.mobile','cell_schedule'),
      native('file','read',{path:'/proc/sys/kernel/random/boot_id'}).catch(()=>({} as Fields))])
    const state={phase:'idle',boot_token:String(boot.data??'').trim(),chunk_size:0,capabilities:{ipk:false,clock:{epoch:t.result,trusted:s.clock?.trusted===true,source:s.clock?.source}}}
    if(method==='system.reboot'){
      if(!p.confirm||!state.boot_token)throw new Error('未取得本次启动状态或确认')
      await call('system','reboot')
      return {...state,kind:'reboot',phase:'rebooting',previous_boot_token:state.boot_token}
    }
    return state
  }
  async function dispatch(endpoint:string,m:string,p:Fields,signal:AbortSignal){
    switch(endpoint){
      case 'device':if(m==='device.capabilities.get')return device.capabilities();break
      case 'usb':return device.usb(m,p)
      case 'auxiliary':return device.auxiliary(m,p)
      case 'led':return device.led(m,p)
      case 'qos':return limits(m,p)
      case 'traffic':return traffic(m,p)
      case 'cellular-advanced':return cell(m,p)
      case 'messages':return sms(m,p,signal)
      case 'upnp':return services.upnp(m,p)
      case 'access':return services.access(m,p)
      case 'system':return system(m,p)
      case 'history':if(m==='history.get')return history(p,signal);break
      case 'about':if(!m)return about(signal);break
      case 'toolbox':
        if(m==='toolbox.list')return {schema_version:1,plugins:[],rejected:0,luci:Number(location.port)||(location.protocol==='https:'?443:80)}
        return unavailable('39Wrt 工具箱插件服务')
      case 'wifi':
        if ((await device.identity()).board_name === boardId) return apWifi(m, p.scope, signal)
        if(m==='wifi.index'){
          const devices=await native('iwinfo','devices')
          if(Array.isArray(devices.devices) && !devices.devices.length)throw new Error('本机没有本地无线 AP')
        }
        return unavailable('39Wrt 无线配置接口')
      case 'calls':case 'callaudio':case 'voicemail':return unavailable('网页通话服务')
      case 'wireless-adb':return unavailable('无线 ADB 控制')
      case 'terminal':return unavailable('任意 AT 指令通道')
      case 'modem-upgrade':case 'raw1-restore':case 'fhdata-restore':return unavailable('此机型专用分区操作')
      default:return unavailable('接口 '+endpoint)
    }
    return unavailable('操作 '+m)
  }
  return {close:()=>lifetime.abort(),async request(url,request){
    const endpoint=url.pathname.split('/').pop()!
    let id:unknown=null
    try{
      if(request.method!=='POST')return unavailable('该读取方式')
      request.signal.throwIfAborted();lifetime.signal.throwIfAborted()
      const signal=AbortSignal.any([request.signal,lifetime.signal])
      const body=request.headers.get('Content-Type')?.includes('application/json')?await request.json():{}
      id=body.id??null
      const result=await dispatch(endpoint,body.method??'',body.params??{},signal)
      signal.throwIfAborted()
      return Response.json({jsonrpc:'2.0',id,result})
    }catch(error){
      if(error instanceof RpcError && error.code===401 || error instanceof DOMException && error.name==='AbortError')throw error
      return Response.json({jsonrpc:'2.0',id,error:{code:error instanceof RpcError?error.code:(error as Fields)?.code??-32004,message:error instanceof Error?error.message:'设备接口不可用'}})
    }
  }}
}
