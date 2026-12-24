<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { t, locale } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import AppButton from '../components/AppButton.vue'
import AppSwitch from '../components/AppSwitch.vue'
import AppSelect from '../components/AppSelect.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppIcon from '../components/AppIcon.vue'
import AppModal from '../components/AppModal.vue'
import { usageAmount, planBalance, editableGb, bytesFromGb, percent, type QuotaConfig, type QuotaState } from '../data/quota'
import { trafficRpc, TrafficError } from '../composables/trafficRpc'
const state = ref<QuotaState | null>(null), busy = ref(false), loading = ref(true), error = ref(''), conflict = ref(false)
const draft = reactive({ enabled: false, plan_type: 'monthly' as QuotaConfig['plan_type'], limit: '100', warn: '80', alert_phone: '', sms_lang: locale.value as string })
const baseline = ref('')
const limited = computed(() => state.value?.config.enabled === true)
const currentBytes = computed(() => limited.value ? state.value?.usage.used_bytes : state.value?.usage.month_used_bytes)
const consumption = computed(() => usageAmount(currentBytes.value))
const allowance = computed(() => usageAmount(state.value?.config.limit_bytes))
const remaining = computed(() => usageAmount(state.value?.usage.remaining_bytes))
const nextBytes = computed(() => state.value && planBalance(state.value, draft.plan_type))
function amountText(bytes?: number) {
  const { value, unit } = usageAmount(bytes)
  return unit ? value + ' ' + unit : value
}
let revision = 0, active = true, timer: ReturnType<typeof setTimeout> | undefined
const dirty = computed(() => baseline.value !== '' && JSON.stringify(draft) !== baseline.value)
const plans = [{ id: 'monthly', label: '月度流量包' }, { id: 'one_time', label: '一次性流量包' }]
const languages = [{ id: 'zh-CN', label: '简体中文' }, { id: 'ja', label: '日本語' }, { id: 'en', label: 'English' }]
const limit = computed(() => bytesFromGb(draft.limit)), warn = computed(() => bytesFromGb(draft.warn))
const valid = computed(() => limit.value !== null && limit.value > 0 && warn.value !== null && warn.value > 0 && warn.value <= limit.value &&
  (draft.alert_phone === '' || /^\+?\d{3,20}$/.test(draft.alert_phone) && draft.alert_phone.length <= 20))
const blocked = computed(() => busy.value || loading.value || !state.value?.usage.storage_ok)
function resetDraft() {
  if (!state.value) return
  const c = state.value.config
  Object.assign(draft, { ...c, limit: editableGb(c.limit_bytes), warn: editableGb(c.warn_bytes) })
  // Keep only editable UI fields; raw byte values are reconstructed on apply.
  delete (draft as any).limit_bytes; delete (draft as any).warn_bytes
  baseline.value = JSON.stringify(draft); revision = state.value.revision; conflict.value = false
}
async function refresh() {
  if (busy.value || document.hidden) return
  try {
    const previous = state.value
    const next = await trafficRpc('get'); if (!active || busy.value || previous !== state.value) return
    const changed = dirty.value || modal.value !== null
    state.value = next
    if (!changed) resetDraft()
    else if (revision !== next.revision) conflict.value = true
    if (error.value === '流量服务暂不可用') error.value = ''
  } catch (e) { if (active) error.value = e instanceof Error ? e.message : '流量服务暂不可用' }
  finally { loading.value = false }
}
async function poll() { await refresh(); if (active) timer = setTimeout(poll, 30000) }
async function mutate(method: string, params: object, close = false) {
  busy.value = true; error.value = ''; modalError.value = ''
  try {
    const next = await trafficRpc(method, { revision, ...params }); if (!active) return
    state.value = next; if (close) modal.value = null; resetDraft()
  } catch (e) {
    if (method === 'config.set' && e instanceof TrafficError && e.code === -32012) {
      // The live meter crossed the limit between the last poll and Apply.
      modal.value = 'limit'
      try {
        const next = await trafficRpc('get')
        if (active) { state.value = next; conflict.value = revision !== next.revision }
      } catch { modalError.value = '流量服务暂不可用' }
      return
    }
    const message = e instanceof Error ? e.message : '流量操作失败'
    if (modal.value) modalError.value = message; else error.value = message
    if (e instanceof TrafficError && e.code === -32011) conflict.value = true
  } finally { busy.value = false }
}
const modal = ref<'calibrate' | 'resume' | 'limit' | null>(null), modalError = ref(''), calUsed = ref(''), calRemaining = ref('')
const atLimit = computed(() => draft.enabled && state.value && limit.value !== null && nextBytes.value != null &&
  (!limited.value || draft.plan_type !== state.value.config.plan_type || limit.value !== state.value.config.limit_bytes) &&
  nextBytes.value >= limit.value)
