<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import AppSelect from '../components/AppSelect.vue'
import ModemUpgrade from '../components/ModemUpgrade.vue'
import { useDeviceCapabilities } from '../composables/useDeviceCapabilities'
import ReleaseNotes from '../components/ReleaseNotes.vue'
import type { ReleaseNotes as NoteContent } from '../composables/releaseNotes'
import StatusCard from '../components/StatusCard.vue'
import AppButton from '../components/AppButton.vue'
import AppSwitch from '../components/AppSwitch.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppIcon from '../components/AppIcon.vue'
import { upgradeRpc, uploadChunk, UpgradeError, type UpgradeState } from '../composables/upgradeRpc'
import { upgradeInProgress, upgradeKind } from '../composables/upgradeState'
import { refreshAuth } from '../composables/useAuth'
import { fwaHomeReady, UPGRADE_WAIT_SECONDS } from '../composables/upgradeRecovery'
import '../styles/upgrade.css'

const { snapshot: capabilities } = useDeviceCapabilities()
const keepMessage = import.meta.env.MODE === 'wired' ? '保留网络、登录和流量记录后升级' : '保留网络、登录、无线和流量记录后升级'
const air6 = computed(()=>capabilities.value?.board.matched && capabilities.value.board.id==='softbank,air6-a775')
const upgradeMode = ref('system'), modemBusy = ref(false)
const systemRunning = computed(()=>upgradeInProgress.value && upgradeKind.value==='system')
const upgradeModes = computed(()=>[{id:'system',label:t('标准系统升级')},{id:'modem',label:t('单独升级基带')}])
function modemActivity(value:boolean) {modemBusy.value=value;if(value)upgradeMode.value='modem'}
const keepConfig = ref(true)
const currentNotes = ref<NoteContent>()
const state = ref<UpgradeState>(), error = ref(''), loading = ref(true), sending = ref(false), dragging = ref(false)
const input = ref<HTMLInputElement>(), dialog = ref<HTMLDialogElement>(), runningTitle = ref<HTMLElement>()
const confirming = ref(false), remaining = ref(UPGRADE_WAIT_SECONDS), missedStart = ref(0)
let mounted = true, dragDepth = 0, pollTimer: ReturnType<typeof setTimeout>, clock: ReturnType<typeof setInterval>, upload: AbortController | undefined
let watchReady = '', startedAt = 0, closing: ReturnType<typeof setTimeout> | undefined, reconnectTimer: ReturnType<typeof setTimeout> | undefined
let reconnectRequest: AbortController | undefined, openingHome = false
const phase = computed(() => state.value?.phase || 'idle')
const working = computed(() => modemBusy.value || systemRunning.value || sending.value || ['validating', 'starting', 'upgrading'].includes(phase.value))
const canSelect = computed(() => !modemBusy.value && !systemRunning.value && !loading.value && !sending.value && ['idle', 'error'].includes(phase.value))
const percent = computed(() => state.value?.size ? Math.min(100, Math.floor((state.value.received || 0) * 100 / state.value.size)) : 0)
const waiting = computed(() => systemRunning.value && (phase.value === 'upgrading' || missedStart.value > 0))
const reconnecting = computed(() => waiting.value && remaining.value === 0)
function size(value = 0) { return (value / 1048576).toFixed(1) + ' MB' }
function fail(cause: unknown) { error.value = cause instanceof Error && cause.name !== 'AbortError' ? cause.message : '连接中断，请重试' }
function openHome() {
  openingHome = true
  // A hash-only location change would retain the old app and its upgrade lock.
  window.history.replaceState(null, '', new URL('/#/', window.location.href).href)
  window.location.reload()
}
async function reconnect() {
  if (!mounted || !reconnecting.value || reconnectRequest || openingHome) return
  clearTimeout(reconnectTimer)
  reconnectRequest = new AbortController()
  const timer = setTimeout(() => reconnectRequest?.abort(), 3000)
  try {
    if (await fwaHomeReady(reconnectRequest.signal, state.value?.boot_token) && mounted && reconnecting.value) openHome()
  } catch { /* Keep the global waiting dialog until the device responds. */ }
  finally {
    clearTimeout(timer); reconnectRequest = undefined
    if (mounted && reconnecting.value && !openingHome) reconnectTimer = setTimeout(reconnect, 3000)
  }
}
function tick() {
  if (!startedAt) return
  remaining.value = Math.max(0, Math.min(UPGRADE_WAIT_SECONDS, UPGRADE_WAIT_SECONDS - Math.floor((Date.now() - startedAt) / 1000)))
  if (remaining.value === 0) { clearInterval(clock); void reconnect() }
}
function beginClock() {
  if (startedAt) return
  startedAt = Date.now(); remaining.value = UPGRADE_WAIT_SECONDS
  clock = setInterval(tick, 1000)
}
function stopClock() {
  clearInterval(clock); clearTimeout(reconnectTimer); reconnectRequest?.abort()
  startedAt = 0; missedStart.value = 0; remaining.value = UPGRADE_WAIT_SECONDS
}
async function accept(next: UpgradeState) {
  if (!mounted) return
  if (next.current_notes) currentNotes.value = next.current_notes
  state.value = next
  if (next.id) keepConfig.value = next.keep_config !== false
  if (next.phase === 'error') { if (upgradeKind.value==='system') upgradeInProgress.value = false; error.value = next.error || '升级处理失败'; stopClock() }
  if (next.phase === 'starting' || next.phase === 'upgrading') { upgradeKind.value = 'system'; upgradeInProgress.value = true }
  if (next.phase === 'upgrading') beginClock()
  if (next.phase === 'ready' && next.id === watchReady) { watchReady = ''; await showConfirm() }
}
async function poll() {
  if (!mounted || modemBusy.value || sending.value || reconnecting.value || phase.value === 'upgrading' && missedStart.value > 0) return
  try { await accept(await upgradeRpc('status')) } catch (cause) {
    if (systemRunning.value) { missedStart.value++; beginClock() } else fail(cause)
  }
  if (mounted && ['validating', 'starting', 'upgrading'].includes(phase.value) && !reconnecting.value && missedStart.value < 2) pollTimer = setTimeout(poll, 1000)
}
async function load() {
  try { error.value = ''; await accept(await upgradeRpc('status')) } catch (cause) { fail(cause) }
  finally { loading.value = false }
  if (mounted && ['validating', 'starting', 'upgrading'].includes(phase.value)) pollTimer = setTimeout(poll, 1000)
}
async function choose(files: FileList | File[]) {
  if (!canSelect.value) return
  if (files.length !== 1) { error.value = '请选择一个系统升级文件'; return }
  const file = files[0]
  if (file.size < 1024) { error.value = '固件文件无效'; return }
  if (state.value && file.size > state.value.max_size) { error.value = '暂存空间不足，请选择较小的升级文件'; return }
  error.value = ''; sending.value = true; upload = new AbortController()
  try {
    state.value = await upgradeRpc('begin', { name: file.name, size: file.size, keep_config: keepConfig.value }, upload.signal)
    const id = state.value.id!
    state.value = await uploadChunk(id,0,file,upload.signal,loaded=>{
      if(mounted && state.value?.id===id)state.value={...state.value,received:loaded}
    })
    watchReady = id
    await accept(await upgradeRpc('validate', { id }, upload.signal))
  } catch (cause) {
    if (mounted) { fail(cause); try { await accept(await upgradeRpc('status')) } catch { /* Preserve current progress for removal. */ } }
  } finally {
    sending.value = false; upload = undefined
    if (input.value) input.value.value = ''
    if (mounted && phase.value === 'validating') pollTimer = setTimeout(poll, 500)
  }
}
function selected(event: Event) { const files = (event.target as HTMLInputElement).files; if (files?.length) void choose(files) }
function drop(event: DragEvent) { dragging.value = false; dragDepth = 0; if (event.dataTransfer?.files.length) void choose(event.dataTransfer.files) }
function dragEnter() { if (canSelect.value) { dragDepth++; dragging.value = true } }
function dragLeave() { if (--dragDepth <= 0) { dragging.value = false; dragDepth = 0 } }
async function remove() {
  if (!state.value?.id || working.value) return
  error.value = ''; loading.value = true
  try { await accept(await upgradeRpc('remove', { id: state.value.id })) } catch (cause) { fail(cause) }
  finally { loading.value = false }
}
async function openDialog() {
  clearTimeout(closing); confirming.value = true
  await nextTick()
  if (!mounted) return
  document.documentElement.classList.add('upgrade-modal-open')
  if (!dialog.value?.open) dialog.value?.showModal()
}
async function showConfirm() {
  if (phase.value === 'ready' && !systemRunning.value) await openDialog()
}
function closeConfirm() {
  if (systemRunning.value) return
  confirming.value = false
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  closing = setTimeout(() => dialog.value?.close(), reduce ? 0 : 140)
}
async function start() {
  if (phase.value !== 'ready' || !state.value?.id) return
  error.value = ''; upgradeKind.value = 'system'; upgradeInProgress.value = true
  try { await accept(await upgradeRpc('start', { id: state.value.id, confirm: true })) }
  catch (cause) {
    if (cause instanceof UpgradeError) {
      upgradeInProgress.value = false; fail(cause)
      if (cause.status === 401 || cause.status === 403) await refreshAuth()
      return
    }
    // The response may be lost as networking stops. Resolve using the same job.
    try {
      const next = await upgradeRpc('status'); await accept(next)
      if (!['starting', 'upgrading'].includes(next.phase)) { upgradeInProgress.value = false; fail(cause) }
    } catch { state.value = { ...state.value!, phase: 'starting' }; missedStart.value++; beginClock() }
  }
  if (mounted && systemRunning.value) pollTimer = setTimeout(poll, 700)
}
function cancelDialog(event: Event) { event.preventDefault(); closeConfirm() }
function dialogClosed() { confirming.value = false; document.documentElement.classList.remove('upgrade-modal-open') }
function visible() { if (!document.hidden) tick() }
watch(systemRunning, async running => {
  if (running) { await openDialog(); runningTitle.value?.focus({ preventScroll: true }) }
  else { clearTimeout(closing); stopClock(); dialog.value?.close(); dialogClosed() }
}, { flush: 'post' })
onBeforeRouteLeave(() => !modemBusy.value && !sending.value && !systemRunning.value && !dialog.value?.open)
onMounted(() => { void load(); document.addEventListener('visibilitychange', visible); window.addEventListener('online', tick) })
onBeforeUnmount(() => { mounted = false; upload?.abort(); clearTimeout(pollTimer); clearTimeout(closing); stopClock(); dialog.value?.close(); dialogClosed(); document.removeEventListener('visibilitychange', visible); window.removeEventListener('online', tick) })
</script>

