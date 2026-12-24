import { computed, reactive, ref } from 'vue'
import { native, confirmed, section, editUci, radio, mayEdit, type Fields } from '../native/core'
import { useVisibleRead } from '../native/visible'
import { canCall } from '../rpc'

import { t } from '../i18n'
import { useDeviceCapabilities } from './useDeviceCapabilities'

export const antennaModes = [
  { id: 'auto', label: '智能天线' },
  { id: 'front', label: '前定向' },
  { id: 'rear', label: '后定向' },
  { id: 'combined', label: '前后组合' },
] as const
export const pro1AntennaModes = [
  { id: 'auto', label: '自动模式' },
  { id: 'internal', label: '内置天线' },
  { id: 'external', label: '外置天线' },
] as const
const { pro1Antenna } = useDeviceCapabilities()
const boardAntennas = () => pro1Antenna.value ? pro1AntennaModes : antennaModes
type AntennaMode = typeof antennaModes[number]['id'] | typeof pro1AntennaModes[number]['id']
export const controlItems = [
  { key: 'airplane', label: '飞行模式' },
  { key: 'network_mode', label: '网络模式' },
  { key: 'data', label: '蜂窝数据网络' },
  { key: 'roaming', label: '漫游蜂窝网络数据' },
  { key: 'nr_ca', label: '5G 载波聚合' },
  { key: 'lte_ca', label: '4G 载波聚合' },
  { key: 'srs', label: 'SRS 天线轮发' },
  { key: 'antenna_mode', label: '智能天线' },
  { key: 'lte_mimo', label: '4G MIMO' },
  { key: 'nr_mimo', label: '5G MIMO' },
] as const
type Key = typeof controlItems[number]['key']
type Bit = 0 | 1
export type NetworkMode = 'auto' | 'only_4g' | 'only_5g'
type Value = Bit | NetworkMode | AntennaMode
type Control = {value:Value|null;pending:boolean;writable:boolean}
const modeToNative:Record<string,string>={auto:'auto',only_4g:'lte',only_5g:'nr'}
const modeFromNative:Record<string,NetworkMode>={auto:'auto',lte:'only_4g',nr:'only_5g'}

export function useCellularControls() {
  const states=reactive(Object.fromEntries(controlItems.map(({key})=>[key,{value:null,pending:false,writable:false}])) as Record<Key,Control>)
  const connected=ref(false), sending=ref<Key|null>(null), failureMessage=ref('')
  async function readControls(signal?:AbortSignal) {
    const read=async(method:string) => {signal?.throwIfAborted();try{return await native('rg500l.mobile',method)}catch{return {}}}
    const c:Fields=await read('controls'), m:Fields=await read('mimo'), f:Fields=await read('flight')
    signal?.throwIfAborted()
    const [wan,iface]=await Promise.all([section('network','wan').catch(()=>({} as Fields)),native('network.interface.wan','status').catch(()=>({} as Fields))])
    const values:Partial<Record<Key,Value|null>>={airplane:f.cfun===4?1:f.cfun===1?0:null,
      network_mode:modeFromNative[c.mode?.current]??null, lte_mimo:m.LTE??null,nr_mimo:m.NR??null,
      data:wan.proto==='rg500l' && typeof iface.up==='boolean'?Number(iface.up) as Bit:null,
      roaming:wan.proto==='rg500l'?(wan.roaming==='1'?1:0):null}
    const writable:Partial<Record<Key,boolean>>={}
    const methods=[['airplane','flight_set'],['network_mode','set_mode'],['lte_mimo','mimo_set'],['nr_mimo','mimo_set']] as const
    for(const [key,method] of methods) if(values[key]!=null)writable[key]=await canCall('rg500l.mobile',method)
    if(values.data!=null)writable.data=await canCall('rg500l',values.data===1?'down':'up')
    if(values.roaming!=null)writable.roaming=await mayEdit('network')
    return {values,writable}
  }
  function accept(s:Awaited<ReturnType<typeof readControls>>) {
    for(const {key} of controlItems){states[key].value=s.values[key]??null;states[key].writable=s.writable[key]===true}
    connected.value=true
  }
  useVisibleRead(signal=>radio(()=>readControls(signal),signal),accept,e=>{connected.value=false;failureMessage.value=String(e)})
  function available(key:Key) {return connected.value && states[key].value!==null && states[key].writable}
  async function apply(key:Key,value:Value) {
    if(sending.value || !available(key) || states[key].value===value)return
    const expected=states[key].value; sending.value=key; failureMessage.value=''
    try {
      await radio(async()=>{
        const before=await readControls();accept(before)
        if(before.values[key]!==expected || !before.writable[key])throw new Error('状态已更新，请重试')
        if(key==='airplane')confirmed(await native('rg500l.mobile','flight_set',{enabled:value,confirm:true}))
        else if(key==='network_mode')confirmed(await native('rg500l.mobile','set_mode',{mode:modeToNative[String(value)],confirm:true}))
        else if(key==='lte_mimo'||key==='nr_mimo')confirmed(await native('rg500l.mobile','mimo_set',{rat:key==='lte_mimo'?'LTE':'NR',mode:value,confirm:true}))
        else if(key==='roaming')await editUci([{config:'network',section:'wan',values:{roaming:String(value)}}])
        else if(key==='data'){const r=await native('rg500l',value===1?'up':'down');if(r.accepted!==true)throw new Error('设备未接受请求')}
        else throw new Error('本板不支持该操作')
        const after=await readControls();accept(after)
        if(after.values[key]!==value)throw new Error('设备尚未确认目标状态，请重新查看')
      })
    }catch(e){failureMessage.value=e instanceof Error?e.message:String(e)}finally{sending.value=null}
  }
  function change(key:Key,value:boolean){return apply(key,value?1:0)}
  function changeMode(value:string){if(Object.hasOwn(modeToNative,value))return apply('network_mode',value as NetworkMode)}
  function changeAntenna(value:string){if(boardAntennas().some(mode=>mode.id===value))failureMessage.value=t('天线控制暂不可用')}
  return {states,connected,storageOK:connected,busy:computed(()=>!!sending.value),sending,change,changeMode,changeAntenna,
    antennaDetail:computed(()=>t('天线控制暂不可用')),available,failureMessage}
}