function apply(confirmLimit = false) {
  if (!valid.value || blocked.value || conflict.value || !dirty.value) return
  if (!confirmLimit && atLimit.value) { modalError.value = ''; modal.value = 'limit'; return }
  void mutate('config.set', { config: { enabled: draft.enabled, plan_type: draft.plan_type, limit_bytes: limit.value, warn_bytes: warn.value,
    alert_phone: draft.alert_phone, sms_lang: draft.sms_lang } as QuotaConfig, ...(confirmLimit ? { confirm_over_limit: true } : {}) }, confirmLimit)
}
const calValid = computed(() => {
  const u = bytesFromGb(calUsed.value), r = bytesFromGb(calRemaining.value)
  return u !== null && (!limited.value || (r !== null && u + r === state.value?.config.limit_bytes)) && !conflict.value
})
function openCalibration() {
  if (!state.value || blocked.value || dirty.value || currentBytes.value == null) return
  const used = currentBytes.value, cap = state.value.config.limit_bytes
  calUsed.value = editableGb(limited.value ? Math.min(cap, used) : used)
  calRemaining.value = limited.value ? editableGb(Math.max(0, cap - used)) : ''
  revision = state.value.revision; modalError.value = ''; modal.value = 'calibrate'
}
function linkCalibration(which: 'used' | 'remaining', event: Event) {
  const value = (event.target as HTMLInputElement).value, bytes = bytesFromGb(value), l = state.value?.config.limit_bytes ?? 0
  if (!limited.value) { calUsed.value = value; return }
  const other = bytes !== null && bytes <= l ? editableGb(l - bytes) : ''
  if (which === 'used') { calUsed.value = value; calRemaining.value = other } else { calRemaining.value = value; calUsed.value = other }
}
function resetCalibration() { calUsed.value = '0'; calRemaining.value = limited.value ? editableGb(state.value?.config.limit_bytes ?? 0) : '' }
function visibility() { if (!document.hidden) void refresh() }
onMounted(() => { void poll(); document.addEventListener('visibilitychange', visibility) })
onBeforeUnmount(() => { active = false; clearTimeout(timer); document.removeEventListener('visibilitychange', visibility) })
</script>
<template>
  <div class="settings-page page-stack traffic-page">
    <p v-if="error" class="traffic-error" role="alert">{{ t(error) }}</p>
    <p v-else-if="conflict" class="traffic-error" role="alert">{{ t('设置已变化，请刷新后重试') }}</p>
    <StatusCard class="usage-card" :title="t('流量用量')" icon="traffic">
      <template #action><div v-if="state?.usage.cutoff_active || state?.usage.override_active" class="quota-actions">
        <span v-if="state?.usage.cutoff_active" class="quota-badge"><AppIcon name="airplane" :size="14" />{{ t('数据暂停') }}</span>
        <span v-else-if="state?.usage.override_active" class="quota-badge">{{ t('本期已解除限制') }}</span>
        <AppButton v-if="state?.usage.cutoff_active" variant="secondary" :disabled="blocked || dirty || state.usage.pending" @click="modalError = ''; modal = 'resume'">{{ t('恢复联网') }}</AppButton>
      </div></template>
      <dl class="quota-metrics" :class="{ 'is-limited': limited }">
        <div>
          <dt>
            <button type="button" class="quota-edit" :title="t('校准流量')" :aria-label="t('校准流量')"
              :disabled="blocked || dirty || conflict || state?.usage.pending || currentBytes == null" @click="openCalibration">
              {{ limited && state?.config.plan_type === 'one_time' ? t('累计已用') : t('本期已用') }}
              <AppIcon name="editUsage" :size="17" />
            </button>
          </dt>
          <dd><strong>{{ consumption.value }}</strong><span v-if="consumption.unit">{{ consumption.unit }}</span></dd>
        </div>
        <div>
          <dt>{{ t('流量配额') }}</dt>
          <dd v-if="state && !limited" class="quota-unlimited" :title="t('不限量')">
            <AppIcon name="unlimited" :size="34" /><span class="sr-only">{{ t('不限量') }}</span>
          </dd>
          <dd v-else><strong>{{ allowance.value }}</strong><span v-if="allowance.unit">{{ allowance.unit }}</span></dd>
        </div>
        <div v-if="limited">
          <dt>{{ t('剩余流量') }}</dt>
          <dd><strong>{{ remaining.value }}</strong><span>{{ remaining.unit }}</span></dd>
        </div>
      </dl>
      <div v-if="state?.config.enabled" class="quota-progress" :class="'is-' + state.usage.stage" aria-hidden="true"><span :style="{ width: percent(state.usage) + '%' }" /></div>
      <p v-if="state && !state.usage.storage_ok" class="traffic-error" role="status">{{ t('流量存储不可用') }}</p>
      <p v-else-if="state?.usage.error" class="traffic-error" role="status">{{ t(state.usage.error) }}</p>
      <p v-else-if="state?.config.enabled && !state.usage.available && !state.usage.cutoff_active" class="quota-status" role="status">{{ t('流量统计暂不可用') }}</p>
      <p v-else-if="state?.config.enabled && state.config.plan_type === 'monthly' && !state.usage.clock_ready" class="quota-status" role="status">{{ t('等待时间同步') }}</p>
    </StatusCard>
    <StatusCard :title="t('配额与阈值')" icon="chart">
      <SettingsRow :label="t('流量限制')" v-slot="{ labelId }"><AppSwitch v-model="draft.enabled" :labelledby="labelId" label="流量限制" :disabled="blocked" /></SettingsRow>
      <div v-if="draft.enabled" class="wifi-reveal">
        <SettingsRow :label="t('限制类型')" v-slot="{ labelId }"><AppSelect v-model="draft.plan_type" :labelledby="labelId" :options="plans" :disabled="blocked" /></SettingsRow>
        <SettingsRow v-if="draft.plan_type === 'monthly'" :label="t('重置时间')"><span class="quota-static">{{ state?.reset_policy ? t('每月 {day} 日', { day: state.reset_policy }) : '—' }}</span></SettingsRow>
        <SettingsRow :label="t('流量上限')" v-slot="{ labelId }"><div class="quota-input"><input v-model="draft.limit" class="wifi-input" type="text" inputmode="decimal" :aria-labelledby="labelId" :disabled="blocked" maxlength="17" autocomplete="off" /><span>GB</span></div></SettingsRow>
        <SettingsRow :label="t('警告阈值')" v-slot="{ labelId }"><div class="quota-input"><input v-model="draft.warn" class="wifi-input" type="text" inputmode="decimal" :aria-labelledby="labelId" :disabled="blocked" maxlength="17" autocomplete="off" /><span>GB</span></div></SettingsRow>
        <SettingsRow :label="t('通知号码')" v-slot="{ labelId }"><input v-model="draft.alert_phone" class="wifi-input" type="text" inputmode="tel" :aria-labelledby="labelId" :disabled="blocked" maxlength="20" autocomplete="off" /></SettingsRow>
        <SettingsRow :label="t('短信语言')" v-slot="{ labelId }"><AppSelect v-model="draft.sms_lang" :labelledby="labelId" :options="languages" :disabled="blocked" /></SettingsRow>
      </div>
    </StatusCard>
    <div v-if="dirty || conflict" class="wifi-actions quota-draft-actions">
      <AppButton variant="secondary" :disabled="busy" @click="resetDraft(); error = ''">{{ t('撤销修改') }}</AppButton>
      <AppButton :disabled="blocked || !valid || conflict || !dirty" @click="apply()">{{ t('应用设置') }}</AppButton>
    </div>
    <AppModal v-if="modal" :title="modal === 'calibrate' ? '校准流量' : modal === 'limit' ? '已达到流量上限' : '恢复联网'" :busy="busy" @close="modal = null">
      <template v-if="modal === 'calibrate'">
        <SettingsRow :label="t('已用流量')" v-slot="{ labelId }"><div class="quota-input"><input class="wifi-input" type="text" inputmode="decimal" :value="calUsed" :aria-labelledby="labelId" :disabled="busy" maxlength="17" @input="linkCalibration('used', $event)" /><span>GB</span></div></SettingsRow>
        <SettingsRow v-if="limited" :label="t('剩余流量')" v-slot="{ labelId }"><div class="quota-input"><input class="wifi-input" type="text" inputmode="decimal" :value="calRemaining" :aria-labelledby="labelId" :disabled="busy" maxlength="17" @input="linkCalibration('remaining', $event)" /><span>GB</span></div></SettingsRow>
      </template>
      <p v-else-if="modal === 'limit'" class="quota-resume-text" role="alert">
        {{ atLimit ? t('已用流量 {used}，已达到或超过设定的 {limit} 上限。应用后可能自动断开蜂窝网络。', { used: amountText(nextBytes ?? undefined), limit: amountText(limit ?? undefined) }) : t('应用后可能自动断开蜂窝网络。') }}
      </p>
      <p v-else class="quota-resume-text">{{ t('恢复后，本周期将不再自动断网。') }}</p>
      <p v-if="modalError || conflict" class="traffic-error" role="alert">{{ t(modalError || '设置已变化，请刷新后重试') }}</p>
      <template #footer>
        <AppButton v-if="modal === 'calibrate'" variant="secondary" class="quota-reset" :disabled="busy" @click="resetCalibration">{{ t('清零') }}</AppButton>
        <AppButton variant="secondary" :disabled="busy" @click="modal = null">{{ t('取消') }}</AppButton>
        <AppButton v-if="modal === 'limit'" variant="danger" :disabled="blocked || conflict || !!modalError" @click="apply(true)">{{ t('仍要应用') }}</AppButton>
        <AppButton v-else :disabled="busy || conflict || (modal === 'calibrate' && !calValid)" @click="modal === 'calibrate' ? mutate('calibrate', { mode: 'used', bytes: bytesFromGb(calUsed) }, true) : mutate('resume', {}, true)">{{ t(modal === 'calibrate' ? '确定' : '恢复联网') }}</AppButton>
      </template>
    </AppModal>
  </div>
