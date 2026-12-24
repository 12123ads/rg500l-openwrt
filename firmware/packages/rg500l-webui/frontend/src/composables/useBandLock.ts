import { computed, ref, shallowRef } from 'vue'
import { canCall } from '../rpc'
import { confirmed, native, radio } from '../native/core'
import { useVisibleRead } from '../native/visible'
export interface BandSelection {lte:number[];nr:number[]}
type Rat=keyof BandSelection
interface State {value:BandSelection;supported:BandSelection;writable:boolean;revision:string}
export function validBands(v:BandSelection):boolean {
  return !!v && (['lte','nr'] as const).every(r=>Array.isArray(v[r]) && v[r].length>0 && v[r].every(n=>Number.isSafeInteger(n) && n>0))
}
export function useBandLock() {
  const state=shallowRef<State|null>(null), sending=ref(false), feedback=ref(''), pendingBand=ref('')
  async function load() {
    const s=await native('rg500l.mobile','controls')
    const value={lte:s.bands?.LTE,nr:s.bands?.NR}, supported={lte:s.supported_bands?.LTE,nr:s.supported_bands?.NR}
    if(!validBands(value)||!validBands(supported)) throw new Error('基带未返回频段列表')
    return {value,supported,revision:JSON.stringify([value,supported]),writable:await canCall('rg500l.mobile','set_bands')}
  }
  useVisibleRead(signal=>radio(load,signal),s=>{state.value=s;feedback.value=''},e=>{feedback.value=String(e);state.value=null})
  const ready=computed(()=>state.value?.writable===true), stamp=computed(()=>state.value?.revision ?? '')
  async function submit(r:Rat,choice:number[],expected:string,label:string) {
    if(!ready.value || sending.value || !choice.length || !choice.every(n=>state.value?.supported[r].includes(n)))return
    sending.value=true;pendingBand.value=label;feedback.value=''
    try {
      await radio(async()=>{
        const before=await load()
        state.value=before
        if(expected!==before.revision) throw new Error('状态已更新，请重试')
        confirmed(await native('rg500l.mobile','set_bands',{rat:r.toUpperCase(),bands:choice,confirm:true}))
        const after=await load();state.value=after
        if(choice.length!==after.value[r].length || !choice.every(n=>after.value[r].includes(n))) throw new Error('基带未确认所选频段')
      })
    }catch(e){feedback.value=e instanceof Error?e.message:String(e)}
    finally{sending.value=false;pendingBand.value=''}
  }
  function selected(r:Rat,band:number) { return state.value?.value[r].includes(band) ?? null }
  function disabled(r:Rat,band:number) {return !ready.value||sending.value||!state.value?.supported[r].includes(band)||(selected(r,band)===true&&state.value.value[r].length===1)}
  function toggle(r:Rat,band:number) {
    if(disabled(r,band)||!state.value)return
    const current=state.value.value[r]
    return submit(r,selected(r,band)?current.filter(n=>n!==band):[...current,band].sort((a,b)=>a-b),stamp.value,r+':'+band)
  }
  function unlock(r:Rat){if(state.value)return submit(r,state.value.supported[r],stamp.value,r+':all')}
  function restrict(r:Rat,bands:number[],expected:string){return submit(r,[...new Set(bands)].sort((a,b)=>a-b),expected,r+':all')}
  return {state,ready,busy:sending,sending,storageOK:ref(true),feedback,pendingBand,selected,disabled,toggle,unlock,restrict,stamp}
}
