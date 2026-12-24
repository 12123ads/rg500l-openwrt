<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { t, errorText } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppSwitch from '../components/AppSwitch.vue'
import AppSelect from '../components/AppSelect.vue'
import AppTextField from '../components/AppTextField.vue'
import AppButton from '../components/AppButton.vue'
import AppModal from '../components/AppModal.vue'
type Rule={id:string;name:string;mac:string;network:'lan'|'usb';hint?:string;enabled:boolean;upload:number;download:number;schedule:{all_day:boolean;start?:string;finish?:string;days?:number[]}}
type Config={enabled:boolean;revision:string;rules:Rule[]}
type State={config:Config;available:boolean;reason?:string;applied:boolean;states:Record<string,string>;error?:string;clients?:{mac:string;name:string}[]}
const state=ref<State>(), error=ref(''), busy=ref(false), editing=ref<Rule>(), removing=ref<Rule>(), upload=ref(''), download=ref(''), unit=ref('mbps'), mode=ref('all'), client=ref('manual')
const weekdays=['周一','周二','周三','周四','周五','周六','周日']
const choices=computed(()=>[{id:'lan',label:'LAN · 手动输入'},{id:'usb',label:'USB · 手动输入'},...(state.value?.clients||[]).map(c=>({id:c.mac,label:(c.name?c.name+' · ':'')+c.mac.replaceAll(':','-')}))])
let timer:ReturnType<typeof setTimeout>|undefined, alive=true,editRevision=''
async function rpc(method:string,params:unknown={}){
 const response=await fetch('/api/qos',{method:'POST',credentials:'same-origin',cache:'no-store',signal:AbortSignal.timeout(15000),headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method,params})})
 const v=await response.json();if(!response.ok||v.error||!v.result)throw new Error(v.error?.message||'设备限速暂不可用');return v.result as State
}
async function poll(){try{const v=await rpc('status');if(alive&&!busy.value&&!editing.value&&!removing.value)state.value=v}catch(e){if(alive)error.value=errorText(e instanceof Error?e.message:'')}if(alive)timer=setTimeout(poll,15000)}
async function save(config:Config){
 if(busy.value)return false;busy.value=true;error.value=''
 try{state.value=await rpc('save',{...config,expected_revision:editing.value?editRevision:config.revision});return true}
 catch(e){error.value=errorText(e instanceof Error?e.message:'');return false}finally{busy.value=false}
}
function edit(r?:Rule){
 editRevision=state.value?.config.revision??''
 editing.value=r?JSON.parse(JSON.stringify(r)):{id:globalThis.crypto?.randomUUID?.()||'rule-'+Date.now(),name:'',mac:'',network:'lan',enabled:true,upload:0,download:0,schedule:{all_day:true,start:'08:00',finish:'22:00',days:[1,2,3,4,5,6,7]}}
 editing.value!.schedule={start:'08:00',finish:'22:00',days:[1,2,3,4,5,6,7],...editing.value!.schedule}
 unit.value='mbps';upload.value=String((r?.upload||0)/1000);download.value=String((r?.download||0)/1000);mode.value=r?.schedule.all_day===false?'timed':'all';client.value=r?.network??'lan'
}
function changeUnit(next:string){
 if(next===unit.value)return
 const factor=next==='mbps'?0.001:1000
 for(const field of [upload,download]){if(/^\d+(\.\d+)?$/.test(field.value))field.value=String(Math.round(Number(field.value)*factor*1000)/1000)}
 unit.value=next
}
function selectClient(value:string){
 client.value=value
 if(!editing.value)return
 if(value==='lan'||value==='usb'){editing.value.network=value;return}
 const c=state.value?.clients?.find(c=>c.mac===value)
 if(c){editing.value.mac=c.mac;editing.value.name=c.name;editing.value.hint=c.name}
}
function day(value:number){if(!editing.value)return;const ds=editing.value.schedule.days||[];editing.value.schedule.days=ds.includes(value)?ds.filter(d=>d!==value):[...ds,value].sort()}
function rate(value:string){if(!/^\d+(\.\d{1,3})?$/.test(value))return NaN;return Math.round(Number(value)*(unit.value==='mbps'?1000:1))}
async function apply(){
 if(!editing.value||!state.value)return
 const r={...editing.value,upload:rate(upload.value),download:rate(download.value),schedule:{...editing.value.schedule,all_day:mode.value==='all'}}
 if(!Number.isFinite(r.upload)||!Number.isFinite(r.download)){error.value=t('请输入有效的速率');return}
 const rules=[...state.value.config.rules];const index=rules.findIndex(row=>row.id===r.id);if(index<0)rules.push(r);else rules[index]=r
 if(await save({...state.value.config,rules}))editing.value=undefined
}
async function remove(){if(!removing.value||!state.value)return;if(await save({...state.value.config,rules:state.value.config.rules.filter(r=>r.id!==removing.value!.id)}))removing.value=undefined}
function stateLabel(r:Rule){if(!state.value?.applied)return '等待应用';return ({active:'生效中',scheduled:'等待时段',clock_waiting:'等待网络校时',disabled:'已关闭'} as Record<string,string>)[state.value.states[r.id]]||'—'}
function speed(kbps:number){return kbps===0?t('不限速'):(kbps/1000).toLocaleString(undefined,{maximumFractionDigits:3})+' Mbps'}
onMounted(poll);onBeforeUnmount(()=>{alive=false;clearTimeout(timer)})
</script>
<template>
 <div class="page-stack qos-page">
  <p v-if="error || state?.error" class="control-error" role="alert">{{ error || errorText(state?.error||'') }}</p>
  <StatusCard :title="t('设备限速')" icon="chart">
   <SettingsRow label="设备限速"><template #default="{labelId}"><AppSwitch :model-value="state?.config.enabled||false" label="设备限速" :labelledby="labelId" :disabled="busy||!state||!state.available&&!state.config.enabled" @update:model-value="v=>state&&save({...state.config,enabled:v})" /></template></SettingsRow>
   <p v-if="state&&!state.available" class="qos-note" role="status">{{ errorText(state.reason||'设备限速暂不可用') }}</p>
   <div class="qos-toolbar"><span>{{ t('按设备分别设置上传和下载速率') }}</span><AppButton :disabled="busy||!state||state.config.rules.length>=64" @click="edit()">{{ t('添加设备') }}</AppButton></div>
   <div v-if="!state?.config.rules.length" class="qos-empty">{{ t('暂无限速规则') }}</div>
   <article v-for="r in state?.config.rules" :key="r.id" class="qos-rule">
    <div class="qos-identity"><strong>{{ r.name||r.mac.replaceAll(':','-') }}</strong><span v-if="r.name">{{ r.mac.replaceAll(':','-') }}</span><span>{{ t(stateLabel(r)) }}</span></div>
    <div class="qos-rate"><span>{{ t('下载') }}</span><strong>{{ speed(r.download) }}</strong></div>
    <div class="qos-rate"><span>{{ t('上传') }}</span><strong>{{ speed(r.upload) }}</strong></div>
    <div class="qos-actions"><AppButton variant="secondary" :disabled="busy" @click="edit(r)">{{ t('编辑') }}</AppButton><AppButton variant="secondary" :disabled="busy" @click="removing=r">{{ t('移除') }}</AppButton></div>
   </article>
  </StatusCard>
  <AppModal v-if="editing" title="设备限速规则" :busy="busy" @close="editing=undefined">
   <div class="qos-editor">
    <SettingsRow label="设备" class="qos-client-field"><template #default="{labelId}"><AppSelect :model-value="client" :labelledby="labelId" :options="choices" :disabled="busy" @update:model-value="selectClient" /></template></SettingsRow>
    <AppTextField v-model="editing.name" label="设备备注" :disabled="busy" /><AppTextField v-model="editing.mac" label="MAC 地址" placeholder="AA-BB-CC-DD-EE-FF" :disabled="busy" />
    <SettingsRow label="启用规则"><template #default="{labelId}"><AppSwitch v-model="editing.enabled" label="启用规则" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
    <SettingsRow label="速率单位"><template #default="{labelId}"><AppSelect :model-value="unit" @update:model-value="changeUnit" :labelledby="labelId" :options="[{id:'mbps',label:'Mbps'},{id:'kbps',label:'Kbps'}]" :disabled="busy" /></template></SettingsRow>
    <div class="qos-pair"><AppTextField v-model="download" label="下载上限" :disabled="busy" /><AppTextField v-model="upload" label="上传上限" :disabled="busy" /></div>
    <p class="qos-note">{{ t('填入 0 表示该方向不限速') }}</p>
    <SettingsRow label="生效时段"><template #default="{labelId}"><AppSelect v-model="mode" :labelledby="labelId" :options="[{id:'all',label:'全天'},{id:'timed',label:'定时'}]" :disabled="busy" /></template></SettingsRow>
    <template v-if="mode==='timed'"><div class="qos-days" :aria-label="t('重复日期')"><AppButton v-for="(label,i) in weekdays" :key="i" variant="secondary" :aria-pressed="editing.schedule.days?.includes(i+1)" :disabled="busy" @click="day(i+1)">{{ t(label) }}</AppButton></div><div class="qos-pair"><AppTextField v-model="editing.schedule.start" label="开始时间" placeholder="HH:MM" :disabled="busy" /><AppTextField v-model="editing.schedule.finish" label="结束时间" placeholder="HH:MM" :disabled="busy" /></div></template>
    <p v-if="error" class="control-error" role="alert">{{ error }}</p>
   </div>
   <template #footer><AppButton variant="secondary" :disabled="busy" @click="editing=undefined">{{ t('取消') }}</AppButton><AppButton :disabled="busy" @click="apply">{{ t('保存') }}</AppButton></template>
  </AppModal>
  <AppModal v-if="removing" title="移除限速规则" :busy="busy" @close="removing=undefined"><p>{{ removing.name||removing.mac.replaceAll(':','-') }}</p><template #footer><AppButton variant="secondary" :disabled="busy" @click="removing=undefined">{{ t('取消') }}</AppButton><AppButton :disabled="busy" @click="remove">{{ t('移除') }}</AppButton></template></AppModal>
 </div>
