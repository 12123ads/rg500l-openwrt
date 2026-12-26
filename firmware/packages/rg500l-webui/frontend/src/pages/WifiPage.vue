<script setup lang="ts">
import { t, errorText } from '../i18n'
import { apChanges } from '../data/apWifi'
import ApStations from '../components/ApStations.vue'
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { refreshWifi, saveWifi, useWifi, wifiDetails, type WifiAccessTarget, type WifiConfig, type WifiDetails, type WifiMode } from '../composables/useWifi'
import { readWifiDraft, saveWifiDraft, clearWifiDraft } from '../composables/wifiDrafts'
import AppSelect from '../components/AppSelect.vue'
import AppButton from '../components/AppButton.vue'
import SettingsGroup from '../components/SettingsGroup.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppModal from '../components/AppModal.vue'
import WifiAccessCard from '../components/WifiAccessCard.vue'
import { accessInvalid, accessSignature } from '../composables/wifiAccess'
import WifiNetworkFields from '../components/WifiNetworkFields.vue'
import WifiRadioFields from '../components/WifiRadioFields.vue'
const route = useRoute(), router = useRouter(), { index, indexError, busy } = useWifi()
const pageKey = String(route.name)
let active = true
onBeforeUnmount(() => { active = false })
const details = ref<WifiDetails>(), loading = ref(true), error = ref(''), selectedInterface = ref('')
const mode = ref<WifiMode>('independent'), members = ref<string[]>([]), baseline = ref('')
const band = computed(() => index.value?.bands.find(b => route.name === 'wifi-' + b.id))
const radioStates = computed(() => (band.value?.interfaces || Object.keys(index.value?.hostapd || {})).map(name => index.value?.hostapd?.[name]))
const radioStatus = computed(() => radioStates.value.includes('DFS') ? '雷达检测中（DFS）' : radioStates.value.some(s => s === 'ACS' || s === 'HT_SCAN') ? '自动选频中' : '')
let radioTimer: ReturnType<typeof setInterval> | undefined
onMounted(() => { radioTimer = setInterval(() => { if (!document.hidden && !busy.value) void refreshWifi(true) }, index.value?.ap ? 15000 : 5000) })
onBeforeUnmount(() => clearInterval(radioTimer))
const modePage = computed(() => !band.value)
const compatibleRadio = computed(() => details.value?.configs.some(c => c.band === '2g' && c.compatibility))
const current = computed(() => {
  const cfgs = details.value?.configs
  const source = modePage.value && compatibleRadio.value && mode.value === 'mlo'
    ? members.value[0] : details.value?.index.members?.[0]
  return cfgs?.find(c => c.interface === source) || cfgs?.[0]
})
// An SSID is at most 32 octets. HTML maxlength counts UTF-16 units
// and may silently truncate pasted text or interrupt IME composition.
const ssidState = computed(() => {
  const value = current.value?.ssid ?? ''
  const bytes = new TextEncoder().encode(value).length
  if (!bytes) return { valid: false, hint: t('请输入 SSID 名称') }
  if (/[\x00-\x1f\x7f\ud800-\udfff]/u.test(value)) return { valid: false, hint: t('SSID 包含无效字符') }
  if (bytes > 32) return { valid: false, hint: t('已超出 {count} 字节', { count: bytes - 32 }) }
  return { valid: true, hint: t('{count} / 32 字节', { count: bytes }) }
})
// Leaving a linked mode does not submit the hidden network fields.
const invalidSsid = computed(() => (!modePage.value || mode.value !== 'independent') && !ssidState.value.valid)
const combinations = computed(() => {
  const names = index.value?.mlo_eligible || []
  const options: {id: string; label: string}[] = []
  for (let mask = 1; mask < (1 << names.length); mask++) {
    const selected = names.filter((_, i) => mask & (1 << i))
    if (selected.length < 2) continue
    options.push({id: selected.join(','), label: selected.map(name => index.value?.bands.find(b => b.primary === name)?.label || name).join(' + ')})
  }
  return options.reverse()
})
const combination = computed({get: () => members.value.join(','), set: value => { members.value = value.split(',') }})
const disabled = computed(() => busy.value || loading.value)
const dirty = computed(() => details.value && baseline.value !== signature())
const changed = computed(() => !!details.value && details.value.index.revision !== index.value?.revision)
const settingsLocked = computed(() => disabled.value || !!index.value?.ap && (!band.value?.configurable || !!indexError.value || changed.value))
const notice = computed(() => error.value || indexError.value || index.value?.ap?.error || (dirty.value && changed.value ? '配置已变更，请撤销草稿' : ''))
const modes = computed(() => {
  const options = [{ id: 'independent', label: '独立配置' }]
  if (index.value?.unified_supported && (!compatibleRadio.value || index.value.mode === 'unified')) {
    options.push({ id: 'unified', label: '多频合一' })
  }
  if (index.value?.mlo_supported) options.push({ id: 'mlo', label: 'MLO' })
  return options
})
const compatibleEncryptions = ['none', 'psk-mixed', 'psk2']
const encryptions = computed(() => {
  if (current.value?.encryptions) return current.value.encryptions
  if (modePage.value || band.value?.id === '6g') return ['owe', 'sae']
  if (compatibleRadio.value) return compatibleEncryptions
  return ['none', 'owe', 'psk2', 'psk-mixed', 'sae', 'sae-mixed']
})
// LuCI can set HT40 and keep an incompatible cipher. Do not silently
// downgrade that network on a subsequent edit to an unrelated field.
const incompatibleSecurity = computed(() => !modePage.value && compatibleRadio.value &&
  !!current.value && !compatibleEncryptions.includes(current.value.encryption))
