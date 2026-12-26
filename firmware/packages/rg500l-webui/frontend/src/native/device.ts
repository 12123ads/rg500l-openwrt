import { canCall, canUci } from '../rpc'
import { native, section, editUci, diff, number, revision, requireRevision, mayEdit, unavailable, type Fields } from './core'
import { boardId } from './telemetry'

const gestures = [
  {id:'reset_short',label:'Reset 短按'}, {id:'reset_long',label:'Reset 长按'},
  {id:'wps_short',label:'WPS 短按'}, {id:'wps_long',label:'WPS 长按'}
]
const actions = [{id:'none',label:'无操作'},{id:'wan_up',label:'连接蜂窝网络'},{id:'wan_down',label:'断开蜂窝网络'},{id:'reboot',label:'重启'}]
const lamps = ['sim','voice','wifi_mesh','net_mode']

export function deviceApi() {
  const buttonRevision=revision(), lampRevision=revision()
  let board:Promise<Fields>|undefined
  const identity=() => board ??= native('system','board').catch(e=>{board=undefined;throw e})
  async function capabilities() {
    const b=await identity(), matched=b.board_name===boardId
    const cap:Fields={wired_only:true}
    if(matched && await canCall('rgusb','status')) {
      const runtime=await native('rgusb','status')
      if(['ecm','ncm','rndis'].includes(runtime.active)) cap.usb={owner:'rgusb',modes:['ecm','ncm','rndis']}
    }
    if(matched && await canUci('rg_panel','read')) {
      const raw=await section('rg_panel','buttons')
      if(gestures.every(key=>actions.some(action=>action.id===raw[key.id]))) {
        cap.auxiliary_button={owner:'rg_panel',stage:'ready',runtime_enabled:await mayEdit('rg_panel'),event_name:'reset / wps',gestures,actions,
          default_bindings:Object.fromEntries(gestures.map(g=>[g.id,raw[g.id]]))}
      }
    }
    return {schema_version:1,board:{id:b.board_name,model:b.model,matched,status:matched?'ready':'unsupported'},capabilities:cap}
  }
  async function usb(method:string,p:Fields) {
    if((await identity()).board_name!==boardId) return unavailable('此板的 USB 控制')
    const [runtime,ports,fw]=await Promise.all([native('rgusb','status'),section('rg_ports','usb'),section('firewall','usb_wan')])
    if(fw['.type']!=='forwarding' || fw.src!=='usb' || fw.dest!=='wan') return unavailable('USB 到 WAN 转发')
    const shared=fw.enabled!=='0', mode=ports.mode ?? 'ecm', adb=(ports.adb ?? '1')==='1', at=(ports.at ?? '1')==='1'
    if(method==='usb.get') return {schema_version:1,board_id:boardId,mode:runtime.active,adb_enabled:runtime.adb,at_enabled:runtime.at,
      tethering_enabled:shared,busy:false,applied:mode===runtime.active && adb===runtime.adb && at===runtime.at}
    if(method!=='usb.set') return unavailable(method)
    const key=({mode:'mode',adb_enabled:'adb',at_enabled:'at',tethering_enabled:'enabled'} as Record<string,string>)[p.field]
    if(!key || (key==='mode' ? !['ecm','ncm','rndis'].includes(p.value) : typeof p.value!=='boolean')) return unavailable('此 USB 操作')
    const edit=key==='enabled'?{config:'firewall',section:'usb_wan'}:{config:'rg_ports',section:'usb'}
    await editUci([{...edit,values:{[key]:key==='mode'?p.value:p.value?'1':'0'}}])
    return usb('usb.get',{})
  }
  async function auxiliary(method:string,p:Fields):Promise<Fields> {
    const raw=await section('rg_panel','buttons'), bindings=Object.fromEntries(gestures.map(g=>[g.id,raw[g.id]]))
    const version=buttonRevision(bindings)
    if(method==='auxiliary.get') return {schema_version:1,board_id:boardId,revision:version,bindings}
    if(method!=='auxiliary.set' || !gestures.some(g=>g.id===p.gesture) || !actions.some(a=>a.id===p.action)) return unavailable('此按键动作')
    requireRevision(version,p.expected_revision)
    await editUci([{config:'rg_panel',section:'buttons',values:{[p.gesture]:p.action}}])
    return auxiliary('auxiliary.get',{})
  }
  async function led(method:string,p:Fields):Promise<Fields> {
    const [raw,drivers]=await Promise.all([section('rg_panel'),native('luci','getLEDs')])
    const live=lamps.filter(id=>raw[id] && number(drivers['5g_evb_'+id]?.max_brightness)!==null)
    if(!live.length) return unavailable('面板指示灯')
    const first=raw[live[0]], mode=first.mode, version=String(lampRevision(live.map(id=>[id,raw[id].mode,raw[id].start,raw[id].end])))
    if(live.some(id=>raw[id].mode!==mode || mode==='schedule' && (raw[id].start!==first.start || raw[id].end!==first.end)))
      throw new Error('面板灯各自采用不同配置，统一开关无法表示当前状态')
    const schedule={all_day:mode!=='schedule', start:first.start,finish:first.end}
    if(method==='status') return {enabled:mode!=='off',schedule,available:await mayEdit('rg_panel'),brightness_supported:false,brightness:100,
      revision:version,applied:live.every(id=>typeof drivers['5g_evb_'+id].brightness==='number'),effective:live.some(id=>Number(drivers['5g_evb_'+id].brightness)>0)}
    if(method!=='save')return unavailable(method)
    requireRevision(version,p.expected_revision)
    const target=p.enabled ? p.schedule?.all_day ? mode==='on'?'on':'native' : 'schedule' : 'off'
    if(target==='schedule' && (![p.schedule.start,p.schedule.finish].every(t=>/^([01]\d|2[0-3]):[0-5]\d$/.test(t)) || p.schedule.start===p.schedule.finish))
      throw new Error('无效的时间范围')
    await editUci(live.map(id=>({config:'rg_panel',section:id,values:diff(raw[id],{mode:target,
      start:target==='schedule'?p.schedule.start:undefined,end:target==='schedule'?p.schedule.finish:undefined})})))
    return led('status',{})
  }
  return {capabilities,usb,auxiliary,led,identity}
}
