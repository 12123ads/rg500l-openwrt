<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount, nextTick, watch } from 'vue'
import { t } from '../i18n'
import AppButton from './AppButton.vue'
import AppIcon from './AppIcon.vue'
import { callAction, callBusy, callState, callsRpc, type Call } from '../composables/useCalls'
import { microphoneMuted, audioStatus, openCallAudio } from '../composables/callAudio'
const props = defineProps<{ call: Call }>()
const keypad = ref(false), panel = ref<HTMLElement>(), trigger = ref<HTMLButtonElement>()
async function toggleKeypad() { keypad.value = !keypad.value; await nextTick(); if (keypad.value) panel.value?.querySelector<HTMLButtonElement>('button')?.focus() }
function closeKeypad(restore = false) { keypad.value = false; if (restore) trigger.value?.focus() }
function outside(e: PointerEvent) { if (!(e.target as Element).closest('.call-keypad-wrap')) closeKeypad() }
function escape(e: KeyboardEvent) { if (e.key === 'Escape' && keypad.value) { e.preventDefault(); closeKeypad(true) } }
function mute() { if (audioStatus.value === 'idle') void openCallAudio(callsRpc); else microphoneMuted.value = !microphoneMuted.value }
watch(() => props.call.state, state => { if (state !== 'active') closeKeypad() })
onMounted(() => { document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape) })
onBeforeUnmount(() => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape) })
</script>
<template>
  <div class="call-actions">
    <template v-if="call.state === 'ringing'">
      <AppButton class="call-to-voicemail" variant="secondary" icon="voicemail" :disabled="callBusy || !callState?.available" @click="callAction('voicemail')">{{ t('语音信箱') }}</AppButton>
      <AppButton variant="danger" icon="hangup" :disabled="callBusy || !callState?.available" @click="callAction('hangup')">{{ t('拒接') }}</AppButton>
      <AppButton variant="success" icon="phone" :disabled="callBusy || !callState?.available" @click="callAction('answer')">{{ t('接听') }}</AppButton>
    </template>
    <template v-else>
      <button v-if="!call.auto_answer" class="call-icon-button" :class="{ 'is-pressed': microphoneMuted }" :aria-label="t(microphoneMuted ? '取消麦克风静音' : '麦克风静音')" :aria-pressed="microphoneMuted" @click="mute"><AppIcon name="mic" /></button>
      <div v-if="call.state === 'active' && !call.auto_answer" class="call-keypad-wrap">
        <button ref="trigger" class="call-icon-button" :aria-label="t('通话按键')" :aria-expanded="keypad" aria-haspopup="dialog" @click="toggleKeypad"><AppIcon name="keypad" /></button>
        <div v-if="keypad" ref="panel" class="call-keypad" role="dialog" :aria-label="t('通话按键')"><button v-for="key in '123456789*0#'" :key="key" :disabled="callBusy" @click="callAction('dtmf', { tone: key })">{{ key }}</button></div>
      </div>
      <AppButton class="call-hangup" variant="danger" icon="hangup" :aria-label="t('挂断')" :disabled="callBusy || !callState?.available" @click="callAction('hangup')" />
    </template>
  </div>
</template>