const invalidCompatibilityKey = computed(() => {
  const cfg = current.value
  if (modePage.value || incompatibleSecurity.value || !cfg || !cfg.compatibility && !cfg.encryptions || !['psk2','psk-mixed','sae','sae-mixed'].includes(cfg.encryption)) return false
  if (!cfg.password) return !cfg.has_password
  const length = new TextEncoder().encode(cfg.password).length
  return !(['psk-mixed','psk2'].includes(cfg.encryption) && /^[0-9a-f]{64}$/i.test(cfg.password) || length >= 8 && length <= 63 && !/[\x00-\x1f\x7f\ud800-\udfff]/u.test(cfg.password))
})
const invalidNetwork = computed(() => invalidSsid.value || incompatibleSecurity.value || invalidCompatibilityKey.value)
function toggleCompatibility(on: boolean) {
  const cfg = current.value
  if (modePage.value || cfg?.band !== '2g' || cfg.compatibility === undefined) return
  const before = baselineData.value.configs?.find(v => v.interface === cfg.interface)
  cfg.compatibility = on
  if (on && !compatibleEncryptions.includes(cfg.encryption)) {
    // Never turn OWE into an open network without an explicit choice.
    cfg.encryption = 'psk2'
  } else if (!on && cfg.encryption === 'psk2' && before) {
    if (before.compatibility && before.restore_encryption && !/^[0-9a-f]{64}$/i.test(cfg.password || '')) {
      cfg.encryption = before.restore_encryption
    }
    if (!before.compatibility && !compatibleEncryptions.includes(before.encryption)) cfg.encryption = before.encryption
  }
}
function signature() { return JSON.stringify({ configs: details.value?.configs, additional: details.value?.additional, mode: mode.value, members: members.value }) }
const accessInterface = ref('linked'), confirmAccess = ref(false)
const baselineData = computed<{ configs?: WifiConfig[]; additional?: WifiAccessTarget[]; mode?: WifiMode; members?: string[] }>(() => JSON.parse(baseline.value || '{}'))
const extra = computed(() => modePage.value && mode.value === details.value?.index.mode && mode.value !== 'independent' ? details.value?.additional || [] : [])
const accessOptions = computed(() => [{ id: 'linked', label: t('统一网络') }, ...extra.value.map(c => ({ id: c.interface, label: c.interface + ' · ' + c.ssid }))])
const secondary = computed(() => extra.value.find(c => c.interface === accessInterface.value))
const accessMembers = computed(() => (details.value?.configs || []).filter(c => !modePage.value || mode.value !== 'mlo' || members.value.includes(c.interface)))
const accessSource = computed(() => secondary.value || accessMembers.value[0])
const access = computed(() => accessSource.value?.access)
function original(target?: WifiAccessTarget) {
  const old = baselineData.value
  return [...old.configs || [], ...old.additional || []].find(v => v.interface === target?.interface)?.access
}
const accessChanged = computed(() => accessSignature(access.value) !== accessSignature(original(accessSource.value)))
const joining = computed(() => modePage.value && mode.value !== 'independent' && (mode.value !== baselineData.value.mode ||
  mode.value === 'mlo' && members.value.join(',') !== baselineData.value.members?.join(',')))
