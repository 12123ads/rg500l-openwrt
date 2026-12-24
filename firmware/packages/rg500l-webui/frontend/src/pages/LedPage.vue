<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { t, errorText } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppSwitch from '../components/AppSwitch.vue'
import AppSelect from '../components/AppSelect.vue'
import AppTextField from '../components/AppTextField.vue'
import AppButton from '../components/AppButton.vue'
type Settings = { enabled:boolean; brightness:number; revision:string; schedule:{all_day:boolean;days?:number[];start?:string;finish?:string}; available:boolean;applied:boolean;brightness_supported:boolean;clock_waiting:boolean;effective:boolean }
const actual=ref<Settings>(), enabled=ref(true), brightness=ref('100'), mode=ref('all'), start=ref('07:00'), finish=ref('23:00'), pending=ref(false), feedback=ref('')
const levels=Array.from({length:20},(_,i)=>({id:String((i+1)*5),label:`${(i+1)*5}%`}))
const dirty=computed(()=>actual.value && (enabled.value!==actual.value.enabled || Number(brightness.value)!==actual.value.brightness || (mode.value==='all')!==actual.value.schedule.all_day || mode.value==='timed' && (start.value!==actual.value.schedule.start || finish.value!==actual.value.schedule.finish)))
let timer:ReturnType<typeof setTimeout>|undefined, alive=true
async function rpc(method:string,params:unknown={}) {
 const c=new AbortController(), timeout=setTimeout(()=>c.abort(),15000)
 try {const response=await fetch('/api/led',{method:'POST',credentials:'same-origin',cache:'no-store',signal:c.signal,headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method,params})});const v=await response.json();if(!response.ok||v.error||!v.result)throw new Error(v.error?.message||'LED 服务暂不可用');return v.result as Settings}
 finally{clearTimeout(timeout)}
}
function accept(v:Settings,force=false){const keep=dirty.value&&!force;actual.value=v;if(!keep){enabled.value=v.enabled;brightness.value=String(v.brightness);mode.value=v.schedule.all_day?'all':'timed';start.value=v.schedule.start||'07:00';finish.value=v.schedule.finish||'23:00'}}
async function poll(){try{const v=await rpc('status');if(alive)accept(v)}catch(e){if(alive)feedback.value=errorText(e instanceof Error?e.message:'')}if(alive)timer=setTimeout(poll,3000)}
async function save(){if(!actual.value||pending.value)return;pending.value=true;feedback.value='';try{const v=await rpc('save',{enabled:enabled.value,brightness:Number(brightness.value),schedule:mode.value==='all'?{all_day:true}:{all_day:false,start:start.value,finish:finish.value,days:[1,2,3,4,5,6,7]},expected_revision:actual.value.revision});accept(v,true);feedback.value=t(v.applied?'已应用':'已保存，等待 LED 服务确认')}catch(e){feedback.value=errorText(e instanceof Error?e.message:'')}finally{pending.value=false}}
onMounted(poll);onBeforeUnmount(()=>{alive=false;clearTimeout(timer)})
</script>
<template>
 <div class="settings-page"><StatusCard :title="t('LED 控制')" icon="sun">
  <SettingsRow label="指示灯"><template #default="{labelId}"><AppSwitch v-model="enabled" label="指示灯" :labelledby="labelId" :disabled="pending || !actual?.available" /></template></SettingsRow>
  <SettingsRow v-if="actual?.brightness_supported" label="亮度"><template #default="{labelId}"><AppSelect v-model="brightness" :labelledby="labelId" :options="levels" :disabled="pending || !enabled" /></template></SettingsRow>
  <SettingsRow label="亮灯时段"><template #default="{labelId}"><AppSelect v-model="mode" :labelledby="labelId" :options="[{id:'all',label:'全天'},{id:'timed',label:'定时'}]" :disabled="pending || !enabled" /></template></SettingsRow>
  <div v-if="mode==='timed'" class="led-time-fields"><AppTextField v-model="start" label="开启时间" placeholder="HH:MM" :disabled="pending || !enabled" /><AppTextField v-model="finish" label="熄灭时间" placeholder="HH:MM" :disabled="pending || !enabled" /></div>
  <div class="led-footer"><span role="status">{{ feedback || (!actual?.available ? t('LED 服务暂不可用') : actual.clock_waiting ? t('等待时间校准，暂时按全天亮灯') : '') }}</span><AppButton :disabled="pending || !dirty || !actual?.available" :aria-busy="pending || undefined" @click="save">{{ t('应用') }}</AppButton></div>
 </StatusCard></div>
</template>
<style scoped>
.led-time-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.25rem;margin-block:1rem}
.led-footer{display:flex;justify-content:space-between;align-items:center;gap:1rem;margin-top:1rem;flex-wrap:wrap}.led-footer span{font-size:.875rem;color:var(--text-secondary)}
@media(max-width:36rem){.led-time-fields{grid-template-columns:minmax(0,1fr)}}
</style>