<template>
  <div class="page-stack upgrade-page">
    <StatusCard v-if="air6" :title="t('升级方式')" icon="upgrade">
      <SettingsRow :label="t('升级方式')"><template #default="{labelId}"><AppSelect v-model="upgradeMode" :options="upgradeModes" :labelledby="labelId" :disabled="working || confirming"/></template></SettingsRow>
    </StatusCard>
    <ModemUpgrade v-if="air6" v-show="upgradeMode==='modem'" :disabled="systemRunning || sending || ['validating','starting','upgrading'].includes(phase)" @busy="modemActivity"/>
    <StatusCard v-show="upgradeMode==='system' || !air6" :title="t('系统升级')" icon="upgrade">
        <SettingsRow :label="t('保留关键配置')"><AppSwitch v-model="keepConfig" :disabled="!canSelect" :label="t('保留关键配置')" /></SettingsRow>
        <div class="upgrade-staging">
          <input ref="input" class="sr-only" type="file" tabindex="-1" :aria-label="t('系统升级文件')" @change="selected" />
          <button v-if="phase === 'idle' || phase === 'error'" type="button" class="upgrade-drop" :class="{ 'is-dragging': dragging }" :disabled="!canSelect" @click="input?.click()" @dragenter.prevent="dragEnter" @dragover.prevent @dragleave.prevent="dragLeave" @drop.prevent="drop">
            <span class="upgrade-symbol"><AppIcon name="upload" :size="28" /></span>
            <strong>{{ loading ? t('正在读取…') : t('选择文件') }}</strong>
          </button>
          <div v-else class="upgrade-file" :aria-busy="working">
            <span class="upgrade-symbol"><AppIcon :name="phase === 'ready' ? 'check' : 'upgrade'" :size="28" /></span>
            <div class="upgrade-file__name"><strong>{{ state?.name }}</strong><span>{{ size(state?.size) }}</span></div>
            <AppButton v-if="!working" variant="secondary" :disabled="loading" @click="remove">{{ t('移除') }}</AppButton>
          </div>
          <div v-if="phase === 'uploading'" class="upgrade-progress">
            <div><span>{{ sending ? t('正在上传') : t('上传已中断，请移除后重试') }}</span><span class="upgrade-percent">{{ percent }}%</span></div>
            <progress :value="percent" max="100" :aria-label="t('固件上传进度')" />
          </div>
          <p v-if="phase === 'validating'" class="upgrade-note" role="status">{{ t('正在校验固件…') }}</p>
          <div v-if="phase === 'ready'" class="upgrade-ready"><span role="status">{{ t('固件已就绪') }}</span><AppButton @click="showConfirm">{{ t('立即升级') }}</AppButton></div>
          <p v-if="error" class="upgrade-error" role="alert">{{ errorText(error) }}</p>
          <AppButton v-if="!state && !loading" variant="secondary" @click="load">{{ t('重新读取') }}</AppButton>
        </div>
    </StatusCard>
    <StatusCard :title="t('当前版本更新日志')" icon="info">
      <ReleaseNotes v-if="currentNotes" :notes="currentNotes" />
      <p v-else class="upgrade-note">{{ t('暂无更新日志') }}</p>
    </StatusCard>
    <Teleport to="body">
      <dialog ref="dialog" class="upgrade-dialog" :class="{ 'is-closing': !confirming, 'has-notes': !systemRunning && state?.notes && Object.keys(state.notes).length > 0 }" :aria-labelledby="systemRunning ? 'upgrade-running-title' : 'upgrade-confirm-title'" :aria-describedby="systemRunning ? (reconnecting ? undefined : 'upgrade-power-warning') : 'upgrade-confirm-description'" @cancel="cancelDialog" @close="dialogClosed">
        <div v-if="systemRunning" class="upgrade-running">
          <span class="upgrade-symbol"><AppIcon name="upgrade" :size="28" /></span>
          <h2 id="upgrade-running-title" ref="runningTitle" tabindex="-1">{{ reconnecting ? t('正在重新连接') : waiting ? t('正在升级') : t('正在准备升级') }}</h2>
          <p v-if="waiting && !reconnecting" class="upgrade-time">{{ t('预计剩余 {seconds} 秒', { seconds: remaining }) }}</p>
          <p v-else-if="!waiting" class="upgrade-note">{{ t('预计需要 {seconds} 秒', { seconds: UPGRADE_WAIT_SECONDS }) }}</p>
          <p v-if="!reconnecting" id="upgrade-power-warning">{{ t('请勿断电') }}</p>
          <AppButton v-if="reconnecting" variant="secondary" @click="openHome">{{ t('打开首页') }}</AppButton>
        </div>
        <div v-else class="upgrade-confirm">
          <h2 id="upgrade-confirm-title">{{ t('立即升级？') }}</h2>
          <div id="upgrade-confirm-description"><p>{{ keepConfig ? t(keepMessage) : t('清除配置和流量记录，升级后重新初始化') }}</p><p>{{ t('预计需要 {seconds} 秒', { seconds: UPGRADE_WAIT_SECONDS }) }}</p><p>{{ t('请勿断电') }}</p></div>
          <div v-if="state?.notes && Object.keys(state.notes).length" class="upgrade-confirm__notes">
            <h3>{{ t('本次更新内容') }}</h3><ReleaseNotes :notes="state.notes" />
          </div>
          <div class="upgrade-confirm__actions"><AppButton variant="secondary" autofocus @click="closeConfirm">{{ t('稍后') }}</AppButton><AppButton @click="start">{{ t('立即升级') }}</AppButton></div>
        </div>
      </dialog>
    </Teleport>
  </div>
</template>
