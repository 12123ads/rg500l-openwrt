<script setup lang="ts">
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import AppIcon from './AppIcon.vue'
import { t } from '../i18n'
import { callsRpc, currentCalls, callBusy } from '../composables/useCalls'
import { formatDuration } from '../composables/callDuration'
import { selectPlayback, pausePlayback, releasePlayback } from '../composables/voicemailPlayback'
const props = defineProps<{ id: string; duration: number; unread: boolean }>()
const emit = defineEmits<{ read: []; delete: [] }>()
const audio = ref<HTMLAudioElement>(), playing = ref(false), position = ref(0), failed = ref(false)
const url = computed(() => '/api/voicemail?id=' + props.id)
const total = computed(() => Number.isFinite(audio.value?.duration) && audio.value!.duration > 0 ? audio.value!.duration : props.duration)
async function play() {
  if (!audio.value || currentCalls.value.length || callBusy.value) return
  failed.value = false
  if (playing.value) { audio.value.pause(); return }
  selectPlayback(audio.value)
  try { await audio.value.play(); if (props.unread) { await callsRpc('voicemail.read', { id: props.id }); emit('read') } }
  catch { failed.value = true }
}
function seek(event: Event) { if (audio.value) audio.value.currentTime = Number((event.target as HTMLInputElement).value) }
watch([currentCalls, callBusy], ([calls, busy]) => { if (calls.length || busy) pausePlayback() })
onBeforeUnmount(() => releasePlayback(audio.value))
</script>
<template>
  <div class="vm-player" :class="{ 'is-unread': unread }">
    <audio ref="audio" :src="url" preload="metadata" @play="playing = true" @pause="playing = false" @ended="playing = false" @timeupdate="position = audio?.currentTime || 0" @error="failed = true" />
    <button class="vm-play" type="button" :aria-label="t(playing ? '暂停' : '播放留言')" :disabled="!!currentCalls.length || callBusy" @click="play"><AppIcon :name="playing ? 'pause' : 'play'" :size="18" /></button>
    <div class="vm-timeline"><input type="range" min="0" :max="total || 1" step="0.1" :value="position" :aria-label="t('留言进度')" :aria-valuetext="formatDuration(position)" :style="{ '--progress': `${total ? position / total * 100 : 0}%` }" @input="seek" /><div class="vm-time"><span>{{ formatDuration(position) }}</span><span v-if="failed" role="status">{{ t('播放失败') }}</span><span>{{ formatDuration(total) }}</span></div></div>
    <span v-if="unread" class="vm-dot" :aria-label="t('未读留言')" />
    <a class="vm-download" :href="url + '&download=1'" :aria-label="t('下载留言')"><AppIcon name="download" :size="18" /></a>
    <button class="vm-delete" type="button" :disabled="!!currentCalls.length || callBusy" :aria-label="t('删除留言')" @click="emit('delete')"><AppIcon name="trash" :size="18" /></button>
  </div>
</template>
<style scoped>
.vm-player { display:flex; align-items:center; gap:.25rem; padding:.375rem; margin-top:.625rem; background:var(--surface-hover); border-radius:var(--radius-md); min-width:0; flex-wrap:wrap; }
.vm-play,.vm-download,.vm-delete { flex:none; width:2.75rem; height:2.75rem; display:grid; place-items:center; border-radius:50%; }
.vm-play { background:var(--accent-fill); color:var(--on-accent); --focus-indicator:var(--on-accent); width:1.875rem; height:1.875rem; margin:.4375rem; position:relative; }
.vm-play::before { content:''; position:absolute; inset:-.4375rem; }
.vm-timeline { flex:1; min-width:2rem; }
.vm-time { display:flex; justify-content:space-between; flex-wrap:wrap; gap:0 .25rem; color:var(--text-secondary); font-size:var(--font-xs); font-variant-numeric:lining-nums tabular-nums; }
.vm-dot { width:.375rem; height:.375rem; background:var(--accent); border-radius:50%; flex:none; }
input { appearance:none; -webkit-appearance:none; display:block; width:100%; margin:.625rem 0 .375rem; height:.375rem; border-radius:1rem; background:linear-gradient(to right,var(--accent) var(--progress),var(--control-border) var(--progress)); cursor:pointer; }
input:focus-visible { outline:2px solid var(--focus); outline-offset:4px; }
input::-webkit-slider-thumb { appearance:none; width:.875rem; height:.875rem; border-radius:50%; background:var(--accent); }
input::-moz-range-thumb { border:0; width:.875rem; height:.875rem; border-radius:50%; background:var(--accent); }
.vm-download { color:var(--accent-text); border-inline-start:1px solid var(--border); border-radius:0; }
.vm-delete { color:var(--danger-text); }
.vm-delete:hover { background:var(--danger-soft); }
.vm-delete:disabled,.vm-play:disabled { opacity:.5; }
audio { display:none; }
@container workspace (max-width:20rem) { .vm-timeline { min-width:calc(100% - 4rem); } .vm-download { margin-inline-start:auto; } }
</style>
