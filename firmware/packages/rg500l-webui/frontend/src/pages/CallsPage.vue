<script setup lang="ts">
import { t, errorText, locale } from '../i18n'
import { computed, ref, onMounted, onBeforeUnmount, watch, nextTick } from 'vue'
import EmptyState from '../components/EmptyState.vue'
import AppButton from '../components/AppButton.vue'
import AppIcon from '../components/AppIcon.vue'
import CallControls from '../components/CallControls.vue'
import VoicemailPlayer from '../components/VoicemailPlayer.vue'
import { callState, currentCalls, callBusy, callError, callAction, callLabel, callsRpc, refreshCalls, type Call } from '../composables/useCalls'
import { canonicalNumber, validNumber } from '../composables/messagesRpc'
import { formatDuration } from '../composables/callDuration'
import { audioStatus, audioError, microphonePermission, requestMicrophonePermission, syncMicrophonePermission } from '../composables/callAudio'
import '../styles/calls.css'
const secure = location.protocol === 'https:'
function microphone() { if (!secure) { const url = new URL(location.href); url.protocol = 'https:'; url.port = ''; location.assign(url.href) } else void requestMicrophonePermission() }
const number = ref(''), search = ref(''), selected = ref<string | null>(null), composing = ref(false), input = ref<HTMLInputElement>(), recordList = ref<HTMLElement>()
const canCall = computed(() => callState.value?.available && !callBusy.value && !callState.value.busy && !currentCalls.value.length)
const canDial = computed(() => canCall.value && validNumber(number.value))
const tick = ref(performance.now()), sampled = ref(performance.now())
watch(callState, () => { sampled.value = performance.now() })
function duration(call: Call) { return formatDuration((call.duration || 0) + (!call.ended && call.connected ? Math.max(0, Math.floor((tick.value - sampled.value) / 1000)) : 0)) }
function hasDuration(call: Call) { return !!call.connected || (call.duration || 0) > 0 }
const conversations = computed(() => {
  const groups = new Map<string, { number: string; calls: Call[]; latest: Call; unread: number }>()
  for (const call of callState.value?.calls || []) {
    const key = canonicalNumber(call.number || ''), existing = groups.get(key)
    if (existing) { existing.calls.push(call); if (call.timestamp > existing.latest.timestamp) existing.latest = call; if (call.voicemail?.unread) existing.unread++ }
    else groups.set(key, { number: key, calls: [call], latest: call, unread: call.voicemail?.unread ? 1 : 0 })
  }
  return [...groups.values()].sort((a, b) => b.latest.timestamp - a.latest.timestamp)
})
const filtered = computed(() => conversations.value.filter(c => !search.value.trim() || (c.number || t('未知号码')).includes(search.value.trim())))
const history = computed(() => conversations.value.find(c => c.number === selected.value)?.calls.slice().sort((a, b) => b.timestamp - a.timestamp) || [])
const voicemails = computed(() => (callState.value?.calls || []).filter(c => c.voicemail).length)
const serviceText = computed(() => ({ loading: '正在连接通话服务…', unavailable: '通话服务暂不可用', unsupported: '通话接口不可用', storage_error: '通话记录不可用' }[callState.value?.state || 'loading'] || ''))
const micLabel = computed(() => microphonePermission.value === 'granted' ? '麦克风已就绪' : ['denied', 'unsupported'].includes(microphonePermission.value) ? '麦克风未授权' : '启用麦克风')
function dial(target = number.value) { if (canCall.value && validNumber(target)) { selected.value = canonicalNumber(target); composing.value = false; void callAction('dial', { number: selected.value }) } }
function time(value: number) { return new Date(value).toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit', hour12: false }) }
function day(value: number) { return new Date(value).toLocaleDateString(locale.value, { year: 'numeric', month: 'short', day: 'numeric' }) }
function summary(call: Call) { return call.voicemail ? t('语音留言') : t(callLabel(call.state)) }
function choose(peer: string) { if (Date.now() < suppressed) return; selected.value = peer; composing.value = false; menu.value = undefined; nextTick(() => recordList.value?.scrollTo(0, 0)) }
async function create() { composing.value = true; selected.value = null; number.value = ''; menu.value = undefined; await nextTick(); input.value?.focus() }
function back() { selected.value = null; composing.value = false; menu.value = undefined }
watch(() => currentCalls.value[0]?.id, id => { if (id) { selected.value = canonicalNumber(currentCalls.value[0].number || ''); composing.value = false } }, { immediate: true })
const menu = ref<{ peer: string; x: number; y: number }>(), menuPanel = ref<HTMLElement>(), confirm = ref<HTMLDialogElement>(), deleting = ref(false)
const deletion = ref<{ method: string; number?: string; id?: string; title: string }>()
let origin: HTMLElement | undefined, held: ReturnType<typeof setTimeout> | undefined, suppressed = 0, down = { x: 0, y: 0 }
function closeMenu(restore = false) { menu.value = undefined; if (restore) origin?.focus() }
async function openMenu(peer: string, x: number, y: number, node: HTMLElement) {
  cancelHold(); origin = node; menu.value = { peer, x, y }; await nextTick()
  if (!menu.value || !menuPanel.value) return
  const v = window.visualViewport, left = (v?.offsetLeft || 0) + 8, top = (v?.offsetTop || 0) + 8
  menu.value.x = Math.max(left, Math.min(x, left + (v?.width || innerWidth) - menuPanel.value.offsetWidth - 16))
  menu.value.y = Math.max(top, Math.min(y, top + (v?.height || innerHeight) - menuPanel.value.offsetHeight - 16))
  menuPanel.value.querySelector<HTMLButtonElement>('button')?.focus({ preventScroll: true })
}
function context(e: MouseEvent, peer: string) { e.preventDefault(); const node = e.currentTarget as HTMLElement, box = node.getBoundingClientRect(); void openMenu(peer, e.clientX || box.left, e.clientY || box.bottom, node) }
function press(e: PointerEvent, peer: string) { if (e.pointerType === 'mouse') return; down = { x: e.clientX, y: e.clientY }; const node = e.currentTarget as HTMLElement; held = setTimeout(() => { suppressed = Date.now() + 800; void openMenu(peer, down.x, down.y, node) }, 500) }
function cancelHold() { clearTimeout(held) }
function move(e: PointerEvent) { if (Math.hypot(e.clientX - down.x, e.clientY - down.y) > 10) cancelHold() }
function menuKey(e: KeyboardEvent, peer: string) { if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) { e.preventDefault(); const node = e.currentTarget as HTMLElement, box = node.getBoundingClientRect(); void openMenu(peer, box.left + 32, box.top + 32, node) } }
function outside(e: PointerEvent) { if (!(e.target as Element).closest('.call-menu')) closeMenu() }
function keydown(e: KeyboardEvent) { if (menu.value && (e.key === 'Escape' || e.key === 'Tab')) closeMenu(true) }
async function askDelete(method: string, peer?: string, id?: string) { closeMenu(); deletion.value = { method, number: peer, id, title: method === 'conversation.delete' ? '删除通话会话' : method === 'voicemail.delete_all' ? '删除全部留言' : '删除留言' }; await nextTick(); confirm.value?.showModal() }
async function remove() {
  if (!deletion.value || deleting.value) return
  deleting.value = true
  try { await callsRpc(deletion.value.method, { number: deletion.value.number || '', id: deletion.value.id || '' }); confirm.value?.close(); await refreshCalls(); if (deletion.value.method === 'conversation.delete' && selected.value === deletion.value.number) back() }
  catch (error) { callError.value = error instanceof Error ? error.message : '删除失败' }
  finally { deleting.value = false }
}
let timer: ReturnType<typeof setInterval>
onMounted(() => { void syncMicrophonePermission(); timer = setInterval(() => { tick.value = performance.now() }, 250); document.addEventListener('pointerdown', outside); document.addEventListener('keydown', keydown) })
onBeforeUnmount(() => { clearInterval(timer); cancelHold(); document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', keydown) })
</script>
<template>
  <div class="calls-page" :class="{ 'has-selection': selected !== null || composing }">
    <section class="call-sidebar" :aria-label="t('通话记录')">
      <header class="call-heading"><h2>{{ t('通话') }} <small>{{ conversations.length }}</small></h2><button class="call-icon-button call-new" :aria-label="t('新建通话')" :disabled="!!currentCalls.length" @click="create"><AppIcon name="newCall" /></button></header>
      <label class="call-search"><AppIcon name="search" :size="16" /><input v-model="search" type="search" :aria-label="t('搜索')" :placeholder="t('搜索')" /></label>
      <div class="call-list"><EmptyState v-if="!filtered.length" icon="phone" :title="t(search ? '没有匹配的会话' : '暂无通话记录')" /><ul><li v-for="group in filtered" :key="group.number">
        <button class="call-select" :class="{ 'is-selected': !composing && selected === group.number }" :aria-current="selected === group.number ? 'true' : undefined" aria-haspopup="menu" @click="choose(group.number)" @contextmenu="context($event, group.number)" @pointerdown="press($event, group.number)" @pointermove="move" @pointerup="cancelHold" @pointercancel="cancelHold" @pointerleave="cancelHold" @keydown="menuKey($event, group.number)">
          <span class="call-avatar"><AppIcon name="person" :size="24" /><i v-if="group.unread" class="call-unread" :aria-label="t('未读留言')" /></span>
          <span class="call-row-text"><span class="call-row-top"><strong>{{ group.number || t('未知号码') }}</strong><time>{{ time(group.latest.timestamp) }}</time></span><span class="call-preview" :class="{ 'is-missed': group.latest.state === 'missed' }">{{ summary(group.latest) }}<template v-if="hasDuration(group.latest)"> · {{ duration(group.latest) }}</template></span></span>
        </button>
      </li></ul></div>
      <footer class="call-footer"><button class="call-microphone" :class="{ 'is-ready': microphonePermission === 'granted' }" @click="microphone"><AppIcon name="mic" :size="14" />{{ t(micLabel) }}</button><span>{{ t('语音留言') }} {{ voicemails }}</span></footer>
    </section>
    <section class="call-detail" :aria-label="t('通话')">
      <header class="call-detail-header">
        <button class="call-mobile-back call-icon-button" :aria-label="t('返回')" @click="back"><AppIcon name="back" /></button>
        <template v-if="composing"><h2>{{ t('新建通话') }}</h2><form class="call-dial" @submit.prevent="dial()"><label class="sr-only" for="call-number">{{ t('电话号码') }}</label><input id="call-number" ref="input" v-model="number" class="text-field__input" type="tel" inputmode="tel" autocomplete="tel" maxlength="32" :placeholder="t('输入电话号码')" /><AppButton icon="phone" :disabled="!canDial" @click="dial()">{{ t('呼叫') }}</AppButton></form></template>
        <template v-else-if="selected !== null"><span class="call-avatar"><AppIcon name="person" :size="24" /></span><h2>{{ selected || t('未知号码') }}</h2><div class="call-header-actions"><button class="call-icon-button" :aria-label="t('呼叫')" :disabled="!canCall || !validNumber(selected)" @click="dial(selected)"><AppIcon name="phone" /></button><button class="call-icon-button" :aria-label="t('会话操作')" aria-haspopup="menu" @click="context($event, selected)"><AppIcon name="more" /></button></div></template>
        <span v-else class="call-empty-heading">{{ t('通话记录') }}</span>
      </header>
      <div v-if="currentCalls.length" class="call-active-list"><div v-for="call in currentCalls" :key="call.id" class="call-active"><div class="call-person"><span class="call-avatar"><AppIcon :name="call.auto_answer ? 'voicemail' : 'phone'" /></span><div><strong>{{ call.number || t('未知号码') }}</strong><p role="status">{{ t(call.auto_answer ? '语音信箱' : callLabel(call.state)) }} <span v-if="call.connected" class="call-duration">{{ duration(call) }}</span></p></div></div><CallControls :call="call" /></div></div>
      <div v-if="serviceText || callError || (currentCalls.length && (audioError || audioStatus === 'opening'))" class="call-feedback"><p v-if="serviceText" role="status">{{ t(serviceText) }}</p><p v-if="callError" class="call-error" role="alert">{{ errorText(callError) }}</p><p v-if="currentCalls.length && !currentCalls[0].auto_answer && audioStatus === 'opening'" role="status">{{ t('正在连接通话音频…') }}</p><p v-if="currentCalls.length && !currentCalls[0].auto_answer && audioError" class="call-error" role="status">{{ t(audioError) }}</p></div>
      <div ref="recordList" class="call-history-scroll" tabindex="0" :aria-label="t('通话记录')">
        <EmptyState v-if="selected === null" icon="phone" :title="t('选择会话')"><AppButton v-if="!composing" variant="secondary" icon="newCall" @click="create">{{ t('新建通话') }}</AppButton></EmptyState>
        <ol v-else class="call-record-list"><li v-for="(call, index) in history" :key="call.id"><p v-if="index === 0 || day(call.timestamp) !== day(history[index - 1].timestamp)" class="call-date">{{ day(call.timestamp) }}</p><article class="call-record-card"><div class="call-record"><AppIcon :name="call.voicemail ? 'voicemail' : call.direction === 'incoming' ? 'callIncoming' : 'callOutgoing'" :size="20" /><div><strong>{{ t(call.direction === 'incoming' ? '来电' : '去电') }}<template v-if="call.voicemail"> · {{ t('语音留言') }}</template></strong><p :class="{ 'is-missed': call.state === 'missed' }">{{ t(callLabel(call.state)) }}<template v-if="hasDuration(call)"> · <span class="call-duration">{{ duration(call) }}</span></template></p></div><time>{{ time(call.timestamp) }}</time></div><VoicemailPlayer v-if="call.voicemail" :id="call.id" :duration="call.voicemail.duration" :unread="call.voicemail.unread" @read="refreshCalls" @delete="askDelete('voicemail.delete', undefined, call.id)" /></article></li></ol>
      </div>
    </section>
    <Teleport to="body"><div v-if="menu" ref="menuPanel" class="call-menu" role="menu" :aria-label="t('会话操作')" :style="{ left: menu.x + 'px', top: menu.y + 'px' }"><button role="menuitem" @click="askDelete('voicemail.delete_all', menu.peer)"><AppIcon name="voicemail" :size="16" />{{ t('删除全部留言') }}</button><button role="menuitem" @click="askDelete('conversation.delete', menu.peer)"><AppIcon name="trash" :size="16" />{{ t('删除通话会话') }}</button></div></Teleport>
    <dialog ref="confirm" class="call-confirm"><form method="dialog"><h2>{{ t(deletion?.title || '删除留言') }}</h2><div><AppButton variant="secondary" :disabled="deleting" @click="confirm?.close()">{{ t('取消') }}</AppButton><AppButton variant="danger" :disabled="deleting" @click="remove">{{ t('删除') }}</AppButton></div></form></dialog>
  </div>
</template>
