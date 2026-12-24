<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref} from 'vue'
import {useRoute} from 'vue-router'
import {t, errorText} from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppButton from '../components/AppButton.vue'
import AppModal from '../components/AppModal.vue'
import DeviceHistory from '../components/DeviceHistory.vue'
import {refreshToolbox} from '../composables/useToolbox'
import {systemRpc, systemUpload, type MaintenanceState} from '../composables/systemRpc'
const route=useRoute(), state=ref<MaintenanceState>(), error=ref(''), sending=ref(false)
const modal=ref<'reboot'|'package'|'clock'|''>(''), file=ref<HTMLInputElement>()
const capabilities=ref<MaintenanceState['capabilities']>(), reconnecting=ref(false), rebootTimedOut=ref(false)
let mounted=true, timer: ReturnType<typeof setTimeout>, request: AbortController|undefined, priorBoot='', rebootStarted=0
const packages=computed(()=>route.name==='plugins')
const working=computed(()=>sending.value || (!rebootTimedOut.value && ['validating','running','rebooting'].includes(state.value?.phase || '')))
const progress=computed(()=>state.value?.size ? Math.floor((state.value.received || 0)*100/state.value.size) : 0)
const title=computed(()=>modal.value==='reboot'?'重新启动系统':modal.value==='clock'?'同步当前设备时间':'安装本地插件')
function accept(next: MaintenanceState){if(next.phase==='done'&&next.kind==='package'&&state.value?.phase!=='done')void refreshToolbox();state.value=next;if(next.phase==='rebooting'&&next.previous_boot_token){priorBoot=next.previous_boot_token;reconnecting.value=true;if(!rebootStarted)rebootStarted=Date.now();}if(next.capabilities)capabilities.value=next.capabilities;if(next.phase==='error'){error.value=next.error || '系统维护失败，请重试';reconnecting.value=false;priorBoot='';rebootStarted=0}}
async function poll(){
 if(!mounted)return
 try{
  // Keep reading the job while awaiting reboot: a failure must surface
  // its rollback error instead of trapping the user in the reconnect dialog.
  try { accept(await systemRpc('system.status')) } catch(cause) { if(!priorBoot)throw cause }
  if(priorBoot){
   const response=await fetch('/api/auth',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'auth.status',params:{}}),signal:AbortSignal.timeout(4000)})
   const value=await response.json()
   if(value.result?.boot_token && value.result.boot_token!==priorBoot){location.reload();return}
  }
 }catch(cause){if(!reconnecting.value)error.value=(cause as Error).message}
 if(rebootStarted && Date.now()-rebootStarted>180000){reconnecting.value=false;priorBoot='';rebootStarted=0;rebootTimedOut.value=true;error.value='系统未完成重启，请重试';return}
 if(mounted && (working.value || reconnecting.value || priorBoot))timer=setTimeout(poll,1500)
}
async function load(){try{accept(await systemRpc('system.status'));if(working.value)timer=setTimeout(poll,1000)}catch(cause){error.value=(cause as Error).message}}
async function choose(event: Event){
 const chosen=(event.target as HTMLInputElement).files?.[0];if(!chosen||working.value||!packages.value)return
 sending.value=true;error.value='';request=new AbortController()
 try{
  accept(await systemRpc('file.begin',{kind:'package',name:chosen.name,size:chosen.size},request.signal))
  const id=state.value!.id!, chunk=state.value!.chunk_size
  for(let offset=0;offset<chosen.size;offset+=chunk){accept(await systemUpload(id,offset,chosen.slice(offset,offset+chunk),request.signal))}
  accept(await systemRpc('file.validate',{id},request.signal));timer=setTimeout(poll,500)
 }catch(cause){error.value=(cause as Error).message}finally{sending.value=false;request=undefined;if(file.value)file.value.value=''}
}
async function remove(){try{accept(await systemRpc('file.remove',{id:state.value?.id}));error.value=''}catch(cause){error.value=(cause as Error).message}}
async function confirm(){
 const action=modal.value;error.value='';sending.value=true;rebootTimedOut.value=false
 try{
  if(action==='clock'){
   await systemRpc('system.clock.set',{epoch:Math.floor(Date.now()/1000),confirm:true});await load()
  }else{
   priorBoot=state.value?.boot_token || ''
   accept(await systemRpc(action==='reboot'?'system.reboot':'file.apply',{id:state.value?.id,confirm:true}))
   if(action==='reboot'){
    priorBoot=state.value?.previous_boot_token || priorBoot;rebootStarted=Date.now()
   }
   timer=setTimeout(poll,1000)
  }
  modal.value=''
 }catch(cause){error.value=(cause as Error).message}finally{sending.value=false}
}
onMounted(load)
onBeforeUnmount(()=>{mounted=false;clearTimeout(timer);request?.abort()})
</script>
<template>
 <div class="page-stack maintenance-page">
  <p v-if="error" class="control-error" role="alert">{{ errorText(error) }}</p>
  <StatusCard v-if="!packages" :title="t('系统维护')" icon="settings">
   <SettingsRow :label="t('系统时间')"><span class="maintenance-value">{{ capabilities?.clock ? new Date(capabilities.clock.epoch*1000).toLocaleString() : '—' }}</span></SettingsRow>
   <SettingsRow :label="t('时间同步状态')"><span>{{ capabilities?.clock.trusted?t('已校准'):t('等待网络校时') }}</span></SettingsRow>
   <SettingsRow :label="t('同步当前设备时间')"><AppButton variant="secondary" :disabled="working" @click="modal='clock'">{{ t('同步') }}</AppButton></SettingsRow>
   <SettingsRow :label="t('重新启动系统')"><AppButton variant="secondary" :disabled="working" @click="modal='reboot'">{{ t('重新启动') }}</AppButton></SettingsRow>
  </StatusCard>
  <DeviceHistory v-if="!packages" />
  <StatusCard v-if="packages" :title="t('安装本地插件')" icon="tools">
   <SettingsRow :label="t('IPK 插件文件')"><AppButton :disabled="working || !capabilities?.ipk" @click="file?.click()">{{ t('选择文件') }}</AppButton></SettingsRow>
  </StatusCard>
  <input v-if="packages" ref="file" type="file" class="sr-only" tabindex="-1" accept=".ipk" :aria-label="t('IPK 插件文件')" @change="choose" />
  <StatusCard v-if="packages && state?.id && state.kind==='package' && state.phase!=='idle'" :title="state.name || t('维护任务')" icon="info">
   <dl class="maintenance-file"><div><dt>{{ t('状态') }}</dt><dd>{{ t(state.phase==='uploading'?'正在上传':state.phase==='validating'?'正在校验':state.phase==='ready'?'文件已就绪':state.phase==='done'?'已完成':state.phase==='error'?'操作失败':'正在处理') }}<span v-if="state.phase==='uploading'"> · {{ progress }}%</span></dd></div>
   <template v-if="state.package"><div><dt>{{ t('软件包') }}</dt><dd>{{ state.package.name }}</dd></div><div><dt>{{ t('版本') }}</dt><dd>{{ state.package.version }}</dd></div><div><dt>{{ t('架构') }}</dt><dd>{{ state.package.architecture }}</dd></div></template></dl>
   <div class="maintenance-actions"><AppButton v-if="state.phase==='ready'" :disabled="working" @click="modal='package'">{{ t('安装') }}</AppButton><AppButton variant="secondary" :disabled="working" @click="remove">{{ t('移除') }}</AppButton></div>
  </StatusCard>
  <AppModal v-if="modal" :title="title" :busy="sending" @close="modal=''">
   <p class="maintenance-confirm">{{ t(modal==='package'?'插件可以修改系统。请确认文件来自可信来源。':modal==='clock'?'将使用当前浏览器所在设备的时间校准系统，并重新检查流量账期和定时任务。':'重新启动期间网络会暂时中断。') }}</p>
   <template #footer><AppButton variant="secondary" :disabled="sending" @click="modal=''">{{ t('取消') }}</AppButton><AppButton :disabled="sending" @click="confirm">{{ t('确认') }}</AppButton></template>
  </AppModal>
  <AppModal v-if="reconnecting" title="正在重新连接" busy><p class="maintenance-confirm">{{ t('正在等待设备完成重新启动') }}</p></AppModal>
 </div>
</template>
<style scoped>
.maintenance-page{max-width:64rem;margin-inline:auto;width:100%;min-width:0}
.maintenance-value{font-variant-numeric:tabular-nums;overflow-wrap:anywhere;text-align:end}
.maintenance-file{display:grid;gap:.75rem;min-width:0}
.maintenance-file>div{display:flex;justify-content:space-between;gap:1rem;min-width:0}
.maintenance-file dd{margin:0;text-align:end;overflow-wrap:anywhere;min-width:0}
.maintenance-file dt{color:var(--text-secondary);flex-shrink:0}
.maintenance-actions{display:flex;gap:.75rem;justify-content:flex-end;margin-top:1rem;flex-wrap:wrap}
.maintenance-confirm{margin:1rem 0;line-height:1.6;overflow-wrap:anywhere}
</style>
