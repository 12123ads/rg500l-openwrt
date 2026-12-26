<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { t } from '../i18n'
import { lockPageScroll } from '../composables/lockPageScroll'
import AppButton from '../components/AppButton.vue'
import AppIcon, { type IconName } from '../components/AppIcon.vue'
import SpeedGauge from '../components/SpeedGauge.vue'
import SpeedCurve from '../components/SpeedCurve.vue'
import { speedRpc, useSpeedtest, type NodeList, type SpeedNode, type SpeedResult } from '../composables/useSpeedtest'
const speed=useSpeedtest()
const { info,error,wanError,busy,segment,phase,rate,lan,wan,lanSamples,wanSamples,selectedNode,progress,state }=speed
const node=ref<SpeedNode>(),dialog=ref<HTMLDialogElement>(),search=ref(''),list=ref<NodeList>({nodes:[],loading:true,warnings:[],query:''}),nodeError=ref(''),view=ref<'lan'|'wan'>('lan')
const panel=ref<HTMLElement>()
const testedNode=ref('')
function startTest(){
  testedNode.value=node.value?.name||''
  return speed.start(node.value?.id||'auto')
}
let alignFrame=0
function alignSpeedPanel(){
  cancelAnimationFrame(alignFrame)
  alignFrame=requestAnimationFrame(()=>{
    if(state.value==='idle'||!panel.value)return
    const header=document.querySelector('.app-header')?.getBoundingClientRect().height||0
    window.scrollTo({top:window.scrollY+panel.value.getBoundingClientRect().top-header-8,behavior:'instant'})
  })
}
let searchTimer:ReturnType<typeof setTimeout>|undefined,listTimer:ReturnType<typeof setTimeout>|undefined,searchVersion=0
let unlockPage: (() => void) | undefined
const steps:{id:'latency'|'download'|'upload';icon:IconName;label:string;unit:string}[]=[{id:'latency',icon:'clock',label:'延时',unit:'ms'},{id:'download',icon:'download',label:'下行',unit:'Mbps'},{id:'upload',icon:'upload',label:'上行',unit:'Mbps'}]
const sections=computed(()=>[{id:'lan' as const,title:'客户端到路由器',result:lan.value},{id:'wan' as const,title:'路由器到互联网',result:wan.value}])
const phaseNames:Record<string,string>={idle:'准备就绪',latency:'延时',download:'下行',upload:'上行',selecting:'选择节点',complete:'测速完成',cancelled:'测速已停止',failed:'测速未完成'}
const errorNames:Record<string,string>={'LAN 测速服务未启用':'LAN 测速服务未启用','本页为 HTTPS，LAN 测速服务未配置 TLS':'本页为 HTTPS，LAN 测速服务未配置 TLS',selection_timeout:'选择互联网节点超时',service_unavailable:'测速服务暂不可用',session_expired:'登录已失效，请重新登录',busy:'已有测速正在进行，请稍后重试',node_expired:'节点列表已更新，请重新选择',node_busy:'测速节点繁忙，请稍后重试',node_refused:'节点未接受测速请求，请稍后重试',node_lookup_failed:'暂时无法获取节点地址，请重试',not_found:'测速任务已结束',no_nodes:'未找到可用测速节点',node_unreachable:'测速节点暂不可达，请换一个节点',internet_unavailable:'无互联网连接',download_failed:'下行测试未完成，请重试或更换节点',upload_failed:'上行测试未完成，请重试或更换节点',transfer_failed:'局域网测速连接中断，请重试'}
const lanComplete=computed(()=>steps.every(step=>lan.value[step.id]!==null))
const wanStatus=computed(()=>wan.value.latency===null?'互联网测速已跳过':'互联网测速未完成')
const visiblePhase=computed(()=>!busy.value&&view.value==='wan'&&wanError.value?wanStatus.value:!busy.value&&view.value==='lan'&&lanComplete.value?'测速完成':phaseNames[phase.value]||'准备测速')
const currentIcon=computed<IconName>(()=>steps.find(s=>s.id===phase.value)?.icon || 'speedometer')
const curve=computed(()=>view.value==='lan'?lanSamples.value:wanSamples.value)
const display=(value:number|null)=>value===null?'—':value.toFixed(value>=100?1:2)
function stepState(part:'lan'|'wan',step:typeof steps[number],result:SpeedResult) { return result[step.id]!==null?'done':busy.value&&segment.value===part&&phase.value===step.id?'active':'waiting' }
async function fetchNodes(version:number) {
  try {const result=await speedRpc<NodeList>('speedtest.nodes',{query:search.value.trim()});if(version!==searchVersion)return;list.value=result;nodeError.value='';if(result.loading)listTimer=setTimeout(()=>void fetchNodes(version),600)}
  catch {if(version===searchVersion){nodeError.value='节点列表读取失败';list.value.loading=false}}
}
async function openNodes(){if(!dialog.value||dialog.value.open)return;nodeError.value='';search.value='';list.value={nodes:[],loading:true,warnings:[],query:''};unlockPage=lockPageScroll(dialog.value);dialog.value.showModal();await nextTick();dialog.value?.querySelector('input')?.focus({preventScroll:true});void fetchNodes(++searchVersion)}
function nodeDialogClosed(){++searchVersion;clearTimeout(searchTimer);clearTimeout(listTimer);unlockPage?.();unlockPage=undefined}
function closeNodes(){dialog.value?.close();nodeDialogClosed()}
function selectNode(value?:SpeedNode){node.value=value;selectedNode.value=undefined;closeNodes()}
watch(search,()=>{clearTimeout(searchTimer);clearTimeout(listTimer);const v=++searchVersion;if(!dialog.value?.open)return;nodeError.value='';list.value={nodes:[],loading:true,warnings:[],query:search.value.trim()};searchTimer=setTimeout(()=>void fetchNodes(v),350)})
watch(segment,value=>view.value=value)
watch(state,value=>{if(value==='failed'&&segment.value==='wan'&&lanComplete.value)view.value='lan'})
watch([state,busy],alignSpeedPanel,{flush:'post'})
watch([segment,phase,view],alignSpeedPanel,{flush:'post'})
onMounted(()=>{void speed.refresh();window.addEventListener('resize',alignSpeedPanel);window.visualViewport?.addEventListener('resize',alignSpeedPanel)})
onBeforeUnmount(()=>{nodeDialogClosed();cancelAnimationFrame(alignFrame);window.removeEventListener('resize',alignSpeedPanel);window.visualViewport?.removeEventListener('resize',alignSpeedPanel)})
</script>
<template>
  <div class="settings-page speedtest-page" :class="{'is-running':busy,'is-engaged':state!=='idle','has-results':!busy&&state!=='idle'}">
    <header class="speed-page-header"><h1>{{ t('网络测速') }}</h1></header>
    <section ref="panel" class="speed-main-card" :class="{'is-running':busy,'is-engaged':state!=='idle','has-results':!busy&&state!=='idle'}" :aria-label="t('网络测速')">
      <div v-if="state!=='idle'" class="speed-route" :aria-label="t('客户端到路由器，再到互联网')">
        <div class="speed-route__point" :class="{'is-current':segment==='lan'&&busy}"><AppIcon name="client" class="speed-client-desktop" :size="28"/><AppIcon name="clientMobile" :size="28" class="speed-client-mobile"/><strong>{{ t('客户端') }}</strong></div>
        <div class="speed-route__link" :class="{'is-active':busy&&segment==='lan','is-done':lan.upload!==null}"><span v-if="busy&&segment==='lan'"/></div>
        <div class="speed-route__point" :class="{'is-current':busy}"><AppIcon name="router" :size="28"/><strong>{{ t('路由器') }}</strong></div>
        <div class="speed-route__link" :class="{'is-active':busy&&segment==='wan','is-done':wan.upload!==null}"><span v-if="busy&&segment==='wan'"/></div>
        <div class="speed-route__point" :class="{'is-current':segment==='wan'&&busy}"><AppIcon name="globe" :size="28"/><strong>{{ t('互联网') }}</strong></div>
      </div>
    <div v-if="!busy && state!=='idle'" class="speed-result-tabs" :aria-label="t('测速结果')"><button v-for="part in sections" :key="part.id" :aria-pressed="view===part.id" @click="view=part.id"><AppIcon :name="part.id==='lan'?'router':'globe'" :size="20"/>{{ t(part.id==='lan'?'局域网测速':'互联网测速') }}</button></div>
    <div v-if="state!=='idle'" class="speed-stages" :class="{'is-running':busy}">
      <section v-for="part in sections.filter(part=>part.id===(busy?segment:view))" :key="part.id" class="speed-stage-group" :aria-label="t(part.title)">
        <h2>{{ t(part.title) }}</h2>
        <div class="speed-step-grid">
          <div v-for="step in steps" :key="step.id" class="speed-step" :class="'is-'+stepState(part.id,step,part.result)" :aria-current="stepState(part.id,step,part.result)==='active'?'step':undefined">
            <div class="speed-step__icon"><AppIcon :name="step.icon" :size="22"/></div>
            <h3>{{ t(step.label) }}</h3><strong :style="{'--digits':display(part.result[step.id]).length}">{{ display(part.result[step.id]) }}</strong><span class="speed-step__unit">{{ step.unit }}</span>
          </div>
        </div>
      </section>
    </div>
      <div v-if="state!=='idle'" class="speed-phase" role="status" aria-live="polite"><AppIcon v-if="busy" :name="currentIcon" :size="20"/><strong>{{ t(visiblePhase) }}</strong></div>
      <div v-if="state==='idle'" class="speed-idle">
        <button class="speed-go" type="button" :disabled="!info?.available" @click="startTest()">{{ t('开始测速') }}</button>
      </div>
      <progress v-if="busy" class="speed-progress" :value="progress ?? undefined" max="1" :aria-label="t('当前步骤进度')" />
    <section v-if="busy||curve.length" class="speed-inline-chart" :aria-label="t('流速曲线')">
      <SpeedCurve :samples="curve" :seconds="info?.seconds || 8"/>
    </section>
      <div v-if="busy" class="speed-visual">
        <div v-if="phase==='latency'||phase==='selecting'" class="speed-connecting"><div class="speed-connecting__ring"/><AppIcon :name="phase==='latency'?'clock':'globe'" :size="36"/></div>
        <SpeedGauge v-else-if="phase==='download'||phase==='upload'" :rate="rate" :phase="phase" :busy="busy"/>
      </div>
      <div v-if="state!=='idle'" class="speed-start"><AppButton v-if="busy" variant="secondary" @click="speed.stop">{{ t('停止测速') }}</AppButton><AppButton v-else :disabled="!info?.available" icon="speedometer" @click="startTest()">{{ t(state==='idle'?'开始测速':'重新测速') }}</AppButton></div>
      <p v-if="wanError&&!error" class="speed-error" role="status">{{ t(wanStatus) }} · <template v-if="testedNode">{{ testedNode }} · </template>{{ t(errorNames[wanError] || '未找到可用测速节点') }}</p>
      <p v-if="error" class="speed-error" role="alert"><template v-if="segment==='wan'">{{ t('互联网测速') }} · </template>{{ t(errorNames[error] || '测速未完成，请重试') }}<button v-if="!info" type="button" @click="speed.refresh">{{ t('重试') }}</button></p>
      <div v-if="!busy" class="speed-node"><span><AppIcon name="globe" :size="18"/><span>{{ selectedNode?.name || node?.name || t('自动选择节点') }}<small v-if="selectedNode?.city || node?.city">{{ selectedNode?.city || node?.city }}</small></span></span><button type="button" @click="openNodes">{{ t('选择节点') }}<AppIcon name="chevronRight" :size="12"/></button></div>
    </section>
    <p class="speed-attribution">{{ t('此插件互联网测速部分来自') }} <a href="https://github.com/Gaimoydev/better-speedtest.git" target="_blank" rel="noopener noreferrer">Gaimoydev{{ t('的') }} better-speedtest</a></p>
    <dialog ref="dialog" class="speed-node-dialog" aria-labelledby="speed-node-title" @cancel.prevent="closeNodes" @close="!dialog?.open && nodeDialogClosed()" @click="event=>{if(event.target===dialog)closeNodes()}">
      <header><h2 id="speed-node-title">{{ t('选择测速节点') }}</h2><button class="speed-dialog-close" type="button" :aria-label="t('关闭')" @click="closeNodes"><AppIcon name="close" :size="18"/></button></header>
      <input v-model="search" type="search" :placeholder="t('搜索城市、运营商或节点名称')" :aria-label="t('搜索测速节点')" autocomplete="off"/>
      <div class="speed-node-list">
        <button class="speed-node-option" :aria-pressed="!node" @click="selectNode()"><AppIcon name="speedometer" :size="22"/><span><strong>{{ t('自动选择节点') }}</strong><small>{{ t('优先选择附近可用、延时较低的节点') }}</small></span><AppIcon v-if="!node" name="check" :size="16"/></button>
        <p v-if="list.loading" role="status">{{ t('正在查找节点…') }}</p>
        <p v-if="nodeError" role="alert">{{ t(nodeError) }} <button @click="fetchNodes(++searchVersion)">{{ t('重试') }}</button></p>
        <p v-else-if="!list.loading&&!list.nodes.length" role="status">{{ t('没有匹配的节点，试试其他关键词') }}</p>
        <button v-for="option in list.nodes" :key="option.id" class="speed-node-option" :aria-pressed="node?.id===option.id" @click="selectNode(option)"><AppIcon name="globe" :size="22"/><span><strong>{{ option.name }}</strong><small>{{ [option.city,option.country].filter(Boolean).join(' · ') }}</small></span><AppIcon v-if="node?.id===option.id" name="check" :size="16"/></button>
        <p v-if="!list.loading&&list.warnings?.length" class="speed-node-warning">{{ t('部分节点来源暂不可用，已显示其他可用节点。') }}</p>
      </div>
    </dialog>
  </div>