</template>
<style scoped>
.traffic-page { max-width:56rem; width:100%; margin-inline:auto; }
.quota-actions { display:flex; align-items:center; justify-content:flex-end; flex-wrap:wrap; gap:.5rem; }
.quota-badge { display:inline-flex; align-items:center; gap:.35rem; color:var(--text-secondary); font-size:var(--font-sm); }
.usage-card { container:usage / inline-size; }
.quota-metrics { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:1rem; padding:1rem 0 1.5rem; text-align:center; }
.quota-metrics.is-limited { grid-template-columns:repeat(3,minmax(0,1fr)); }
.quota-metrics>div { min-width:0; }.quota-metrics dt { color:var(--text-secondary); font-size:var(--data-label-size); overflow-wrap:anywhere; }
.quota-metrics dt,.quota-edit { display:flex; align-items:center; justify-content:center; min-height:2.25rem; }
.quota-edit { gap:.375rem; padding-inline:.375rem; border-radius:var(--control-radius); font:inherit; color:inherit; }
.quota-edit .app-icon { color:var(--accent-text); }
.quota-edit:disabled .app-icon { color:var(--disabled-text); }
.quota-edit:enabled:hover { background:var(--surface-hover); }
.quota-metrics .quota-unlimited { align-items:center; }
.quota-unlimited :deep(.app-icon) { color:var(--text); }
.quota-metrics dd { display:flex; align-items:baseline; justify-content:center; flex-wrap:wrap; gap:.25rem; min-height:2.25rem; }
.quota-metrics strong { font-size:1.75rem; font-weight:600; overflow-wrap:anywhere; font-variant-numeric:tabular-nums; }.quota-metrics dd span { color:var(--text-secondary); font-size:var(--data-unit-size); }
.quota-progress { height:4px; background:var(--divider); border-radius:2px; overflow:hidden; }.quota-progress span { display:block; height:100%; background:var(--accent); }.quota-progress.is-warning span { background:var(--warning-text); }.quota-progress.is-cutoff span { background:var(--danger-fill); }
.quota-input { position:relative; width:100%; min-width:0; }.quota-input input { padding-right:3rem; font-variant-numeric:tabular-nums; }.quota-input>span { position:absolute; right:1rem; top:50%; transform:translateY(-50%); color:var(--text-secondary); pointer-events:none; font-size:var(--font-sm); }
.quota-static,.quota-status { color:var(--text-secondary); font-size:var(--font-sm); }.quota-static { text-align:right; }
.quota-status { margin-top:1rem; }.traffic-error { color:var(--danger-text); overflow-wrap:anywhere; }.quota-draft-actions { display:flex; flex-wrap:wrap; gap:.75rem; justify-content:flex-end; }
.quota-reset { margin-right:auto; }.quota-resume-text { margin:1.25rem 0; }
@media (max-width:36rem) { .quota-metrics { gap:.5rem; }.quota-metrics strong { font-size:1.25rem; }.quota-actions { justify-content:flex-start; }.traffic-page :deep(.card-header) { flex-wrap:wrap; } }
@container usage (max-width:18rem) { .quota-metrics.is-limited { grid-template-columns:1fr; gap:1rem; } }
@container usage (max-width:14rem) { .quota-metrics { grid-template-columns:1fr; gap:1rem; } }
</style>
