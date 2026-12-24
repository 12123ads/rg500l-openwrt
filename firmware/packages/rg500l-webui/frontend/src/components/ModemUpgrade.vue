<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import StatusCard from './StatusCard.vue'
import AppButton from './AppButton.vue'
import { t, errorText } from '../i18n'
import { modemUpgradeRpc, uploadModemChunk, type ModemKind, type ModemState } from '../composables/modemUpgradeRpc'
import { fwaHomeReady } from '../composables/upgradeRecovery'
import { upgradeInProgress, upgradeKind } from '../composables/upgradeState'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ busy: [value: boolean] }>()
const state = ref<ModemState>(), error = ref(''), loading = ref(true), sending = ref(false), waiting = ref(false), reconnectTimedOut = ref(false)
const chosen = ref<Partial<Record<ModemKind, File>>>({}), dialog = ref<HTMLDialogElement>()
const fileInputs: Partial<Record<ModemKind, HTMLInputElement>> = {}
const kinds: ModemKind[] = ['md1img', 'md1dsp']
let alive = true, pollTimer: ReturnType<typeof setTimeout>, reconnectTimer: ReturnType<typeof setTimeout>
let upload: AbortController | undefined
let reconnectStarted = 0
const phase = computed(() => state.value?.phase || 'idle')
const busy = computed(() => sending.value || waiting.value || ['validating', 'starting', 'upgrading', 'reboot_required', 'verifying_boot'].includes(phase.value))
const canChoose = computed(() => !loading.value && !props.disabled && !busy.value && ['idle', 'error'].includes(phase.value))
const progress = computed(() => {
  const files = state.value?.files
  return files ? Math.min(100, Math.floor((Object.values(files).reduce((n,f) => n+f.received,0)) * 100 / Math.max(1,Object.values(files).reduce((n,f) => n+f.size,0)))) : 0
})
const phaseLabel = computed(() => phase.value === 'validating' ? '正在检查文件大小与设备状态' : phase.value === 'ready' ? '基带文件已就绪' : '正在备份并更新基带')
watch(busy, value => emit('busy', value), { immediate: true })
function releaseUpgrade() { if (upgradeKind.value === 'modem') upgradeInProgress.value = false }
function schedulePoll(delay = 3000) { clearTimeout(pollTimer); if (alive) pollTimer = setTimeout(poll, delay) }
function fail(cause: unknown) { error.value = cause instanceof Error ? cause.message : '基带升级操作失败' }
function size(bytes = 0) { return (bytes / 1048576).toFixed(1) + ' MiB' }
function select(kind: ModemKind, event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0]
  if (file) chosen.value = { ...chosen.value, [kind]: file }; input.value = ''
}
async function reconnect() {
  if (!alive || !waiting.value) return
  if (Date.now() - reconnectStarted > 240000) { reconnectTimedOut.value = true; return }
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 4000)
  try {
    if (await fwaHomeReady(controller.signal, state.value?.boot_token)) { window.location.reload(); return }
    // Preparation can still fail before shutdown. Keep observing its terminal
    // state instead of waiting four minutes for a reboot that will not happen.
    await accept(await modemUpgradeRpc('status', {}, controller.signal))
    if (!waiting.value) return
  } catch { /* A disconnect is expected while the device reboots. */ }
  finally { clearTimeout(timer) }
  if (alive && waiting.value) reconnectTimer = setTimeout(reconnect, 3000)
}
function waitForReboot() {
  if (waiting.value) return
  waiting.value = true; upgradeKind.value = 'modem'; upgradeInProgress.value = true
  reconnectStarted = Date.now(); reconnectTimedOut.value = false
  clearTimeout(pollTimer); reconnectTimer = setTimeout(reconnect, 3000)
}
async function accept(value: ModemState) {
  state.value = value
  if (['starting', 'upgrading'].includes(value.phase)) waitForReboot()
  if (value.phase === 'verifying_boot') {
    waiting.value = false; reconnectTimedOut.value = false; error.value = ''
    clearTimeout(reconnectTimer); releaseUpgrade(); schedulePoll()
  }
  if (value.phase === 'idle') { error.value = ''; releaseUpgrade() }
  if (value.phase === 'error' || value.phase === 'recovery_required') {
    waiting.value = false; reconnectTimedOut.value = false
    clearTimeout(reconnectTimer)
    error.value = value.error || '基带升级操作失败'; releaseUpgrade()
  }
  if (value.phase === 'reboot_required') waitForReboot()
}
async function poll() {
  if (!alive || waiting.value || sending.value) return
  try { await accept(await modemUpgradeRpc('status')) } catch (cause) {
    if (upgradeInProgress.value && upgradeKind.value === 'modem') { waitForReboot(); return }; fail(cause)
  }
  if (alive && (['validating', 'starting', 'upgrading', 'verifying_boot'].includes(phase.value) || state.value?.last_result?.phase === 'waiting_modem')) schedulePoll()
}
async function retryConnection() {
  try { await accept(await modemUpgradeRpc('status')) } catch { /* The device may still be starting. */ }
  if (!waiting.value) return
  reconnectStarted = Date.now(); reconnectTimedOut.value = false; void reconnect()
}
async function rebootNow() {
  try { await accept(await modemUpgradeRpc('reboot', { id: state.value?.id })); await retryConnection() } catch (cause) { fail(cause) }
}
async function uploadFiles() {
  if (!canChoose.value || (!chosen.value.md1img && !chosen.value.md1dsp)) return
  const files = { md1img: chosen.value.md1img, md1dsp: chosen.value.md1dsp }
  const selected = kinds.filter(kind => files[kind])
  for (const kind of selected) {
    if (files[kind]!.size < 1024 || files[kind]!.size > (state.value?.limits[kind] || 0)) { error.value = '基带文件大小无效'; return }
  }
  error.value = ''; sending.value = true; upload = new AbortController()
  try {
    state.value = await modemUpgradeRpc('begin', Object.fromEntries(selected.map(kind => [kind, { name: files[kind]!.name, size: files[kind]!.size }])), upload.signal)
    const id = state.value.id!, limit = state.value.chunk_size
    for (const kind of selected) for (let offset = 0; offset < files[kind]!.size; offset += limit) {
      state.value = await uploadModemChunk(id, kind, offset, files[kind]!.slice(offset, offset + limit), upload.signal, loaded => {
        if (alive && state.value?.files) state.value.files[kind]!.received = offset + loaded
      })
    }
    state.value = await modemUpgradeRpc('validate', { id }, upload.signal)
    schedulePoll(500)
  } catch (cause) { fail(cause) } finally { sending.value = false; upload = undefined }
}
async function remove() {
  if (busy.value || !state.value?.id) return
  try { state.value = await modemUpgradeRpc('remove', { id: state.value.id }); chosen.value = {}; error.value = '' } catch (cause) { fail(cause) }
}
async function start() {
  dialog.value?.close(); error.value = ''; upgradeKind.value = 'modem'; upgradeInProgress.value = true
  try { await accept(await modemUpgradeRpc('start', { id: state.value?.id, confirm: true })); schedulePoll(500) }
  catch (cause) {
    // A timed-out request may already have started. Status decides whether a
    // retry is safe; never start a second write task automatically.
    try {
      await accept(await modemUpgradeRpc('status'))
      if (['starting', 'upgrading', 'reboot_required'].includes(phase.value)) return
      if (phase.value === 'ready') releaseUpgrade(); else schedulePoll(500)
      if (!['error', 'recovery_required'].includes(phase.value)) fail(cause)
    } catch { waitForReboot() }
  }
}
function beforeUnload(event: BeforeUnloadEvent) { if (busy.value) { event.preventDefault(); event.returnValue = '' } }
onBeforeRouteLeave(() => !busy.value)
onMounted(async () => {
  window.addEventListener('beforeunload', beforeUnload)
  try { await accept(await modemUpgradeRpc('status')); if ((busy.value && !waiting.value) || state.value?.last_result?.phase === 'waiting_modem') schedulePoll(1500) } catch (cause) { fail(cause) }
  finally { loading.value = false }
})
onBeforeUnmount(() => { alive = false; upload?.abort(); clearTimeout(pollTimer); clearTimeout(reconnectTimer); window.removeEventListener('beforeunload', beforeUnload) })
</script>