</template>
<style scoped>
.speed-attribution{margin:0;color:var(--text-secondary);font-size:.8125rem;line-height:1.6;overflow-wrap:anywhere}.speed-attribution a{color:var(--accent-text);text-decoration:underline;text-underline-offset:.2em}

.speedtest-page{display:grid;gap:1.5rem;font-variant-numeric:tabular-nums}.speed-page-header h1{font-size:1.25rem;font-weight:700;margin:0}.speed-main-card{background:var(--surface);border:1px solid var(--border);border-radius:var(--card-radius);padding:var(--card-inset);box-shadow:var(--shadow-card);min-width:0}.speed-route{display:grid;grid-template-columns:1fr .65fr 1fr .65fr 1fr;align-items:center;max-width:37rem;margin:.5rem auto 1.5rem}.speed-route__point{display:grid;justify-items:center;gap:.5rem;color:var(--text-secondary);font-size:.875rem}.speed-route__point.is-current{color:var(--accent-text)}.speed-route__point strong{font-weight:600}.speed-route__link{height:2px;background:var(--border);position:relative;margin-bottom:1.8rem;display:grid;place-items:center}.speed-route__link.is-done,.speed-route__link.is-active{background:var(--accent)}.speed-route__link.is-active>span{position:absolute;width:.5rem;height:.5rem;border-radius:50%;background:var(--accent);animation:speed-link 1.3s ease-in-out infinite}.speed-phase{display:flex;gap:.5rem;align-items:center;justify-content:center;min-height:1.8rem;flex-wrap:wrap}.speed-phase>span:last-child:not(.app-icon){font-size:.875rem;color:var(--text-secondary)}.speed-phase strong{font-weight:600}.speed-progress{display:none;appearance:none;width:min(100%,20rem);height:.3rem;border:none;border-radius:1rem;overflow:hidden;margin:.25rem auto 1.5rem;background:var(--surface-hover)}.speed-progress::-webkit-progress-bar{background:var(--surface-hover)}.speed-progress::-webkit-progress-value{background:var(--accent);border-radius:1rem}.speed-progress::-moz-progress-bar{background:var(--accent)}.speed-start{display:flex;justify-content:center;margin-top:1.25rem}.speed-start button{min-width:9rem}.speed-node{margin-top:1.5rem;padding-top:1rem;border-top:1px solid var(--divider);display:flex;align-items:center;justify-content:space-between;gap:1rem;font-size:.875rem}.speed-node>span{display:flex;align-items:center;gap:.6rem;min-width:0;overflow-wrap:anywhere}.speed-node small{display:block;color:var(--text-secondary)}.speed-node button{display:flex;align-items:center;gap:.5rem;min-height:2.75rem;padding:.5rem .75rem;border-radius:var(--control-radius);flex-shrink:0;color:var(--accent-text);font-weight:600}.speed-stages.is-running{grid-template-columns:1fr;max-width:37rem;margin-inline:auto}.speed-stages{display:grid;grid-template-columns:1fr;max-width:37rem;margin-inline:auto;gap:2rem;margin:0 0 1.5rem;padding-bottom:1.25rem;border-bottom:1px solid var(--divider)}.speed-stage-group{min-width:0}.speed-stage-group h2{justify-content:center;font-size:.875rem;color:var(--text-secondary)}.speed-inline-chart{max-width:37rem;margin:.75rem auto .25rem}.speed-inline-chart h2{font-size:.875rem}h2{font-size:1rem;font-weight:600;display:flex;align-items:center;gap:.5rem;margin:0 0 1rem}.speed-step-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.5rem}.speed-step{display:flex;align-items:center;flex-direction:column;padding:.75rem .25rem;min-width:0;border-radius:var(--control-radius);border:1px solid transparent}.speed-step.is-active{background:transparent;border-color:transparent}.speed-step.is-active .speed-step__icon{outline:2px solid var(--accent);outline-offset:.4rem;border-radius:50%}.speed-step.is-active h3{font-weight:700;color:var(--text)}.speed-step__icon{position:relative;color:var(--text-secondary);margin-bottom:.5rem}.speed-step.is-active .speed-step__icon{color:var(--accent-text)}.speed-step h3{font-size:.8125rem;color:var(--text-secondary);font-weight:500;margin:0 0 .25rem}.speed-step strong{font-size:1.125rem;font-weight:650;line-height:1.4}.speed-step__unit{font-size:.8125rem;color:var(--text-secondary)}.speed-chart-header{display:flex;align-items:center;justify-content:space-between;gap:1rem;margin-bottom:1rem}.speed-chart-header h2{margin:0}.speed-chart-switch{display:flex;padding:var(--tab-inset);background:var(--surface-hover);border-radius:var(--tab-radius);gap:.25rem}.speed-chart-switch button{min-height:2.25rem;padding:.375rem .75rem;border-radius:var(--control-radius);font-size:.8125rem}.speed-chart-switch button[aria-pressed=true]{background:var(--surface);font-weight:600;color:var(--accent-text)}.speed-error{color:var(--danger-text);text-align:center;font-size:.875rem;margin:1rem 0 0}.speed-error button{margin-inline-start:.5rem;min-height:2.75rem;text-decoration:underline}.speed-node-dialog{width:min(32rem,calc(100vw - 2rem));max-height:calc(100dvh - 2rem);padding:var(--card-inset);border:1px solid var(--border);border-radius:var(--card-radius);background:var(--surface);color:var(--text);box-shadow:var(--shadow-popup);margin:auto;overflow:hidden}.speed-node-dialog[open]{display:flex;flex-direction:column;gap:1rem}.speed-node-dialog::backdrop{background:var(--overlay-backdrop);backdrop-filter:blur(3px)}.speed-node-dialog header{display:flex;justify-content:space-between;align-items:center;gap:1rem}.speed-node-dialog header h2{margin:0}.speed-dialog-close{display:grid;place-items:center;min-width:2.75rem;min-height:2.75rem;border-radius:var(--control-radius)}.speed-node-dialog input{width:100%;min-height:3rem;padding:.625rem .875rem;border:1px solid var(--control-border);border-radius:var(--control-radius);background:var(--surface);color:var(--text);font:inherit;flex-shrink:0}.speed-node-list{overflow:auto;min-height:0;max-height:55dvh;padding:.125rem;display:flex;flex-direction:column;gap:.375rem}.speed-node-list p{font-size:.875rem;color:var(--text-secondary);padding:.5rem}.speed-node-option{display:flex;align-items:center;gap:.875rem;min-height:4rem;width:100%;text-align:left;padding:.75rem;border-radius:var(--control-radius);flex-shrink:0}.speed-node-option>span:not(.app-icon){min-width:0;flex:1;overflow-wrap:anywhere}.speed-node-option strong{display:block;font-size:.9375rem;font-weight:600}.speed-node-option small{display:block;font-size:.8125rem;color:var(--text-secondary);line-height:1.6}.speed-node-option[aria-pressed=true]{background:var(--accent-soft);color:var(--accent-text)}
.speed-idle{min-height:25rem;display:grid;place-items:center}.speed-go{width:min(16rem,68vw);height:auto;aspect-ratio:1;border:2px solid var(--accent);border-radius:50%;color:var(--text);font-size:2rem;font-weight:650;background:transparent;transition:background var(--duration-normal)}.speed-go:hover:not(:disabled){background:var(--accent-soft)}.speed-go:disabled{opacity:.5}.speed-connecting{height:17rem;position:relative;display:grid;place-items:center;color:var(--accent-text)}.speed-connecting__ring{position:absolute;width:13rem;height:13rem;border:3px solid var(--surface-hover);border-top-color:var(--accent);border-right-color:var(--accent);border-radius:50%;animation:speed-spin 1.5s linear infinite}.speed-result-tabs{display:flex;gap:.25rem;max-width:37rem;padding:var(--tab-inset);margin:0 auto 1.5rem;background:var(--surface-hover);border-radius:var(--tab-radius)}.speed-result-tabs button{flex:1;min-width:0;min-height:3rem;display:flex;gap:.5rem;align-items:center;justify-content:center;padding:.5rem;border-radius:var(--control-radius);font-size:.9375rem}.speed-result-tabs button[aria-pressed=true]{font-weight:700;color:var(--accent-text);background:var(--surface)}.speed-chart-header{display:none}
.speed-client-mobile{display:none}@media(max-width:45rem){.speed-client-mobile{display:inline-flex}.speed-client-desktop{display:none}}
.speed-node-list{overscroll-behavior:contain;-webkit-overflow-scrolling:touch;touch-action:pan-y pinch-zoom}
.speed-node-dialog{overscroll-behavior:contain}
@keyframes speed-spin{to{transform:rotate(360deg)}}
/* Two quiet waves identify the ready control without moving its label. */
.speed-idle{padding:1.5rem 1rem}
.speed-go{position:relative;isolation:isolate;overflow:visible;width:min(16rem,62vw);cursor:pointer;transition:background .2s ease,box-shadow .2s ease,transform .15s ease}
.speed-go::before,.speed-go::after{content:"";position:absolute;inset:-2px;border:2px solid var(--accent);border-radius:50%;pointer-events:none;z-index:-1;opacity:0}
.speed-go:not(:disabled)::before,.speed-go:not(:disabled)::after{animation:speed-ready-wave 3s cubic-bezier(.16,.55,.35,1) infinite}
.speed-go:not(:disabled)::after{animation-delay:-1.5s}
.speed-go:active:not(:disabled){transform:scale(.97);background:var(--accent-soft)}
.speed-go:disabled{cursor:default}
.speed-stages{margin-inline:auto}
@keyframes speed-ready-wave{0%{transform:scale(1);opacity:.4}75%,100%{transform:scale(1.22);opacity:0}}
@media(hover:hover){.speed-go:hover:not(:disabled){box-shadow:0 0 0 .3rem var(--accent-soft)}}
@media(prefers-reduced-motion:reduce){.speed-go{transition:none}.speed-go:not(:disabled)::before,.speed-go:not(:disabled)::after{animation:none}.speed-go:not(:disabled)::before{transform:scale(1.08);opacity:.18}.speed-go::after{display:none}.speed-go:active:not(:disabled){transform:none}}
@keyframes speed-link{from{left:0}to{left:calc(100% - .5rem)}}
@media(hover:hover){.speed-node button:hover,.speed-node-option:hover,.speed-dialog-close:hover{background:var(--surface-hover)}}
@media(max-width:45rem){.speed-stages{grid-template-columns:1fr;gap:1rem}.speed-stage-group h2{margin-bottom:.25rem}.speed-step{flex-direction:row;flex-wrap:wrap;justify-content:center;gap:.25rem;padding:.5rem .25rem}.speed-step h3{display:none}.speed-step__icon{margin:0 .25rem 0 0}.speed-step__icon>.app-icon{width:1.125rem!important;height:1.125rem!important}.speed-step__unit{width:100%;text-align:center}.speedtest-page{gap:1rem}.speed-node{flex-wrap:wrap}.speed-chart-header{flex-wrap:wrap}.speed-route{margin-bottom:1.25rem;grid-template-columns:1fr .35fr 1fr .35fr 1fr}}
@media(prefers-reduced-motion:reduce){.speed-connecting__ring{animation:none}.speed-route__link.is-active>span{animation:none;left:50%}}
/* Icon and activity ring share a square anchor, independent
   of text line boxes and the intrinsic aspect ratio of the supplied symbol. */
