<script setup lang="ts">
import { deviceName } from "../deviceName"
import {computed,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {useRoute} from 'vue-router'
import {locale,t,errorText} from '../i18n'
import {toolbox,toolboxRpc,pluginTitle,type ToolboxPlugin} from '../composables/useToolbox'
import sdk from '../toolbox/sdk.js?raw'
import css from '../toolbox/sdk.css?raw'
import StatusCard from '../components/StatusCard.vue'
const route=useRoute(), frame=ref<HTMLIFrameElement>(), plugin=ref<ToolboxPlugin>(), content=ref(''),error=ref('')
const title=computed(()=>plugin.value?pluginTitle(plugin.value):t('工具箱'))
let serial=0,channel='',dead=false,inFlight=0
const activeRequests=new Set<number>()
function context(){
 if(!channel || !frame.value)return
 const theme=document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light')
 const style=getComputedStyle(document.documentElement), colors=Object.fromEntries(Object.entries({text:'--text',muted:'--text-secondary',surface:'--surface',border:'--border',accent:'--accent',error:'--danger-text'}).map(([key,value])=>[key,style.getPropertyValue(value).trim()]))
 frame.value.contentWindow?.postMessage({type:'fwa-toolbox:context',channel,language:locale.value,theme,colors},'*')
}
async function load(){
 const request=++serial;content.value='';error.value='';plugin.value=undefined;channel='';activeRequests.clear();inFlight=0
 try {
  const value=await toolboxRpc<{plugin:ToolboxPlugin;html:string}>('toolbox.view',{id:String(route.params.id || '')})
  if(dead || request!==serial)return
  channel=Array.from(crypto.getRandomValues(new Uint8Array(32)),x=>x.toString(16).padStart(2,'0')).join('')
  plugin.value=value.plugin
  // Neither plugin markup nor script is ever inserted into the parent DOM.
  const csp="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; connect-src 'none'; form-action 'none'; base-uri 'none'"
  content.value='<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="Content-Security-Policy" content="'+csp+'"><style>'+css+'</style><script>'+sdk+'<'+ '/script></head><body>'+value.html+'</body></html>'
 } catch(cause){if(request===serial)error.value=(cause as Error).message}
}
async function message(event:MessageEvent){
 const data=event.data, target=frame.value?.contentWindow, current=plugin.value, key=channel
 if(!target || event.source!==target || event.origin!=='null' || !current || !key || !data || typeof data!=='object' || data.type!=='fwa-toolbox:request' || data.channel!==key)return
 if(!Number.isSafeInteger(data.id) || data.id<1 || activeRequests.has(data.id))return
 const answer=(result?:unknown,error?:string)=>{if(!dead && channel===key && frame.value?.contentWindow===target)target.postMessage({type:'fwa-toolbox:response',channel:key,id:data.id,result,error},'*')}
 if(!current.methods.includes(data.method) || !data.params || typeof data.params!=='object' || Array.isArray(data.params)){answer(undefined,t('插件操作不可用'));return}
 let size=0;try{size=new TextEncoder().encode(JSON.stringify(data.params)).length}catch{answer(undefined,t('插件操作不可用'));return}
 if(size>3000 || inFlight>=4){answer(undefined,t('插件正在处理，请稍后重试'));return}
 ++inFlight;activeRequests.add(data.id)
 try {const value=await toolboxRpc<{data:unknown}>('toolbox.call',{id:current.id,method:data.method,params:data.params});answer(value.data)}
 catch(cause){answer(undefined,errorText((cause as Error).message))}
 finally{if(channel===key){--inFlight;activeRequests.delete(data.id)}}
}
watch(()=>route.params.id,load,{immediate:true})
watch(locale,context)
watch([title, deviceName], ([value, name])=>{document.title=name+' · '+value})
watch(()=>toolbox.value?.plugins,items=>{if(items && plugin.value && !items.some(p=>p.id===plugin.value?.id)){++serial;content.value='';channel='';error.value='插件不可用'}})
const themeObserver=new MutationObserver(context), colorScheme=matchMedia('(prefers-color-scheme: dark)')
onMounted(()=>{window.addEventListener('message',message);themeObserver.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});colorScheme.addEventListener('change',context)})
onBeforeUnmount(()=>{dead=true;++serial;channel='';window.removeEventListener('message',message);themeObserver.disconnect();colorScheme.removeEventListener('change',context)})
</script>
<template><div class="toolbox-page"><p v-if="error" class="control-error" role="alert">{{errorText(error)}}</p><StatusCard :title="title" :icon="plugin?.icon || 'tools'"><iframe v-if="content" ref="frame" :title="title" :srcdoc="content" sandbox="allow-scripts" referrerpolicy="no-referrer" class="toolbox-frame" @load="context"/><p v-else-if="!error" role="status">{{t('正在读取…')}}</p></StatusCard></div></template>
<style scoped>.toolbox-page{max-width:64rem;margin-inline:auto;width:100%;min-width:0}.toolbox-frame{display:block;border:0;width:100%;min-height:60vh;min-height:60dvh;color-scheme:normal}</style>
