<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
const props=defineProps<{ rate: number; phase: string; busy: boolean }>()
const values=[0,5,10,25,50,100,250,500,1000]
const reading=computed(()=>props.busy && (props.phase==='download'||props.phase==='upload') ? Math.max(0,props.rate).toFixed(1) : '—')
const position=computed(()=>{const v=Math.max(0,Math.min(1000,props.rate));const i=values.findIndex((_n,i)=>i<values.length-1&&v<=values[i+1]);if(i<0)return 1;return (i+(v-values[i])/(values[i+1]-values[i]))/(values.length-1)})
const ticks = computed(() => values.map((value,index) => { const a=(135+index/8*270)*Math.PI/180; return {value,x:200+126*Math.cos(a),y:190+126*Math.sin(a),x1:200+145*Math.cos(a),y1:190+145*Math.sin(a),x2:200+153*Math.cos(a),y2:190+153*Math.sin(a)} }))
</script>
<template>
  <div class="speed-gauge" :class="{ 'is-upload':phase === 'upload' }">
    <svg viewBox="0 0 400 340" role="img" :aria-label="t('测速仪表，最高刻度 1000 Mbps')">
      <path class="speed-gauge__track" d="M90.4 299.6 A155 155 0 1 1 309.6 299.6" pathLength="1000" />
      <path v-if="rate > 0" class="speed-gauge__fill" d="M90.4 299.6 A155 155 0 1 1 309.6 299.6" pathLength="1000" :stroke-dasharray="`${position*1000} 1000`" />
      <g v-for="tick in ticks" :key="tick.value"><line :x1="tick.x1" :y1="tick.y1" :x2="tick.x2" :y2="tick.y2" /><text :x="tick.x" :y="tick.y" dominant-baseline="middle" text-anchor="middle">{{ tick.value }}</text></g>
      <g class="speed-gauge__needle" :style="{transform:`rotate(${-45+position*270}deg)`}"><path d="M96 190 L201 185 L207 190 L201 195 Z" /></g>
      <circle cx="200" cy="190" r="10" class="speed-gauge__hub" />
    </svg>
    <div class="speed-gauge__reading" :class="{'is-long':reading.length>7}"><strong>{{ reading }}</strong><span>Mbps</span></div>
  </div>
</template>
<style scoped>
.speed-gauge{position:relative;width:min(100%,24rem);margin:auto;--gauge-color:var(--accent)}.speed-gauge.is-upload{--gauge-color:var(--upload)}
svg{display:block;width:100%;overflow:visible}.speed-gauge__track,.speed-gauge__fill{fill:none;stroke:var(--surface-hover);stroke-width:18;stroke-linecap:round}.speed-gauge__fill{stroke:var(--gauge-color);transition:stroke-dasharray .35s ease}line{stroke:var(--text-secondary);stroke-width:1.5}text{fill:var(--text-secondary);font:500 13px var(--font);font-variant-numeric:tabular-nums}.speed-gauge__needle{transform-origin:200px 190px;transition:transform .35s cubic-bezier(.2,.7,.2,1)}.speed-gauge__needle path{fill:var(--gauge-color)}.speed-gauge__hub{fill:var(--surface);stroke:var(--gauge-color);stroke-width:5}.speed-gauge__reading{position:absolute;left:15%;right:15%;top:80%;text-align:center;display:flex;align-items:baseline;justify-content:center;gap:.5rem;font-variant-numeric:tabular-nums}.speed-gauge__reading strong{font-size:clamp(2rem,4vw,2.75rem);font-weight:700;line-height:1.2}.speed-gauge__reading span{color:var(--text-secondary);font-size:.875rem}
@media(prefers-reduced-motion:reduce){.speed-gauge__fill,.speed-gauge__needle{transition:none}}
.speed-gauge__reading{position:static;display:grid;justify-items:center;gap:.125rem;width:100%;margin-top:-.25rem;min-height:4.5rem}
.speed-gauge__reading strong{max-width:100%;overflow-wrap:anywhere;font-size:clamp(1.75rem,6vw,2.75rem);line-height:1.2}
.speed-gauge__reading.is-long strong{font-size:clamp(1.25rem,4vw,2rem)}
.speed-gauge__reading span{line-height:1.5}
</style>
