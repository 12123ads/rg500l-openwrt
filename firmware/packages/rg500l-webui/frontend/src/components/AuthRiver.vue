<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { tokenChannels } from '../composables/designTokens'
let themeObserver: MutationObserver
const canvas = ref<HTMLCanvasElement>()
let frame = 0, last = 0, elapsed = 0, disposed = false
let context: CanvasRenderingContext2D | null = null, pixels: ImageData | undefined
let palette: Uint8Array
let previousPalette: Uint8Array | undefined, blendedPalette: Uint8Array | undefined, paletteStarted = 0
const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
// Canvas and CSS share the same accent-derived tokens. No independent palette.
function makePalette() {
  const start = tokenChannels('--river-start'), end = tokenChannels('--river-end')
  palette = new Uint8Array(1024 * 3)
  for (let i = 0; i < 1024; i++) {
    const amount = i / 1023
    for (let j = 0; j < 3; j++) palette[i * 3 + j] = Math.round(start[j] + (end[j] - start[j]) * amount)
  }
}

function draw() {
  if (!context || !pixels) return
  let colors = palette
  if (previousPalette) {
    const progress = Math.min(1, (performance.now() - paletteStarted) / 420)
    const amount = progress * progress * (3 - 2 * progress)
    if (progress >= 1 || motion.matches) { previousPalette = undefined; blendedPalette = undefined }
    else {
      blendedPalette ??= new Uint8Array(palette.length)
      for (let i = 0; i < palette.length; i++) blendedPalette[i] = Math.round(previousPalette[i] + (palette[i] - previousPalette[i]) * amount)
      colors = blendedPalette
    }
  }
  const { width, height, data } = pixels, t = elapsed / 1000
  for (let y = 0; y < height; y++) {
    const v = y / height
    const bend = .24*Math.sin(v*5.2+t*.17) + .1*Math.sin(v*9.3-t*.11)
    for (let x = 0; x < width; x++) {
      const u = x / width
      const flow = u*4.2 + bend*2.6 + .18*Math.sin(u*5-v*3+t*.14) - t*.15
      const wave = .5 + .5*Math.sin(flow*2.4 + v*2)
      const ripple = Math.pow(.5 + .5*Math.sin(flow*6.2-v*2.1+t*.08), 12)
      const amount = Math.min(1, .22 + .65*wave + .13*ripple)
      const position = (amount*1023) | 0, at = (y*width+x)*4
      const depth = 1
      data[at]=colors[position*3]*depth;data[at+1]=colors[position*3+1]*depth;data[at+2]=colors[position*3+2]*depth;data[at+3]=255
    }
  }
  context.putImageData(pixels, 0, 0)
}
function tick(time: number) {
  if (disposed || document.hidden || motion.matches) { frame=0;last=0;return }
  if (!last || time-last>=42) { if (last) elapsed+=Math.min(time-last,100);last=time;draw() }
  frame=requestAnimationFrame(tick)
}
function resume() { cancelAnimationFrame(frame);frame=0;last=0;draw();if (!document.hidden && !motion.matches && !disposed) frame=requestAnimationFrame(tick) }
function resize() {
  if (!canvas.value || !context) return
  const aspect = Math.max(.4, Math.min(2.6, innerWidth / innerHeight))
  canvas.value.width=Math.round(Math.sqrt(26000*aspect));canvas.value.height=Math.round(Math.sqrt(26000/aspect))
  pixels=context.createImageData(canvas.value.width,canvas.value.height);draw()
}
function updatePalette() {
  previousPalette = document.documentElement.dataset.appearanceTransition === 'fade' && !motion.matches ? (blendedPalette || palette)?.slice() : undefined
  blendedPalette = undefined;paletteStarted = performance.now();makePalette();draw()
}
onMounted(() => {
  themeObserver = new MutationObserver(updatePalette);themeObserver.observe(document.documentElement,{attributes:true,attributeFilter:['data-theme','style','class']})
  context=canvas.value!.getContext('2d', { alpha: false });makePalette();resize();resume()
  motion.addEventListener('change', resume);document.addEventListener('visibilitychange',resume);window.addEventListener('resize',resize)
})
onBeforeUnmount(() => { disposed=true;themeObserver?.disconnect();cancelAnimationFrame(frame);motion.removeEventListener('change',resume);document.removeEventListener('visibilitychange',resume);window.removeEventListener('resize',resize) })
</script>
<template><div class="auth-river" aria-hidden="true"><canvas ref="canvas" /><div class="auth-river__veil" /></div></template>
