<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'
import StatusCard from '../components/StatusCard.vue'
import AppButton from '../components/AppButton.vue'
import AppSelect from '../components/AppSelect.vue'
import AppSwitch from '../components/AppSwitch.vue'
import SettingsGroup from '../components/SettingsGroup.vue'
import SettingsRow from '../components/SettingsRow.vue'
import { normalizeRuntime, normalizeUpnp, upnpRpc, type UpnpData, type UpnpMapping, type UpnpRule, type UpnpRuntime, type UpnpSettings } from '../composables/upnpRpc'
import '../styles/upnp.css'

const data = ref<UpnpData>(), draft = ref<UpnpSettings>(), rules = ref<UpnpRule[]>([]), runtime = ref<UpnpRuntime>()
const busy = ref(false), loading = ref(true), error = ref(''), pollError = ref(''), confirmRefresh = ref(false)
const removing = ref<UpnpMapping>(), tab = ref('general')
const tabs = [{ id: 'general', label: '常规设置' }, { id: 'advanced', label: '高级设置' }, { id: 'rules', label: '访问规则' }]
let timer: ReturnType<typeof setTimeout>, mounted = true, polling = false, nextRule = 0
const dirty = computed(() => !!data.value && (JSON.stringify(draft.value) !== JSON.stringify(data.value.settings) || JSON.stringify(rules.value) !== JSON.stringify(data.value.rules)))
const locked = computed(() => busy.value || !runtime.value?.available || !!runtime.value?.custom_config)
const interfaceOptions = computed(() => [{ id: '', label: '自动检测' }, ...(data.value?.interfaces || []).map(id => ({ id, label: id }))])
const zoneOptions = computed(() => [{ id: '', label: '自动检测' }, ...(data.value?.zones || []).map(id => ({ id, label: id }))])
const generalFlags = [
  { key: 'enabled', label: '启动服务' }, { key: 'enable_upnp', label: 'UPnP IGD' },
  { key: 'enable_natpmp', label: 'PCP / NAT-PMP' },
  { key: 'secure_mode', label: '安全模式' },
  { key: 'igdv1', label: 'IGDv1 模式' }, { key: 'log_output', label: '详细日志' },
] as const
const numericFields = [
  { key: 'download', label: '下行速率（KByte/s）', placeholder: '不指定' },
  { key: 'upload', label: '上行速率（KByte/s）', placeholder: '不指定' },
  { key: 'port', label: '服务端口', placeholder: '5000' },
] as const
const advancedFields = [
  { key: 'uuid', label: 'UUID', placeholder: '自动生成' },
  { key: 'serial_number', label: '序列号', placeholder: '服务默认值' },
  { key: 'model_number', label: '型号', placeholder: '服务默认值' },
  { key: 'notify_interval', label: '广播间隔（秒）', placeholder: '30' },
  { key: 'clean_ruleset_threshold', label: '闲置映射清理阈值（包）', placeholder: '20' },
  { key: 'clean_ruleset_interval', label: '闲置映射清理间隔（秒）', placeholder: '600' },
  { key: 'presentation_url', label: '展示地址', placeholder: 'http://192.168.0.1/' },
  { key: 'upnp_lease_file', label: '租约文件', placeholder: '/var/run/miniupnpd.leases' },
] as const
const protocols = computed(() => [
  { label: 'UPnP IGD', active: runtime.value?.upnp, value: stateLabel(runtime.value?.upnp) },
  { label: 'PCP', active: runtime.value?.pcp === 'supported', value: runtime.value?.pcp === 'unknown' ? '待确认' : runtime.value?.pcp === 'unsupported' ? '未支持' : stateLabel(runtime.value?.pcp === 'supported') },
  { label: 'NAT-PMP', active: runtime.value?.natpmp, value: stateLabel(runtime.value?.natpmp) },
])
function stateLabel(active?: boolean) { return !runtime.value ? '—' : !runtime.value.available ? '未安装' : active ? '运行中' : runtime.value.running ? '已关闭' : '已停止' }
function accept(value: UpnpData, replace = false) {
  if (!mounted) return
  data.value = normalizeUpnp(value); runtime.value = data.value.runtime
  if (replace) { draft.value = { ...data.value.settings }; rules.value = data.value.rules.map(row => ({ ...row })) }
}
function fail(cause: unknown) { if (mounted) error.value = cause instanceof Error ? cause.message : 'UPnP 操作失败' }
async function action(work: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''; pollError.value = ''
  try { await work() } catch (cause) { fail(cause) } finally { busy.value = false }
}
async function load() {
  confirmRefresh.value = false
  await action(async () => { accept(await upnpRpc<UpnpData>('get'), true) })
  loading.value = false
}
async function poll() {
  if (!mounted) return
  if (!busy.value && !polling && !document.hidden) {
    polling = true
    try {
      const value = await upnpRpc<UpnpRuntime>('status')
      if (mounted && !busy.value) { runtime.value = normalizeRuntime(value); pollError.value = '' }
    } catch { if (mounted && !busy.value) pollError.value = '刷新失败' }
    finally { polling = false }
  }
  if (mounted) timer = setTimeout(poll, 5000)
}
async function apply() {
  if (!draft.value || !data.value || locked.value) return
  await action(async () => {
    accept(await upnpRpc<UpnpData>('apply', { revision: data.value!.revision, settings: draft.value, rules: rules.value }), true)
  })
}
function addRule() { rules.value.push({ id: 'new-' + ++nextRule, comment: '', ext_ports: '1024-65535', int_addr: '0.0.0.0/0', int_ports: '1024-65535', action: 'allow' }) }
function moveRule(index: number, offset: number) { const [row] = rules.value.splice(index, 1); rules.value.splice(index + offset, 0, row) }
async function deleteMapping() {
  if (!data.value || !removing.value) return
  const id = removing.value.id
  await action(async () => {
    const value = await upnpRpc<UpnpData>('delete', { id, revision: data.value!.revision })
    const wasDirty = dirty.value; accept(value, !wasDirty); removing.value = undefined
  })
}
function selectTab(event: KeyboardEvent, index: number) {
  let next = index
  if (event.key === 'ArrowRight') next = (index + 1) % tabs.length
  else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = tabs.length - 1
  else return
  event.preventDefault(); tab.value = tabs[next].id; document.getElementById('upnp-tab-' + tab.value)?.focus()
}
function unload(event: BeforeUnloadEvent) { if (dirty.value || busy.value) event.preventDefault() }
onBeforeRouteLeave(() => !dirty.value && !busy.value || window.confirm(t(busy.value ? '设置正在应用，离开页面？' : '放弃未保存的修改？')))
onMounted(async () => { window.addEventListener('beforeunload', unload); await load(); if (mounted) timer = setTimeout(poll, 5000) })
onBeforeUnmount(() => { mounted = false; clearTimeout(timer); window.removeEventListener('beforeunload', unload) })
</script>

