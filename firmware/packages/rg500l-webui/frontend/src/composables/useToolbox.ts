import { computed, onBeforeUnmount, ref } from 'vue'
import { locale } from '../i18n'
import { pageById } from '../navigation'
import type { IconName } from '../components/AppIcon.vue'
import { wifiNavigation } from './useWifi'
export interface ToolboxPlugin { schema_version: 1; id: string; title: { en: string; 'zh-CN'?: string; ja?: string }; icon: IconName; order: number; methods: string[] }
interface ToolboxIndex { schema_version: 1; plugins: ToolboxPlugin[]; rejected: number; luci?: number | false; luci_protocol?: 'http' | 'https' }
export const toolbox = ref<ToolboxIndex>()
let sequence=0, pending:Promise<void>|undefined, generation=0, installed=false
export async function toolboxRpc<T>(method:string,params:unknown={}):Promise<T> {
 const controller=new AbortController(), timeout=setTimeout(()=>controller.abort(),20000)
 try {
  const response=await fetch('/api/toolbox',{method:'POST',credentials:'same-origin',cache:'no-store',headers:{'Content-Type':'application/json'},signal:controller.signal,body:JSON.stringify({jsonrpc:'2.0',id:++sequence,method,params})})
  const data=await response.json()
  if(data.error || !response.ok) throw new Error(data.error?.message || '插件服务不可用')
  return data.result as T
 } finally {clearTimeout(timeout)}
}
export function refreshToolbox():Promise<void> {
 if(pending) return pending
 const started=generation
 pending=toolboxRpc<ToolboxIndex>('toolbox.list').then(value=>{if(started===generation)toolbox.value=value}).catch(()=>{/* Keep current links during a transient request failure. */}).finally(()=>{if(started===generation)pending=undefined})
 return pending
}
export function installToolbox() {
 if(installed)return;installed=true;void refreshToolbox()
 const refresh=()=>{if(!document.hidden)void refreshToolbox()}
 const timer=setInterval(refresh,30000)
 window.addEventListener('focus',refresh);document.addEventListener('visibilitychange',refresh)
 onBeforeUnmount(()=>{installed=false;++generation;pending=undefined;toolbox.value=undefined;clearInterval(timer);window.removeEventListener('focus',refresh);document.removeEventListener('visibilitychange',refresh)})
}
export function pluginTitle(plugin:ToolboxPlugin) {return plugin.title[locale.value] || plugin.title.en}
export const toolboxNavigation=computed(()=>wifiNavigation.value.map(item=>item.id==='toolbox'?{...item,children:[...(item.children || []).filter(id=>id!=='luci' || !!toolbox.value?.luci),...(toolbox.value?.plugins || []).map(p=>'plugin:'+p.id)]}:item))
export function navigationEntry(id:string) {
 if(id.startsWith('plugin:')) {
  const plugin=toolbox.value?.plugins.find(p=>p.id===id.slice(7))
  return {path:'/toolbox/plugin/'+encodeURIComponent(id.slice(7)),title:plugin?pluginTitle(plugin):'',icon:plugin?.icon || 'tools' as IconName,href:undefined}
 }
 if(id==='luci') {
  return {path:'',title:'LuCI',icon:'network' as IconName,href:'/cgi-bin/luci/'}
 }
 return {...pageById(id),href:undefined}
}
