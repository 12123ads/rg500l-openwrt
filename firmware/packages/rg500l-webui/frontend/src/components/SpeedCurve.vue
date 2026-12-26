<script setup lang="ts">
import { computed } from 'vue'
import { t } from '../i18n'
import type { SpeedSample } from '../composables/useSpeedtest'
const props=defineProps<{samples:SpeedSample[];seconds:number}>()
const scale=computed(()=>Math.max(100,...props.samples.map(s=>s.mbps))*1.1)
// The LAN test runs for `seconds`; the internet run reports elapsed since it
// started, so the axis follows the samples instead of pinning the curve at the
// right edge once the LAN duration is passed.
const span=computed(()=>Math.max(props.seconds,...props.samples.map(s=>s.t)))
function path(phase:string) {
  const samples=props.samples.filter(s=>s.phase===phase)
  let smooth=0
  const points=samples.map((s,i)=>{smooth=i? smooth*.45+s.mbps*.55:s.mbps;return [8+Math.min(1,s.t/span.value)*584,112-Math.min(1,smooth/scale.value)*104]})
  if(!points.length)return ''
  // Midpoint quadratic interpolation softens visual noise without changing measured results.
  let d=`M${points[0][0]} ${points[0][1]}`
  for(let i=1;i<points.length;i++){const prev=points[i-1],p=points[i];d+=` Q${prev[0]} ${prev[1]} ${(prev[0]+p[0])/2} ${(prev[1]+p[1])/2}`}
  const last=points.at(-1)!;return d+` L${last[0]} ${last[1]}`
}
</script>
<template>
  <div class="speed-curve">
    <svg viewBox="0 0 600 120" preserveAspectRatio="none" role="img" :aria-label="t('下行和上行速率曲线')"><path d="M8 8H592 M8 60H592 M8 112H592" class="speed-curve__grid" /><path :d="path('download')" class="speed-curve__download"/><path :d="path('upload')" class="speed-curve__upload"/></svg>
  </div>
</template>
<style scoped>
.speed-curve{width:100%;min-width:0}.speed-curve__scale{display:flex;justify-content:space-between;font-size:.8125rem;color:var(--text-secondary);font-variant-numeric:tabular-nums}svg{display:block;width:100%;height:3.5rem;margin-block:0}path{fill:none;vector-effect:non-scaling-stroke}.speed-curve__grid{stroke:var(--divider);stroke-width:1}.speed-curve__download,.speed-curve__upload{stroke-width:2;stroke-linejoin:round;stroke-linecap:round}.speed-curve__download{stroke:var(--accent)}.speed-curve__upload{stroke:var(--upload);stroke-dasharray:5 4}.speed-curve__legend{display:flex;gap:1.5rem;justify-content:center;color:var(--text-secondary);font-size:.8125rem}.speed-curve__legend span{display:flex;align-items:center;gap:.5rem}.speed-curve__legend i{width:1rem;border-top:2px solid var(--accent)}.speed-curve__legend span+span i{border-color:var(--upload);border-top-style:dashed}
</style>