const mixed = computed(() => !secondary.value && modePage.value && mode.value !== 'independent' &&
  accessMembers.value.some(c => accessSignature(original(c)) !== accessSignature(original(accessSource.value))))
const mergeWarning = computed(() => {
  if (!mixed.value) return ''
  const band = details.value?.index.bands.find(b => b.primary === accessSource.value?.interface)
  return t('各频段的名单不同。同步接入规则时，将用 {band} 的黑白名单覆盖所选频段的名单。', { band: band?.label || '' })
})
const submitAccess = computed(() => accessChanged.value || joining.value && mixed.value)
const invalidAccess = computed(() => submitAccess.value && (!access.value || accessInvalid(access.value) ||
  (secondary.value ? [secondary.value] : accessMembers.value).some(c => c.access?.unsupported)))
const onlyAccess = computed(() => {
  if (!accessChanged.value || !baseline.value) return false
  const strip = (_: string, v: unknown) => _ === 'access' ? undefined : v
  return JSON.stringify(baselineData.value, strip) === JSON.stringify(JSON.parse(signature()), strip)
})
const accessWarning = computed(() => {
  const a = access.value
  if (!a || !submitAccess.value) return ''
  const warning = a.enabled && a.mode === 'allow' ? t('未列入白名单的设备将无法连接，包括当前管理设备。请确认已添加需要保留的设备。')
    : a.enabled && a.deny.length ? t('黑名单中的设备将无法连接此 Wi-Fi，已连接的设备也可能断开。') : ''
  return [mergeWarning.value, warning].filter(Boolean).join(' ')
})
function requestApply() {
  if (accessWarning.value) confirmAccess.value = true
  else void apply()
}
function values(c: WifiConfig) {
  return { ssid: c.ssid, broadcast: c.broadcast, encryption: c.encryption, password: ['none', 'owe'].includes(c.encryption) ? undefined : c.password || undefined, isolation: c.isolation }
}
function radio(c: WifiConfig) {
  const previous = baselineData.value.configs?.find(v => v.interface === c.interface)
  return Object.fromEntries((['enabled', 'txpower', 'channel', 'compatibility'] as const).filter(k => !previous || previous[k] !== c[k]).map(k => [k, c[k]]))
}
async function load(force = false) {
  loading.value = true; error.value = ''
  try {
    if (force) clearWifiDraft(pageKey)
    await refreshWifi(force)
    if (!index.value?.available) return
    if (index.value.ap) {
      if (!band.value) { await router.replace({ name: 'wifi-' + index.value.bands[0].id }); return }
      if (!band.value.interfaces.includes(selectedInterface.value)) selectedInterface.value = band.value.interfaces[0]
    }
    if (band.value && (index.value.mode === 'unified' || index.value.mode === 'mlo' && index.value.members?.includes(band.value.primary || ''))) { baseline.value = signature(); await router.replace('/wifi'); return }
    if (String(route.name).startsWith('wifi-') && route.name !== 'wifi-mode' && !band.value) throw new Error('此设备没有该频段')
    const draft = !force && readWifiDraft(pageKey)
    if (draft) {
      details.value = draft.details; mode.value = draft.mode; members.value = draft.members || []
      selectedInterface.value = draft.selectedInterface; accessInterface.value = draft.accessInterface || 'linked'; baseline.value = draft.baseline
      return
    }
    selectedInterface.value = selectedInterface.value || band.value?.primary || band.value?.interfaces[0] || ''
    details.value = await wifiDetails(modePage.value ? 'mode' : selectedInterface.value, force)
    mode.value = details.value.index.mode
    if (!details.value.additional?.some(v => v.interface === accessInterface.value)) accessInterface.value = 'linked'
    members.value = [...(index.value.mode === 'mlo' ? index.value.members || [] : index.value.mlo_eligible || [])]
    baseline.value = signature()
  } catch (e) { error.value = (e as Error).message } finally { loading.value = false }
}
watch(mode, value => {
  if (index.value?.ap || !current.value || value === 'independent' || !modePage.value) return
  if (current.value.txpower == null || ![25, 50, 75, 100].includes(current.value.txpower)) current.value.txpower = 100
  if (!encryptions.value.includes(current.value.encryption)) current.value.encryption = current.value.has_password ? 'sae' : 'owe'
})
async function apply() {
  error.value = ''
  confirmAccess.value = false
  if (!details.value || settingsLocked.value || !dirty.value || invalidAccess.value || !onlyAccess.value && invalidNetwork.value) return
  try {
    const cfg = current.value
    const submittedMode = modePage.value && !onlyAccess.value ? mode.value : undefined
    const params: Record<string, unknown> = onlyAccess.value ? {
      kind: 'access', interface: modePage.value ? accessInterface.value : selectedInterface.value,
    } : modePage.value ? {
      kind: 'mode', mode: mode.value, values: cfg ? { ssid: cfg.ssid, encryption: cfg.encryption, password: cfg.password || undefined } : undefined,
      txpower: cfg?.txpower, members: mode.value === 'mlo' ? members.value : undefined, source_interface: cfg?.interface,
    } : { kind: 'band', interface: selectedInterface.value, values: cfg && index.value?.ap ? apChanges(cfg, baselineData.value.configs![0]) : cfg ? { ...values(cfg), ...radio(cfg) } : undefined }
    if (submitAccess.value) params.access = access.value
    await saveWifi(params, details.value.index.revision)
    clearWifiDraft(pageKey)
    baseline.value = signature()
    if (!active) return
    if (submittedMode === 'independent' && index.value?.available && index.value.mode === 'independent') {
      const firstBand = index.value.bands.find(b => b.id === '2g') || index.value.bands[0]
      if (firstBand) { await router.replace({ name: 'wifi-' + firstBand.id }); return }
    }
    if (submittedMode && submittedMode !== 'independent' && route.name !== 'wifi') { await router.replace('/wifi'); return }
    await load(true)
  } catch (e) { error.value = (e as Error).message; await refreshWifi(true) }
}
async function changeInterface(value: string) {
  if (dirty.value) { error.value = '请先应用或撤销修改'; return }
  selectedInterface.value = value; await load()
}
onBeforeRouteLeave(() => {
  if (dirty.value && !busy.value && details.value) {
    saveWifiDraft(pageKey, { details: details.value, mode: mode.value, members: members.value, selectedInterface: selectedInterface.value, accessInterface: accessInterface.value, baseline: baseline.value })
  } else clearWifiDraft(pageKey)
})
watch(() => index.value?.revision, () => {
  if (active && index.value?.ap && !loading.value && !busy.value && !dirty.value) void load()
})
onMounted(() => { void load() })
</script>
<template>
  <div class="settings-page wifi-page" :aria-busy="disabled">
    <p v-if="radioStatus" class="wifi-runtime-status" role="status">{{ t(radioStatus) }}</p>
    <div class="wifi-heading"><h2>{{ band?.label || (index?.mode === 'independent' ? t('多频合一 / MLO') : 'Wi-Fi') }}</h2><AppButton variant="secondary" :disabled="disabled" @click="load(true)">{{ dirty ? t('撤销修改') : t('刷新') }}</AppButton></div>
    <p v-if="notice" class="auxiliary-error" role="alert">{{ errorText(notice) }}</p>
    <div v-if="loading && !details" class="wifi-empty" role="status">{{ t('正在读取无线配置…') }}</div>
    <div v-else-if="!index?.available" class="wifi-empty">{{ t('未检测到 Wi-Fi 接口') }}</div>
    <template v-else-if="details">
      <SettingsGroup v-if="modePage">
        <SettingsRow :label="t('工作模式')"><template #default="{ labelId }"><AppSelect v-model="mode" :options="modes" :labelledby="labelId" :disabled="settingsLocked || index.conflict || accessChanged || !!secondary" /></template></SettingsRow>
        <SettingsRow v-if="mode === 'mlo'" :label="t('MLO 频段组合')"><template #default="{ labelId }"><AppSelect v-model="combination" :options="combinations" :labelledby="labelId" :disabled="settingsLocked || accessChanged || !!secondary" /></template></SettingsRow>
      </SettingsGroup>
      <p v-if="modePage && compatibleRadio" class="wifi-runtime-status">{{ t('如需将 2.4 GHz 加入多频合一或 MLO，请先关闭兼容网络。') }}</p>
      <SettingsGroup v-if="!modePage && band && band.interfaces.length > 1">
        <SettingsRow :label="t('AP 接口')"><template #default="{ labelId }"><AppSelect :model-value="selectedInterface" :options="band.interfaces.map(id => ({ id, label: id }))" :labelledby="labelId" :disabled="disabled" @update:model-value="changeInterface" /></template></SettingsRow>
      </SettingsGroup>
      <Transition name="wifi-reveal"><div v-if="current && (!modePage || mode !== 'independent')" class="wifi-reveal"><div class="wifi-reveal__inner wifi-settings-grid">
        <SettingsGroup :title="modePage ? t('统一网络') : t('网络配置')"><WifiNetworkFields :key="current.observed ? details.index.revision + current.interface : undefined" :config="current" :ssid-state="ssidState" :revision="details.index.revision" :linked="modePage" :encryptions="encryptions"
          :invalid-key="invalidCompatibilityKey" @compatibility="toggleCompatibility" :disabled="settingsLocked || index.conflict && modePage || !!secondary" /></SettingsGroup>
        <SettingsGroup v-for="cfg in (modePage ? [current] : details.configs)" :key="cfg.interface" :title="t('射频设置')">
          <WifiRadioFields :config="cfg" :power-only="modePage" :disabled="settingsLocked || !!secondary" />
        </SettingsGroup>
        <WifiAccessCard v-if="access" :key="accessSource?.interface" :access="access" :disabled="settingsLocked || index.conflict && modePage" :warning="mergeWarning">
          <SettingsRow v-if="extra.length" :label="t('管控网络')"><template #default="{ labelId }">
            <AppSelect v-model="accessInterface" :options="accessOptions" :labelledby="labelId" :disabled="disabled || !!dirty" />
          </template></SettingsRow>
        </WifiAccessCard>
      </div></div></Transition>
      <p v-if="incompatibleSecurity" class="auxiliary-error" role="alert">{{ t('兼容网络不支持当前加密方式。请重新选择加密方式，或关闭兼容网络。') }}</p>
      <div class="wifi-actions"><AppButton :disabled="settingsLocked || !dirty || invalidAccess || !onlyAccess && invalidNetwork || index.conflict && modePage" @click="requestApply">{{ t('应用设置') }}</AppButton></div>
      <AppModal v-if="confirmAccess" :title="t('确认接入规则')" @close="confirmAccess = false">
        <p>{{ accessWarning }}</p>
        <template #footer>
          <AppButton variant="secondary" @click="confirmAccess = false">{{ t('取消') }}</AppButton>
          <AppButton :disabled="disabled || invalidAccess" @click="apply">{{ t('应用设置') }}</AppButton>
        </template>
      </AppModal>
    </template>
    <ApStations v-if="index?.ap" :view="index.ap" :iface="selectedInterface" />
  </div>
</template>