<template>
  <StatusCard title="基带升级" icon="upgrade">
    <p class="modem-intro">{{ t('可单独选择 md1img 或 md1dsp，也可同时更新。未选择的文件保持不变；保留当前系统和设置，更新后自动重启。') }}</p>
    <p v-if="state?.last_result?.phase === 'verified'" class="modem-success" role="status">{{ t('基带更新已完成，文件写入与基带响应均已确认。') }}</p>
    <p v-else-if="state?.last_result?.phase === 'completed_history'" role="status">{{ t('上次独立基带更新已完成。') }}</p>
    <p v-else-if="phase === 'verifying_boot' || state?.last_result?.phase === 'waiting_modem'" role="status">{{ t('设备已启动，正在等待基带响应。') }}</p>
    <p v-else-if="state?.last_result?.phase === 'version_mismatch'" class="modem-error" role="alert">{{ t('基带运行版本与上传文件不一致，更新尚未通过验收。') }}</p>
    <p v-else-if="state?.last_result?.phase === 'rolled_back'" class="modem-error" role="alert">{{ t('设备已回到原启动副本，上次基带更新未生效。') }}</p>
    <p v-else-if="state?.last_result" class="modem-error" role="alert">{{ t('上次基带更新未完成，请检查升级记录后重试。') }}</p>
    <div v-if="!waiting" class="modem-files">
      <div v-for="kind in kinds" :key="kind" class="modem-file">
        <div class="modem-file-heading"><strong>{{ kind }}</strong><span>{{ size(state?.limits[kind]) }} {{ t('以内') }}</span></div>
        <input :ref="el => { if (el) fileInputs[kind] = el as HTMLInputElement }" type="file" class="modem-file-input" :aria-label="t('选择 {kind} 文件', { kind })" @change="select(kind, $event)" />
        <AppButton v-if="canChoose" variant="secondary" @click="fileInputs[kind]?.click()">{{ t('选择 {kind} 文件', { kind }) }}</AppButton>
        <p class="modem-filename">{{ chosen[kind]?.name || (state?.files?.[kind]?.retained ? t('保留当前文件') : state?.files?.[kind]?.name) || t('尚未选择') }}</p>
        <template v-if="state?.files?.[kind]?.sha256">
          <p v-if="state?.files?.[kind]?.version && state?.files?.[kind]?.version !== 'raw'" class="modem-filename">{{ state?.files?.[kind]?.version }}</p>
          <p class="modem-hash"><span>SHA-256</span>{{ state?.files?.[kind]?.sha256 }}</p>
        </template>
      </div>
    </div>
    <div v-if="sending || phase === 'uploading'" class="modem-progress" role="status"><progress :value="progress" max="100" />{{ t('正在上传') }} {{ progress }}%</div>
    <p v-else-if="['validating', 'ready', 'starting', 'upgrading'].includes(phase)" role="status">{{ t(phaseLabel) }}</p>
    <div v-if="waiting" role="status" class="modem-wait">
      <AppButton v-if="state?.reboot_needed" @click="rebootNow">{{ t('完成更新并重启') }}</AppButton>
      <template v-if="reconnectTimedOut"><p>{{ t('设备尚未重新连接，请确认网线或 Wi-Fi 连接。若设备无法启动，需要通过线刷恢复。') }}</p><AppButton variant="secondary" @click="retryConnection">{{ t('重新连接') }}</AppButton></template>
      <template v-else><p>{{ t('基带更新后正在重新连接，请保持设备供电。') }}</p><progress /></template>
    </div>
    <p v-if="error || state?.error" class="modem-error" role="alert">{{ errorText(error || state?.error || '') }}</p>
    <div class="modem-actions">
      <AppButton v-if="canChoose" :disabled="!chosen.md1img && !chosen.md1dsp" @click="uploadFiles">{{ t('上传文件') }}</AppButton>
      <AppButton v-if="phase === 'ready'" :disabled="props.disabled" @click="dialog?.showModal()">{{ t('升级基带') }}</AppButton>
      <AppButton v-if="state?.id && !busy" variant="secondary" @click="remove">{{ t('移除文件') }}</AppButton>
    </div>
    <dialog ref="dialog" class="modem-confirm" @click="event => { if (event.target === dialog) dialog?.close() }">
      <h3>{{ t('确认升级基带') }}</h3>
      <p>{{ t('将保留当前系统和设置，并更新所选基带文件。更新期间请勿断电，完成后会自动重启。') }}</p>
      <p>{{ t('如果更新后无法启动，需要通过线刷恢复；请事先保留可用的系统固件。') }}</p>
      <div class="modem-actions"><AppButton variant="secondary" @click="dialog?.close()">{{ t('取消') }}</AppButton><AppButton @click="start">{{ t('升级并重启') }}</AppButton></div>
    </dialog>
  </StatusCard>
