<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { authState, authLoading, authFailure, refreshAuth, login, changePassword, logout, deferActivation, activateDevice, buttonAuth } from '../composables/useAuth'
import { passwordRules } from '../composables/passwordPolicy'
import PasswordField from '../components/WifiPasswordField.vue'
import AuthRiver from '../components/AuthRiver.vue'
import AppearancePicker from '../components/AppearancePicker.vue'
import LanguagePicker from '../components/LanguagePicker.vue'
import LoginInfoCapsule from '../components/LoginInfoCapsule.vue'
import AppIcon from '../components/AppIcon.vue'
import Raw1Recovery from '../components/Raw1Recovery.vue'
import InfoHint from '../components/InfoHint.vue'
import '../styles/auth.css'
const password=ref(''), confirmation=ref(''), error=ref(''), busy=ref(false)
const licenseCode=ref(''), copied=ref(false)
const activation=computed(() => authState.value?.activation)
const storageStep=computed(() => authState.value?.authenticated && authState.value.setup==='storage')
const activationStep=computed(() => authState.value?.authenticated && authState.value.setup==='activation')
const waitingStep=computed(() => storageStep.value || activationStep.value)
const machinePreview=computed(() => activation.value?.machine ? activation.value.machine.slice(0,12)+'…'+activation.value.machine.slice(-8) : '')
const validLicense=computed(() => /^A1\.[A-Za-z0-9_+/-]{86}$/.test(licenseCode.value))
let activationTimer: ReturnType<typeof setTimeout> | undefined, copyTimer: ReturnType<typeof setTimeout> | undefined, active=true
async function pollActivation() {
  if (!active || !waitingStep.value) return
  if (!document.hidden && !busy.value) await refreshAuth()
  if (active && waitingStep.value) activationTimer=setTimeout(pollActivation,1200)
}
watch(waitingStep,value => { clearTimeout(activationTimer);if(value) activationTimer=setTimeout(pollActivation,1000) },{immediate:true})
async function copyMachine() {
  const text=activation.value?.machine;if(!text) return
  let ok=false
  try { await navigator.clipboard.writeText(text);ok=true } catch {
    const field=document.createElement('textarea');field.value=text;field.className='auth-copy-buffer';field.setAttribute('readonly','');document.body.append(field);field.select();field.setSelectionRange(0,text.length)
    try { ok=document.execCommand('copy') } finally { field.remove() }
  }
  if(ok) { copied.value=true;clearTimeout(copyTimer);copyTimer=setTimeout(() => copied.value=false,1800) } else error.value='复制失败，请重试'
}
async function submitLicense() {
  if(busy.value || activation.value?.applying || !validLicense.value) return
  busy.value=true;error.value=''
  try { await activateDevice(licenseCode.value);licenseCode.value='' }
  catch(cause) { error.value=cause instanceof Error?cause.message:'暂时无法连接设备' }
  finally { busy.value=false }
}
const factoryStep=computed(() => authState.value?.setup==='factory' || !!authState.value?.qraw_restore)
const setup=computed(() => authState.value?.must_change===true)
const change=computed(() => !storageStep.value && !activationStep.value && !factoryStep.value && authState.value?.authenticated && authState.value.must_change)
const rules = computed(() => change.value ? passwordRules(password.value) : [])
const rulesMet = computed(() => rules.value.every(rule => rule.valid))
const confirming = ref(false)
const mismatch = computed(() => change.value && confirmation.value !== '' && password.value !== confirmation.value
  && (!confirming.value || !password.value.startsWith(confirmation.value)))