</template>
<style scoped>
.qos-page{max-width:64rem;margin-inline:auto;width:100%;min-width:0}.qos-toolbar{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap;margin-block:1.5rem}.qos-toolbar>span,.qos-note,.qos-empty{font-size:.875rem;color:var(--text-secondary);line-height:1.5}.qos-empty{padding-block:2rem;text-align:center}.qos-rule{display:grid;grid-template-columns:minmax(0,2fr) repeat(2,minmax(0,1fr)) auto;align-items:center;gap:1rem;padding-block:1.25rem;border-top:1px solid var(--divider)}.qos-identity,.qos-rate{display:flex;flex-direction:column;gap:.4rem;min-width:0;overflow-wrap:anywhere}.qos-identity span,.qos-rate span{font-size:.875rem;color:var(--text-secondary)}.qos-rate strong{font-variant-numeric:tabular-nums;font-weight:500}.qos-actions{display:flex;gap:.5rem;flex-wrap:wrap}.qos-editor{display:grid;gap:var(--space-5);padding-block:0}.qos-client-field{grid-template-columns:minmax(0,1fr)!important;row-gap:.5rem}.qos-client-field :deep(.settings-row__control){grid-column:1;grid-row:2;width:100%}.qos-pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1rem}.qos-days{display:flex;flex-wrap:wrap;gap:.5rem}.qos-days [aria-pressed=true]{background:var(--accent-soft);color:var(--accent);border-color:var(--accent)}
@media(max-width:48rem){.qos-rule{grid-template-columns:repeat(2,minmax(0,1fr))}.qos-identity,.qos-actions{grid-column:1/-1}.qos-actions{justify-content:flex-end}}
@media(max-width:24rem){.qos-pair{grid-template-columns:minmax(0,1fr)}}
</style>