.speed-step{flex-direction:column;flex-wrap:nowrap;gap:0;min-width:0;padding:.75rem .25rem;container-type:inline-size}
.speed-step__icon{display:grid;place-items:center;width:2rem;height:2rem;flex:0 0 2rem;margin:0 0 .65rem;line-height:0}
.speed-step__icon>.app-icon{width:1.375rem!important;height:1.375rem!important}
.speed-step.is-active .speed-step__icon{outline:none}
.speed-step.is-active .speed-step__icon::before{content:"";position:absolute;inset:-.25rem;border:2px solid var(--accent);border-radius:50%;pointer-events:none}

.speed-step h3{display:block;margin:0 0 .25rem;line-height:1.5}
.speed-step strong{max-width:100%;white-space:nowrap;font-size:min(1.25rem,calc(160cqw / var(--digits,1)));line-height:1.5;text-align:center}
.speed-step__unit{width:auto;line-height:1.5}
/* Keep the test and its result within the viewport. Phase changes retain
   stable slots; aligning also covers completion and a restored app header. */
.speed-main-card.is-engaged{height:min(44rem,calc(100dvh - var(--header-occupied-height,4rem) - 1rem));box-sizing:border-box;display:grid;grid-template-columns:minmax(0,1fr);grid-template-rows:auto auto auto auto minmax(0,1fr) auto;grid-template-areas:"route" "stages" "phase" "chart" "visual" "actions";gap:.5rem;padding:1rem;min-height:0;overflow-anchor:none}
.is-engaged>.speed-route{grid-area:route;width:100%;margin:0 auto;max-width:32rem}
.is-engaged>.speed-stages{grid-area:stages;width:100%;margin:0 auto;padding:0;border:0}
.is-engaged .speed-stage-group h2{margin:0 0 .25rem;font-size:.8125rem;line-height:1.4}
.is-engaged .speed-step{padding:.25rem;gap:0}
.is-engaged .speed-step__icon{width:1.625rem;height:1.625rem;flex-basis:1.625rem;margin:0 0 .25rem}
.is-engaged .speed-step__icon>.app-icon{width:1.25rem!important;height:1.25rem!important}
.is-engaged .speed-step h3{margin:0;font-size:.75rem;line-height:1.4}
.is-engaged .speed-step strong{font-size:min(1.125rem,calc(160cqw / var(--digits,1)));line-height:1.3}
.is-engaged .speed-step__unit{font-size:.75rem;line-height:1.3}
.is-engaged>.speed-phase{grid-area:phase;min-height:1.5rem;font-size:.875rem}
.is-engaged>.speed-inline-chart{grid-area:chart;width:100%;margin:0 auto}
.is-engaged>.speed-inline-chart :deep(svg){height:2rem}
.speed-visual{grid-area:visual;display:grid;place-items:center;min-width:0;min-height:0}
.speedtest-page.is-engaged>.speed-page-header{display:none}
.speedtest-page{container-type:inline-size;container-name:speedtest}
.speed-visual :deep(.speed-gauge){width:100%;height:100%;max-width:24rem;min-height:0;display:grid;grid-template-rows:minmax(0,1fr) auto}
.speed-visual :deep(.speed-gauge>svg){width:100%;height:100%;min-height:0;overflow:hidden}
.speed-visual :deep(.speed-gauge__reading){margin:0;min-height:0;gap:0}
.speed-visual :deep(.speed-gauge__reading strong){font-size:clamp(1.5rem,4vh,2.5rem);line-height:1.1}
.speed-visual :deep(.speed-gauge__reading.is-long strong){font-size:clamp(1.125rem,3vh,1.75rem)}
.speed-visual :deep(.speed-gauge__reading span){font-size:.75rem;line-height:1.4}
.speed-visual :deep(svg text){font-size:16px}
.speed-visual .speed-connecting{height:100%;width:100%;min-height:0}
.speed-visual .speed-connecting__ring{width:auto;height:min(80%,13rem);max-width:80%;aspect-ratio:1}
.is-engaged>.speed-start{grid-area:actions;margin:0;align-self:end}
.is-engaged>.speed-error{grid-column:1/-1;margin:0}
@media(min-width:48rem){
 .speed-main-card.is-engaged{max-height:32rem;grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-rows:auto 1fr auto 1fr auto;grid-template-areas:"route route" "stages visual" "phase visual" "chart visual" "actions actions";column-gap:1.5rem}
 .is-engaged>.speed-stages{align-self:end}
 .is-engaged>.speed-inline-chart{align-self:start}
 .is-engaged>.speed-inline-chart :deep(svg){height:3rem}
}
@media(max-height:720px),(max-width:45rem){
 :global(body:has(.speedtest-page.is-running) .app-header){display:none}
 .speed-main-card.is-engaged{height:calc(100dvh - 1rem);max-height:none}
}
@media(max-height:720px){
 .speed-main-card.is-engaged{height:calc(100dvh - 1rem);max-height:none;padding:.75rem;gap:.375rem}
 .is-engaged .speed-route__point{gap:.125rem;font-size:.75rem}
 .is-engaged .speed-route__point>.app-icon{width:1.5rem!important;height:1.5rem!important}
 .is-engaged .speed-route__link{margin-bottom:1.1rem}
 .is-engaged .speed-stage-group h2{position:absolute;width:1px;height:1px;padding:0;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
 .is-engaged .speed-step strong{font-size:min(1rem,calc(160cqw / var(--digits,1)))}
 .is-engaged>.speed-phase{font-size:.8125rem;min-height:1.25rem}
 .speed-visual :deep(svg text){font-size:18px}
}
@media(max-height:420px) and (min-width:36rem){
 .speed-main-card.is-engaged{grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-rows:auto auto auto minmax(0,1fr) auto;grid-template-areas:"route visual" "stages visual" "phase visual" "chart visual" "actions visual";column-gap:.75rem}
 .is-engaged>.speed-inline-chart :deep(svg){height:1.5rem}
 .is-engaged>.speed-route{max-width:20rem}
}
/* Large text on narrow screens keeps the measurements readable. The path and
   phase icons already identify these labels, so their accessible names remain
   available while the duplicated captions give space to the gauge. */
@container speedtest (max-width:12em){
 .speed-main-card.is-engaged{padding:.5rem;gap:.25rem}
 .is-engaged .speed-route__point strong,.is-engaged .speed-step h3,.is-engaged .speed-stage-group h2{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
 .is-engaged .speed-route__link{margin-bottom:0}
 .is-engaged .speed-step strong{font-size:min(1.125rem,calc(160cqw / var(--digits,1)))}
}
/* Results retain the focused layout instead of growing below the fold. */
.speed-main-card.has-results{height:min(32rem,calc(100dvh - var(--header-occupied-height,4rem) - 1rem));grid-template-columns:minmax(0,1fr);grid-template-rows:auto auto auto auto minmax(1.5rem,1fr) auto auto auto;grid-template-areas:"route" "tabs" "stages" "phase" "chart" "error" "actions" "node"}
.has-results>.speed-result-tabs{grid-area:tabs;width:100%;margin:0 auto;max-width:37rem}
.has-results>.speed-result-tabs button{scroll-margin-block:0;font-size:.8125rem;min-height:2.75rem;line-height:1.3}
.has-results>.speed-result-tabs .app-icon{flex-shrink:0}
.has-results>.speed-inline-chart{align-self:center}
.has-results>.speed-node{grid-area:node;margin:0;padding-top:.375rem;gap:.25rem .5rem;font-size:.75rem}
.has-results>.speed-node button{padding:.25rem;font-size:.75rem}
.has-results>.speed-error{grid-area:error;margin:0;font-size:.75rem;line-height:1.3}
@media(min-width:48rem){
 .speed-main-card.has-results{grid-template-columns:minmax(0,1fr) minmax(0,1fr);grid-template-rows:auto minmax(0,1fr) auto auto auto;grid-template-areas:"route tabs" "stages chart" "phase chart" "error error" "actions node"}
 .has-results>.speed-stages{align-self:center}
 .has-results>.speed-node{padding:0;border:0}
}
</style>
