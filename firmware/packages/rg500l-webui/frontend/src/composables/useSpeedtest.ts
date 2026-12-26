import { computed, onBeforeUnmount, ref } from 'vue'
import { native, number, section, type Fields } from '../native/core'
import { canCall } from '../rpc'

export interface SpeedNode {id:string;name:string;city:string;country:string;sponsor:string;source:string;host:string}
export interface SpeedResult {latency:number|null;jitter:number|null;download:number|null;upload:number|null}
export interface SpeedSample {phase:string;t:number;mbps:number}
export interface NodeList {nodes:SpeedNode[];loading:boolean;warnings:string[];query:string}
interface SpeedInfo {available:boolean;lan:boolean;wan:boolean;seconds:number;address?:string;reason?:string}
const blank=():SpeedResult=>({latency:null,jitter:null,download:null,upload:null})
// The runner reports a stop it did not fail with as `last_error: stopped`.
class Stopped extends Error {}
// The CLI streams `ping`, `download` and `upload`; the page's latency step
// shows the ping stage, and anything before it is still node selection.
export function phaseStep(value:unknown){
  return value==='ping'?'latency':value==='download'||value==='upload'||value==='latency'?value:'selecting'
}
const node=(name:string,host:string):SpeedNode=>({id:name,name,host,city:'',country:'',sponsor:'',source:'librespeed'})