<template>
  <div class="page-stack upnp-page" :aria-busy="loading || busy">
    <StatusCard :title="t('服务状态')" icon="network">
      <template #action><AppButton variant="secondary" :disabled="busy" @click="dirty ? confirmRefresh = true : load()">{{ t('刷新') }}</AppButton></template>
      <div class="upnp-status-grid">
        <div v-for="item in protocols" :key="item.label"><span>{{ t(item.label) }}</span><strong :class="{ 'is-running': item.active }"><i aria-hidden="true" />{{ t(item.value) }}</strong></div>
      </div>
      <p v-if="pollError" class="upnp-hint" role="status">{{ errorText(pollError) }}</p>
    </StatusCard>
    <p v-if="error" class="upnp-feedback is-error" role="alert">{{ errorText(error) }}</p>
    <div v-if="confirmRefresh" class="upnp-confirm" role="alert"><p>{{ t('放弃未保存的修改？') }}</p><div><AppButton variant="secondary" @click="confirmRefresh = false">{{ t('取消') }}</AppButton><AppButton @click="load">{{ t('重新读取') }}</AppButton></div></div>
    <StatusCard :title="t('活动映射')" icon="layers">
      <template #action><span class="upnp-count">{{ runtime?.mappings.length || 0 }} {{ t('条') }}</span></template>
      <p v-if="runtime?.running && !runtime.mappings_readable" class="upnp-hint" role="status">{{ t('读取失败') }}</p>
      <div v-if="runtime?.mappings.length" class="upnp-mapping-list">
        <div class="upnp-mapping-head" aria-hidden="true"><span>{{ t('协议 / 外部端口') }}</span><span>{{ t('客户端 / 端口') }}</span><span>{{ t('描述') }}</span><span /></div>
        <article v-for="mapping in runtime.mappings" :key="mapping.id" class="upnp-mapping">
          <div><small>{{ t('协议 / 外部端口') }}</small><strong>{{ mapping.proto }} · {{ mapping.extport }}</strong></div>
          <div><small>{{ t('客户端 / 端口') }}</small><span>{{ mapping.intaddr }}:{{ mapping.intport }}</span><em v-if="mapping.host">{{ mapping.host }}</em></div>
          <div><small>{{ t('描述') }}</small><span>{{ mapping.description || '—' }}</span></div>
          <AppButton variant="secondary" :disabled="busy || !mapping.deletable || !!runtime.custom_config" :aria-label="t('删除映射') + ' ' + mapping.proto + ' ' + mapping.extport" @click="removing = mapping">{{ t('删除') }}</AppButton>
        </article>
      </div>
      <p v-else class="upnp-empty">{{ loading ? t('正在读取…') : t('暂无活动映射') }}</p>
      <div v-if="removing" class="upnp-confirm" role="alert">
        <p>{{ t('删除映射 {mapping}？', { mapping: `${removing.proto} ${removing.extport} → ${removing.intaddr}:${removing.intport}` }) }}</p>
        <div><AppButton variant="secondary" :disabled="busy" @click="removing = undefined">{{ t('取消') }}</AppButton><AppButton :disabled="busy" @click="deleteMapping">{{ busy ? t('正在删除…') : t('删除映射') }}</AppButton></div>
      </div>
    </StatusCard>
    <StatusCard v-if="draft" :title="t('MiniUPnP 设置')" icon="settings">
      <p v-if="runtime?.custom_config" class="upnp-hint">{{ t('自定义配置：') }}{{ runtime.custom_config }}</p>
      <div class="upnp-tabs" role="tablist" :aria-label="t('MiniUPnP 设置')">
        <button v-for="(item, index) in tabs" :id="'upnp-tab-' + item.id" :key="item.id" role="tab" :aria-selected="tab === item.id" :aria-controls="'upnp-panel-' + item.id" :tabindex="tab === item.id ? 0 : -1" @click="tab = item.id" @keydown="selectTab($event, index)">{{ t(item.label) }}</button>
      </div>
      <form @submit.prevent="apply">
        <Transition name="upnp-panel" mode="out-in">
          <div :id="'upnp-panel-' + tab" :key="tab" role="tabpanel" :aria-labelledby="'upnp-tab-' + tab">
            <SettingsGroup v-if="tab === 'general'">
              <SettingsRow v-for="field in generalFlags" :key="field.key" :label="field.label" v-slot="ids">
                <AppSwitch v-model="draft[field.key]" :label="field.label" :labelledby="ids.labelId" :disabled="locked" />
              </SettingsRow>
              <SettingsRow v-for="field in numericFields" :key="field.key" :label="field.label" v-slot="ids">
                <input v-model="draft[field.key]" class="upnp-input" type="text" inputmode="numeric" :placeholder="t(field.placeholder)" :aria-labelledby="ids.labelId" :disabled="locked" maxlength="6" />
              </SettingsRow>
            </SettingsGroup>
            <div v-else-if="tab === 'advanced'" class="upnp-advanced">
              <SettingsGroup>
                <SettingsRow :label="t('使用系统运行时间')" v-slot="ids"><AppSwitch v-model="draft.system_uptime" :label="t('使用系统运行时间')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('禁用 IPv6')" v-slot="ids"><AppSwitch v-model="draft.ipv6_disable" :label="t('禁用 IPv6')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('外部 IPv4 接口')" v-slot="ids"><AppSelect v-model="draft.external_iface" :options="interfaceOptions" :label="t('外部 IPv4 接口')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('外部 IPv6 接口')" v-slot="ids"><AppSelect v-model="draft.external_iface6" :options="interfaceOptions" :label="t('外部 IPv6 接口')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('外部防火墙区域')" v-slot="ids"><AppSelect v-model="draft.external_zone" :options="zoneOptions" :label="t('外部防火墙区域')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('内部接口')" v-slot="ids"><input v-model="draft.internal_iface" class="upnp-input" placeholder="lan" :aria-labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('外部 IPv4 地址')" v-slot="ids"><input v-model="draft.external_ip" class="upnp-input" :placeholder="t('自动')" :aria-labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow v-for="field in advancedFields" :key="field.key" :label="field.label" v-slot="ids"><input v-model="draft[field.key]" class="upnp-input" :placeholder="t(field.placeholder)" :aria-labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <SettingsRow :label="t('使用 STUN')" v-slot="ids"><AppSwitch v-model="draft.use_stun" :label="t('使用 STUN')" :labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                <template v-if="draft.use_stun">
                  <SettingsRow :label="t('STUN 服务器')" v-slot="ids"><input v-model="draft.stun_host" class="upnp-input" :aria-labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                  <SettingsRow :label="t('STUN 端口')" v-slot="ids"><input v-model="draft.stun_port" class="upnp-input" inputmode="numeric" placeholder="3478" :aria-labelledby="ids.labelId" :disabled="locked" /></SettingsRow>
                </template>
              </SettingsGroup>
            </div>
            <div v-else>
              <div class="upnp-rules-heading"><AppButton variant="secondary" :disabled="locked || rules.length >= 128" @click="addRule">{{ t('添加规则') }}</AppButton></div>
              <p v-if="!rules.length" class="upnp-empty">{{ t('暂无访问规则') }}</p>
              <TransitionGroup name="upnp-rule" tag="div" class="upnp-rules">
                <article v-for="(rule, index) in rules" :key="rule.id" class="upnp-rule">
                  <header><strong>{{ t('规则') }} {{ index + 1 }}</strong><div><AppButton variant="secondary" :disabled="locked || index === 0" :aria-label="t('上移规则') + ' ' + (index + 1)" @click="moveRule(index, -1)">{{ t('上移') }}</AppButton><AppButton variant="secondary" :disabled="locked || index === rules.length - 1" :aria-label="t('下移规则') + ' ' + (index + 1)" @click="moveRule(index, 1)">{{ t('下移') }}</AppButton><AppButton variant="secondary" :disabled="locked" :aria-label="t('移除规则') + ' ' + (index + 1)" @click="rules.splice(index, 1)">{{ t('移除') }}</AppButton></div></header>
                  <div class="upnp-rule-fields">
                    <label>{{ t('名称') }}<input v-model="rule.comment" class="upnp-input" :disabled="locked" maxlength="128" /></label>
                    <label>{{ t('外部端口') }}<input v-model="rule.ext_ports" class="upnp-input" :disabled="locked" placeholder="1024-65535" /></label>
                    <label>{{ t('内部地址') }}<input v-model="rule.int_addr" class="upnp-input" :disabled="locked" placeholder="0.0.0.0/0" /></label>
                    <label>{{ t('内部端口') }}<input v-model="rule.int_ports" class="upnp-input" :disabled="locked" placeholder="1024-65535" /></label>
                    <div class="upnp-rule-action"><span :id="'upnp-action-' + rule.id">{{ t('动作') }}</span><AppSelect v-model="rule.action" :options="[{ id: 'allow', label: t('允许') }, { id: 'deny', label: t('拒绝') }]" :label="t('规则动作')" :labelledby="'upnp-action-' + rule.id" :disabled="locked" /></div>
                  </div>
                </article>
              </TransitionGroup>
            </div>
          </div>
        </Transition>
        <footer class="upnp-actions"><AppButton variant="secondary" :disabled="locked || !dirty" @click="accept(data!, true)">{{ t('撤销更改') }}</AppButton><AppButton :disabled="locked" @click="apply">{{ busy ? t('正在应用…') : t('保存并应用') }}</AppButton></footer>
      </form>
    </StatusCard>
  </div>
</template>
