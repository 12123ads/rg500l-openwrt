<script setup lang="ts">
import { computed, onMounted, onBeforeUnmount, ref, watch } from 'vue'
import { t, errorText } from '../i18n'
import { authState, activateDevice, refreshAuth } from '../composables/useAuth'
import SettingsGroup from './SettingsGroup.vue'
import SettingsRow from './SettingsRow.vue'
import AppModal from './AppModal.vue'
const open=ref(false), code=ref(''), error=ref(''), busy=ref(false)
const state=computed(() => authState.value?.activation)
const valid=computed(() => /^A1\.[A-Za-z0-9_+/-]{86}$/.test(code.value))
const status=computed(() => state.value?.license==='valid' ? state.value.rf==='pending' ? '已激活，等待射频就绪' : '已激活' : state.value?.license==='none' ? '未激活' : '正在读取设备信息…')
const polling=computed(() => open.value || state.value?.license==='waiting' || state.value?.license==='valid' && state.value.rf==='pending')
let timer: ReturnType<typeof setTimeout> | undefined, mounted=false, refreshing=false
async function poll() {
  clearTimeout(timer)
  if (!mounted || !polling.value || refreshing) return
  refreshing=true
  try { if (!document.hidden && !busy.value) await refreshAuth() }
  finally { refreshing=false }
  if (mounted && polling.value) timer=setTimeout(poll,1500)
}
watch(open,() => { clearTimeout(timer);code.value='';error.value='';void poll() })
onMounted(async () => { mounted=true;await refreshAuth();if(mounted) void poll() })
onBeforeUnmount(() => { mounted=false;clearTimeout(timer);code.value='' })
async function submit() {
  if (!valid.value || busy.value || state.value?.applying) return
  busy.value=true;error.value=''
  try { await activateDevice(code.value);code.value='' }
  catch(cause) { error.value=cause instanceof Error ? cause.message : '暂时无法连接设备' }
  finally { busy.value=false }
}
</script>
<template>
  <SettingsGroup v-if="state && state.license!=='not_required'" title="设备激活">
    <SettingsRow label="激活状态"><span>{{ t(status) }}</span></SettingsRow>
    <div v-if="state.license!=='valid'" class="activation-actions"><button type="button" class="app-button app-button--secondary" @click="open=true">{{ t('设备激活') }}</button></div>
  </SettingsGroup>
  <AppModal v-if="open" title="设备激活" :busy="busy || state?.applying" @close="open=false">
    <p v-if="state?.license==='valid'" role="status">{{ t(status) }}</p>
    <form v-else id="air6-activation-form" class="activation-form" @submit.prevent="submit">
      <template v-if="state?.machine">
        <label for="air6-machine">{{ t('本机机器码') }}</label>
        <textarea id="air6-machine" class="wifi-input activation-machine" :value="state.machine" readonly @focus="($event.target as HTMLTextAreaElement).select()" />
        <a href="https://lic.tyflow.asia/air6lic/" target="_blank" rel="noopener noreferrer">{{ t('申请解锁码') }}</a>
        <label for="air6-license">{{ t('解锁码') }}</label>
        <input id="air6-license" v-model="code" class="wifi-input" type="text" maxlength="89" autocomplete="off" autocapitalize="off" :spellcheck="false" :disabled="busy || state?.applying" :placeholder="t('A1. 开头，共 89 位')" />
      </template>
      <p v-else role="status">{{ t('正在读取设备信息…') }}</p>
      <p v-if="error || state?.error" class="activation-error" role="alert">{{ errorText(error || state?.error) }}</p>
    </form>
    <template #footer>
      <button type="button" class="app-button app-button--secondary" :disabled="busy || state?.applying" @click="open=false">{{ t('关闭窗口') }}</button>
      <button v-if="state?.license!=='valid'" form="air6-activation-form" type="submit" class="app-button app-button--primary" :disabled="!state?.machine || !valid || busy || state?.applying">{{ busy || state?.applying ? t('正在激活…') : t('激活') }}</button>
    </template>
  </AppModal>
</template>
<style scoped>
.activation-actions { display:flex; justify-content:flex-end; padding-top:var(--card-inset); }
.activation-form { display:grid; gap:1rem; min-width:0; }
.activation-form label { font-weight:var(--weight-semibold); }
.activation-machine { min-height:5rem; resize:vertical; overflow-wrap:anywhere; }
.activation-error { color:var(--danger-text); }
</style>