const submitDisabled = computed(() => busy.value || (change.value && (!rulesMet.value || password.value !== confirmation.value)))
watch([password, confirmation], () => { if (change.value) error.value = '' })
const phase=computed(() => authLoading.value ? 'loading' : !authState.value ? 'offline' : factoryStep.value ? 'factory' : storageStep.value ? 'storage' : activationStep.value ? 'activation' : change.value ? 'change' : 'login')
const hint=computed(() => authState.value?.default_kind==='label' ? '请输入设备底部标签的管理密码' : authState.value?.default_kind==='sn' ? '默认密码为设备 SN' : authState.value?.default_kind==='empty' ? '默认空密码' : '')
const buttonAvailable=computed(()=>phase.value==='login' && authState.value?.button_auth_available===true)
const buttonState=ref<'preparing'|'waiting'|'unavailable'>('preparing')
const buttonHint=computed(()=>{
  if(buttonState.value==='waiting') return authState.value?.button_auth_location==='rear'
    ? '密码太复杂不想输入？尝试按一下机身后部辅助按钮！'
    : '密码太复杂不想输入？尝试按一下机身前面板辅助按钮！'
  return buttonState.value==='unavailable' ? '辅助按钮登录暂不可用，另一页面可能正在等待。请稍后重试或输入标签密码。' : '正在准备辅助按钮登录，请稍候。'
})
let buttonChallenge='',buttonGeneration=0,buttonTimer:ReturnType<typeof setTimeout>|undefined
async function revokeButton(challenge:string) {
 for(let attempt=0;attempt<3;attempt++) {
  try {await buttonAuth('cancel',challenge);return}
  catch {if(attempt<2)await new Promise(resolve=>setTimeout(resolve,200*(attempt+1)))}
 }
}
function cancelButton() {
 ++buttonGeneration;clearTimeout(buttonTimer)
 buttonState.value='preparing'
 const challenge=buttonChallenge;buttonChallenge=''
 if(challenge)void revokeButton(challenge)
}
async function pollButton(generation:number) {
 if(!active || generation!==buttonGeneration || !buttonAvailable.value || document.hidden)return
 try {
  if(!buttonChallenge) {
   buttonChallenge=Array.from(crypto.getRandomValues(new Uint8Array(32)),x=>x.toString(16).padStart(2,'0')).join('')
   const challenge=buttonChallenge
   const next=await buttonAuth('start',challenge)
   if(!active || generation!==buttonGeneration) { void revokeButton(challenge);return }
   buttonState.value=next.waiting?'waiting':'unavailable'
  } else {
   const next=await buttonAuth('poll',buttonChallenge,()=>{
    const current=active && generation===buttonGeneration && !document.hidden && buttonAvailable.value
    // A consumed challenge must not be cancelled by the login view unmount.
    if(current)buttonChallenge=''
    return current
   })
   if(next.authenticated)return
   if(generation!==buttonGeneration)return
   if(next.expired || next.waiting===false) {buttonChallenge='';buttonState.value='preparing'}
  }
 } catch { if(generation===buttonGeneration){buttonChallenge='';buttonState.value='unavailable'} }
 if(active && generation===buttonGeneration && buttonAvailable.value)buttonTimer=setTimeout(()=>pollButton(generation),1200)
}
function startButton(){cancelButton();if(buttonAvailable.value && !document.hidden)void pollButton(buttonGeneration)}
watch(buttonAvailable,startButton,{immediate:true})
function buttonVisibility(){if(document.hidden)cancelButton();else startButton()}
document.addEventListener('visibilitychange',buttonVisibility)
async function later() {
  if(busy.value || activation.value?.applying) return
  busy.value=true;error.value=''
  try { await deferActivation() } catch(cause) { error.value=cause instanceof Error?cause.message:'暂时无法连接设备' }
  finally { busy.value=false }
}
watch(phase, async () => {
  confirming.value=false
  password.value=confirmation.value=error.value=''
  await nextTick();document.getElementById('auth-title')?.focus({preventScroll:true})
})
async function submit() {
  if (submitDisabled.value) return
  error.value=''
  busy.value=true
  try { if (change.value) await changePassword(password.value,confirmation.value);else await login(password.value) }
  catch (cause) { error.value=cause instanceof Error ? cause.message : '暂时无法连接设备' }
  finally { busy.value=false }
}
async function cancel() { busy.value=true;try { await logout() } catch (cause) { error.value=String((cause as Error).message) } finally { busy.value=false } }
onBeforeUnmount(() => { active=false;cancelButton();document.removeEventListener('visibilitychange',buttonVisibility);clearTimeout(activationTimer);clearTimeout(copyTimer);password.value=confirmation.value=licenseCode.value='' })
</script>
<template>
  <div class="auth-page">
    <AuthRiver />
    <header class="auth-header"><span class="wordmark">39Wrt<span>FWA</span></span><div class="auth-header-actions"><LanguagePicker /><AppearancePicker /></div></header>
    <main class="auth-main">
      <Transition name="auth-step" mode="out-in">
        <section :key="phase" class="auth-card" :aria-busy="busy || authLoading" aria-labelledby="auth-title">
          <div class="auth-emblem" aria-hidden="true"><AppIcon name="lock" :size="30" /></div>
          <template v-if="phase==='loading'"><h1 id="auth-title" tabindex="-1" role="status">{{ t('正在连接设备') }}</h1><span class="auth-loader" /></template>
          <template v-else-if="phase==='offline'"><h1 id="auth-title" tabindex="-1">{{ t('连接暂时中断') }}</h1><p class="auth-description" role="alert">{{ errorText(authFailure) }}</p><button class="app-button app-button--primary auth-submit" @click="refreshAuth">{{ t('重新连接') }}</button></template>
          <template v-else-if="factoryStep">
            <Raw1Recovery v-if="authState?.qraw_restore" :recovery="authState.qraw_restore" partition="qraw" />
            <Raw1Recovery v-else-if="authState?.raw1_restore" :recovery="authState.raw1_restore" />
            <Raw1Recovery v-else-if="authState?.fhdata_restore" :recovery="authState.fhdata_restore" partition="fh_data" />
            <template v-else>
            <h1 id="auth-title" tabindex="-1">{{ t('原厂信息读取失败') }}</h1>
            <p class="auth-description" role="alert">{{ t('无法读取设备的出厂设置，请检查原厂数据后重试。') }}</p>
            <button type="button" class="app-button app-button--secondary auth-submit" @click="refreshAuth">{{ t('重试') }}</button>
            </template>
          </template>
          <template v-else-if="storageStep">
            <div class="auth-step-label">{{ t('设备初始化') }}</div>
            <h1 id="auth-title" tabindex="-1">{{ t('正在准备设备存储') }}</h1>
            <p class="auth-description" role="status">{{ t('设备存储尚未就绪，请稍后重试') }}</p><span class="auth-loader" />
            <button type="button" class="auth-back" :disabled="busy" @click="cancel">{{ t('返回登录') }}</button>
          </template>
          <template v-else-if="activationStep">
            <div class="auth-step-label">{{ t('设备初始化') }}</div>
            <h1 id="auth-title" tabindex="-1">{{ t('设备激活') }}</h1>
            <Transition name="auth-step" mode="out-in">
              <div v-if="!activation?.machine" key="waiting" class="auth-activation-wait" role="status">
                <p class="auth-description">{{ t('正在读取设备信息…') }}</p><span class="auth-loader" />
              </div>
              <form v-else key="ready" novalidate @submit.prevent="submitLicense">
                <div class="auth-field">
                  <label id="machine-label">{{ t('本机机器码') }}</label>
                  <div class="auth-machine" aria-labelledby="machine-label">
                    <code>{{ machinePreview }}</code>
                    <button type="button" class="auth-copy" :aria-label="copied?t('机器码已复制'):t('复制完整机器码')" @click="copyMachine">{{ copied?t('已复制'):t('复制') }}</button>
                  </div>
                  <a class="auth-license-link" href="https://lic.tyflow.asia/air6lic/" target="_blank" rel="noopener noreferrer">{{ t('申请解锁码') }}<AppIcon name="chevronRight" :size="12" /></a>
                </div>
                <div class="auth-field">
                  <label for="license-code">{{ t('解锁码') }}</label>
                  <input id="license-code" v-model="licenseCode" class="wifi-input" type="text" maxlength="89" minlength="89" :placeholder="t('A1. 开头，共 89 位')" autocomplete="off" autocapitalize="off" :spellcheck="false" :disabled="busy || activation?.applying" :aria-invalid="!!licenseCode && !validLicense" aria-describedby="license-error" />
                </div>
                <p v-if="error || activation?.error" id="license-error" class="auth-error" role="alert">{{ errorText(error || activation?.error) }}</p>
                <button class="app-button app-button--primary auth-submit" type="submit" :disabled="busy || activation?.applying || !validLicense">{{ busy || activation?.applying ? t('正在激活…') : t('激活并继续') }}<AppIcon v-if="!busy && !activation?.applying" name="chevronRight" :size="16" /></button>
              </form>
            </Transition>
            <p v-if="error && !activation?.machine" class="auth-error" role="alert">{{ errorText(error) }}</p>
            <button type="button" class="auth-back" :disabled="busy || activation?.applying" @click="later">{{ t('稍后激活') }}</button>
          </template>
          <template v-else>
            <div v-if="setup" class="auth-step-label">{{ change ? t('设备初始化') : t('首次登录') }}</div>
            <h1 id="auth-title" tabindex="-1">{{ change ? t('设置新密码') : t('登录') }}</h1>
            <form @submit.prevent="submit">
              <input class="sr-only" name="username" value="root" autocomplete="username" tabindex="-1" :aria-label="t('用户名')" readonly />
              <div class="auth-field">
                <label id="auth-password-label">{{ change ? t('新密码') : t('root 密码') }}</label>
                <div class="auth-password-row">
                  <PasswordField v-model="password" labelledby="auth-password-label" :describedby="change ? 'auth-rules' : undefined"
                    :autocomplete="change ? 'new-password' : 'current-password'" :placeholder="change ? t('8–16 位字符') : hint ? t(hint) : undefined" :disabled="busy" />
                  <InfoHint v-if="buttonAvailable" id="auth-button-hint" :label="t('辅助按钮登录提示')" :text="t(buttonHint)" />
                </div>
                <ul v-if="change" id="auth-rules" class="auth-rules" :aria-label="t('新密码要求')" aria-live="polite">
                  <li v-for="rule in rules" :key="rule.label" :class="{ 'is-met': rule.valid }" aria-atomic="true">
                    <AppIcon class="auth-rule-mark" :name="rule.valid ? 'ruleMet' : 'rulePending'" :size="16" />
                    <span><span class="sr-only">{{ rule.valid ? t('已满足：') : t('需满足：') }}</span>{{ t(rule.label) }}</span>
                  </li>
                </ul>
              </div>
              <div v-if="change" class="auth-field" @focusin="confirming = true" @focusout="confirming = false">
                <label id="auth-confirm-label">{{ t('再次输入新密码') }}</label>
                <PasswordField v-model="confirmation" labelledby="auth-confirm-label" :disabled="busy" :invalid="mismatch"
                  :describedby="mismatch ? 'auth-confirm-error' : undefined" />
                <p v-if="mismatch" id="auth-confirm-error" class="auth-field-error" role="status">{{ t('两次输入的密码不一致') }}</p>
              </div>
              <p v-if="error" class="auth-error" role="alert">{{ errorText(error) }}</p>
              <button class="app-button app-button--primary auth-submit" type="submit" :disabled="submitDisabled">{{ busy ? (change ? t('正在保存…') : t('正在验证…')) : change ? t('保存并登录') : t('登录') }}<span v-if="!busy" aria-hidden="true">→</span></button>
              <button v-if="change" class="auth-back" type="button" :disabled="busy" @click="cancel">{{ t('返回登录') }}</button>
            </form>
          </template>
        </section>
      </Transition>
    </main>
    <LoginInfoCapsule v-if="!setup || phase==='login'" />
  </div>
</template>

<style scoped>
.auth-password-row{display:flex;gap:.75rem;align-items:center;min-width:0}.auth-password-row>:first-child{flex:1;min-width:0}
</style>