export async function speedRpc<T>(method:string,p:Fields={}):Promise<T>{
  if(method!=='speedtest.nodes')throw new Error('本机不支持此测速请求')
  const cfg=await native('librespeed','config')
  const nodes:SpeedNode[]=cfg.server && cfg.server!=='auto'?[node(cfg.server,'')]:[]
  return {nodes:nodes.filter(v=>v.name.toLowerCase().includes(String(p.query??'').toLowerCase())),loading:false,
    query:p.query,warnings:['本机使用已配置的测速节点']} as T
}
function pause(ms:number,signal:AbortSignal){
  return new Promise<void>((resolve,reject)=>{
    signal.throwIfAborted()
    const cancel=()=>{clearTimeout(timer);reject(new DOMException('Aborted','AbortError'))}
    const timer=setTimeout(()=>{signal.removeEventListener('abort',cancel);resolve()},ms)
    signal.addEventListener('abort',cancel,{once:true})
  })
}
export function useSpeedtest(){
  const info=ref<SpeedInfo>(),error=ref(''),wanError=ref(''),busy=ref(false),segment=ref<'lan'|'wan'>('lan'),phase=ref('idle'),state=ref('idle')
  const lan=ref(blank()),wan=ref(blank()),rate=ref(0),progress=ref<number|null>(null),lanSamples=ref<SpeedSample[]>([]),wanSamples=ref<SpeedSample[]>([]),selectedNode=ref<SpeedNode>()
  let run:AbortController|undefined,owned:{pid:number;started:number}|undefined,closing=false
  async function refresh(){
    try{
      const permitted=await canCall('librespeed','start')
      const cfg=await section('librespeed-go','config').catch(()=>({} as Fields)), iface=await native('network.interface.lan','status')
      const bind=iface['ipv4-address']?.[0]?.address, secure=cfg.enable_tls==='1'
      const enabled=cfg.enabled==='1' && !!bind && cfg.bind_address===bind
      const reason=!enabled?'LAN 测速服务未启用':!secure && location.protocol==='https:'?'本页为 HTTPS，LAN 测速服务未配置 TLS':''
      const port=Number(cfg.listen_port??8989),base=String(cfg.url_base??'').replace(/^\/+|\/+$/g,'')
      const u=new URL(location.href);u.protocol=secure?'https:':'http:';u.port=String(port);u.pathname='/'+(base?base+'/':'');u.search='';u.hash=''
      info.value={seconds:6,wan:permitted,lan:enabled&&!reason,available:permitted || enabled&&!reason,address:u.href,reason}
      error.value=info.value.available?'':reason||'service_unavailable'
    }catch(e){error.value=e instanceof Error?e.message:'service_unavailable'}
  }
  async function stopOwned(){
    const job=owned;owned=undefined
    if(!job)return
    const s=await native('librespeed','status')
    if(s.running && s.pid===job.pid && s.started===job.started)await native('librespeed','stop')
  }
  async function internet(signal:AbortSignal){
    segment.value='wan';phase.value='selecting'
    const cfg=await native('librespeed','config')
    if(!cfg.interface)throw new Error('interface_unavailable')
    signal.throwIfAborted()
    const receipt=await native('librespeed','start',{interface:cfg.interface})
    if(receipt.started!==true)throw new Error('service_unavailable')
    const admission=await native('librespeed','status')
    if(!admission.running || !admission.pid || !admission.started)throw new Error('无法确认本次测速任务')
    owned={pid:admission.pid,started:admission.started}
    const started=admission.started, deadline=performance.now()+240000
    for(;;){
      await pause(1000,signal)
      const s=await native('librespeed','status')
      if(!s.running){
        owned=undefined
        if(signal.aborted || s.last_error==='stopped')throw new Stopped()
        if(s.last_error)throw new Error(s.last_error)
        const r=await native('librespeed','result')
        if(r.started!==started || r.finished!==s.last_finished)throw new Error('本次测速没有已确认的结果')
        wan.value={latency:number(r.ping_ms),jitter:number(r.jitter_ms),download:number(r.download_mbps),upload:number(r.upload_mbps)}
        if(r.server?.name)selectedNode.value=node(r.server.name,r.server.url??'')
        return
      }
      if(s.pid!==admission.pid || s.started!==started){owned=undefined;throw new Error('测速任务已变化')}
      if(performance.now()>deadline)throw new Error('本次测速未在时限内完成')
      phase.value=phaseStep(s.phase)
      const part=number(s.progress)
      // No percent from the backend means unknown, not zero: the page shows an
      // indeterminate native progress instead of a frozen empty one.
      progress.value=part===null?null:Math.max(0,Math.min(1,part/100))
      if(number(s.mbps)!==null){rate.value=s.mbps;wanSamples.value.push({phase:phase.value,t:s.elapsed,mbps:s.mbps})}
    }
  }
  async function local(address:string,signal:AbortSignal){
    segment.value='lan';phase.value='latency';rate.value=0;progress.value=0
    const probe=async(path:string,opt:RequestInit={})=>{
      const url=new URL(path,address);url.searchParams.set('_',String(performance.now()))
      const response=await fetch(url,{...opt,credentials:'omit',cache:'no-store',signal})
      if(!response.ok)throw new Error('transfer_failed')
      return response
    }
    const times:number[]=[]
    for(let i=0;i<6;i++){const t=performance.now();await (await probe('backend/empty')).arrayBuffer();times.push(performance.now()-t)}
    lan.value.latency=times.reduce((a,b)=>a+b,0)/times.length;lan.value.jitter=times.slice(1).reduce((a,v,i)=>a+Math.abs(v-times[i]!),0)/(times.length-1)
    const payload=new Uint8Array(1024*1024)
    for(const direction of ['download','upload'] as const){
      phase.value=direction;const start=performance.now();let bytes=0
      do{
        const t=performance.now()
        let count:number
        if(direction==='upload'){await (await probe('backend/empty',{method:'POST',body:payload})).arrayBuffer();count=payload.length}
        else{const data=await (await probe('backend/garbage?ckSize=1')).arrayBuffer();count=data.byteLength}
        if(!count)throw new Error('transfer_failed')
        bytes+=count
        const elapsed=(performance.now()-start)/1000
        rate.value=count*8/Math.max(1,performance.now()-t)/1000
        lanSamples.value.push({phase:direction,t:elapsed,mbps:rate.value});progress.value=Math.min(1,elapsed/6)
      }while(performance.now()-start<6000)
      lan.value[direction]=bytes*8/(performance.now()-start)/1000
    }
  }
  async function start(_selected:string){
    if(busy.value || !info.value?.available)return
    busy.value=true;run=new AbortController();const signal=run.signal
    state.value='running';error.value=wanError.value='';lan.value=blank();wan.value=blank();selectedNode.value=undefined;lanSamples.value=[];wanSamples.value=[]
    try{
      let stopped=false
      if(info.value.wan)try{await internet(signal)}catch(e){
        // A stop the user asked for is not an internet failure, and it must not
        // start the LAN test or leave an error message in its place.
        if(signal.aborted || e instanceof Stopped)stopped=true
        else wanError.value=e instanceof Error?e.message:'internet_unavailable'
      }
      if(stopped){state.value='cancelled';return}
      signal.throwIfAborted()
      if(info.value.lan && info.value.address)await local(info.value.address,signal)
      else{segment.value='lan';throw new Error(info.value.reason??'service_unavailable')}
      state.value=wanError.value?'failed':'complete'
    }catch(e){state.value=signal.aborted?'cancelled':'failed';if(!signal.aborted)error.value=e instanceof Error?e.message:'transfer_failed'}
    finally{
      try{await stopOwned()}catch{if(!closing)error.value='请在测速状态中确认任务是否已结束'}
      busy.value=false;rate.value=0;phase.value=state.value;progress.value=state.value==='complete'?1:null;run=undefined
    }
  }
  function stop(){run?.abort()}
  window.addEventListener('pagehide',stop)
  onBeforeUnmount(()=>{closing=true;stop();window.removeEventListener('pagehide',stop)})
  return {info,error,wanError,busy,segment,phase,rate,lan,wan,lanSamples,wanSamples,selectedNode,compatible:ref(false),samples:computed(()=>segment.value==='lan'?lanSamples.value:wanSamples.value),progress,state,refresh,start,stop}
}