</template>

<style scoped>
.modem-intro{color:var(--text-secondary);line-height:1.65;margin:0 0 24px}.modem-files{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:20px}.modem-file{border:1px solid var(--border);border-radius:16px;padding:20px;min-width:0}.modem-file-heading{display:flex;justify-content:space-between;gap:12px;align-items:center;margin-bottom:16px}.modem-file-heading span,.modem-hash{color:var(--text-secondary);font-size:13px}.modem-file-input{display:none}.modem-filename{overflow-wrap:anywhere;line-height:1.5}.modem-hash{overflow-wrap:anywhere;font-family:monospace;line-height:1.6}.modem-hash span{display:block;margin-bottom:4px}.modem-actions{display:flex;gap:12px;justify-content:flex-end;margin-top:24px;flex-wrap:wrap}.modem-progress,.modem-wait{display:grid;gap:12px;margin-top:24px}.modem-progress progress,.modem-wait progress{width:100%;accent-color:var(--accent)}.modem-error{color:var(--danger-text);line-height:1.6}.modem-success{color:var(--success-text);line-height:1.6}.modem-confirm{max-width:min(460px,calc(100vw - 40px));padding:28px;border:1px solid var(--border);border-radius:20px;color:var(--text);background:var(--surface)}.modem-confirm::backdrop{background:var(--overlay-backdrop)}.modem-confirm p{line-height:1.7}@media(max-width:640px){.modem-files{grid-template-columns:1fr}.modem-file{padding:16px}.modem-actions>*{flex:1}}
</style>
