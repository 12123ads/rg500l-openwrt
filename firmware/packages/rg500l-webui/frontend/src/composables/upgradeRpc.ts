import type { ReleaseNotes } from './releaseNotes'
import { call, canCall, uploadFirmware } from '../rpc'
import { native, type Fields } from '../native/core'
import { sessionUser } from './useAuth'
export interface UpgradeState {
  notes?: ReleaseNotes; current_notes?: ReleaseNotes
  phase: 'idle' | 'uploading' | 'validating' | 'ready' | 'starting' | 'upgrading' | 'error'
  id?: string; name?: string; size?: number; received?: number; sha256?: string; error?: string
  boot_token?: string; keep_config?: boolean; max_size: number; chunk_size: number; started?: number
}
export class UpgradeError extends Error { constructor(message: string, public status = 200) { super(message) } }
let current:UpgradeState|undefined, owner=''
function target(id:string) { return '/tmp/rg500l-webui-'+id+'.bin' }
async function imageTest(path:string,keep:boolean) {
  const result=await native('system','validate_firmware_image',{path})
  if(result.valid!==true || (keep && result.allow_backup!==true))throw new UpgradeError('当前设备未通过标准固件校验或不允许保留配置')
  const test=await native('file','exec',{command:'/sbin/sysupgrade',params:['--test',path]})
  if(test.code!==0)throw new UpgradeError('标准 sysupgrade 测试未通过')
}
export async function upgradeRpc(method:string,params:Fields={},signal?:AbortSignal):Promise<UpgradeState> {
  signal?.throwIfAborted()
  if(owner!==sessionUser.value){owner=sessionUser.value;current=undefined}
  if(!owner)throw new UpgradeError('请先登录',401)
  if(method==='status' || method==='begin'){
    if(method==='status' && current)return {...current}
    if(method==='begin' && current?.id)throw new UpgradeError('请先移除上次暂存的文件')
    if(!await canCall('system','validate_firmware_image') || !await canCall('file','exec'))throw new UpgradeError('本账号没有标准固件升级权限',403)
    const info=await native('system','info')
    const max=Number(info.tmp?.avail)*1024
    if(!Number.isSafeInteger(max)||max<=0)throw new UpgradeError('无法核对固件暂存空间')
    const idle:UpgradeState={phase:'idle',max_size:max,chunk_size:max}
    if(method==='status')return idle
    if(!Number.isSafeInteger(params.size)||params.size<1024||params.size>max)throw new UpgradeError('暂存空间不足或固件大小无效')
    const id=Array.from(crypto.getRandomValues(new Uint8Array(16)),n=>n.toString(16).padStart(2,'0')).join('')
    const boot=await native('file','read',{path:'/proc/sys/kernel/random/boot_id'})
    current={...idle,id,phase:'uploading',name:String(params.name),size:params.size,received:0,keep_config:params.keep_config===true,boot_token:String(boot.data).trim()}
    return {...current}
  }
  if(!current?.id || params.id!==current.id)throw new UpgradeError('暂存任务已失效')
  const path=target(current.id)
  if(method==='remove'){
    if(current.phase==='starting'||current.phase==='upgrading')throw new UpgradeError('正在升级')
    if(current.received || current.sha256)await call('file','remove',{path})
    const idle:UpgradeState={phase:'idle',max_size:current.max_size,chunk_size:current.chunk_size}
    current=undefined;return idle
  }
  if(!current.sha256 || current.received!==current.size)throw new UpgradeError('上传尚未确认')
  if(method==='validate' || method==='start'){
    if(method==='start' && (current.phase!=='ready'||params.confirm!==true))throw new UpgradeError('请确认已验证的固件')
    await imageTest(path,current.keep_config===true)
    const sum=await native('file','exec',{command:'/usr/bin/sha256sum',params:[path]})
    if(sum.code!==0 || sum.stdout?.split(/\s+/)[0]!==current.sha256)throw new UpgradeError('暂存固件已变化，请重新上传')
    if(method==='validate'){current.phase='ready';return {...current}}
    current.phase='starting';current.started=Date.now()
    // A disconnect after admission is ambiguous. The starting state prevents
    // a repeat; the page reconciles through the next authenticated boot token.
    const args=current.keep_config?[path]:['-n',path]
    const result=await call<Fields>('file','exec',{command:'/sbin/sysupgrade',params:args})
    if(result.code!==0){current.phase='error';throw new UpgradeError('设备未执行系统升级')}
    current.phase='upgrading';return {...current}
  }
  throw new UpgradeError('不支持此升级操作')
}
export async function uploadChunk(id:string,offset:number,body:Blob,signal?:AbortSignal,progress?:(loaded:number)=>void):Promise<UpgradeState>{
  const task=current
  if(!task || owner!==sessionUser.value || id!==task.id || task.phase!=='uploading' || offset!==0 || body.size!==task.size)
    throw new UpgradeError('本机需要一次完整的固件上传')
  try {
    const result=await uploadFirmware(target(id),body,signal,progress)
    task.received=result.size;task.sha256=result.sha256sum
  }catch(error){
    task.phase='error'
    // Only remove the unique path generated for this very upload.
    await call('file','remove',{path:target(id)}).catch(()=>undefined)
    throw error
  }
  return {...task}
}
