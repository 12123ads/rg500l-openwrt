<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { t, errorText } from '../i18n'
import StatusCard from './StatusCard.vue'
import SettingsRow from './SettingsRow.vue'
import AppSelect from './AppSelect.vue'
import AppTextField from './AppTextField.vue'
import AppButton from './AppButton.vue'
import AppModal from './AppModal.vue'
type Operator = { mode: string; plmn: string }
type APN = { available: boolean; automatic: boolean; apn: string; username: string; has_password: boolean; auth: string; iptype: string }
type State = { phase: string; revision: number; id?: string; method?: string; error?: string; operator?: Operator; apn?: APN; native_available?: boolean; entries?: { plmn: string; name: string; rat: number; status: number }[] }
const state = ref<State>({phase: 'idle', revision: 0}), error = ref(''), pending = ref(false), confirm = ref('')
const operatorMode = ref('auto'), plmn = ref('')
const apnMode = ref('auto'), apn = ref(''), username = ref(''), password = ref(''), auth = ref('0'), iptype = ref('3'), passwordChanged = ref(false)
const busy = computed(() => pending.value || state.value.phase === 'running')
const operators = computed(() => {
  const seen = new Set<string>()
  return (state.value.entries ?? []).filter(v => !seen.has(v.plmn) && !!seen.add(v.plmn)).map(v => ({id:v.plmn, label: (v.name || v.plmn) + (v.name ? ' · ' + v.plmn : '') + (v.status === 5 ? ' · ' + t('禁止接入') : ''), disabled: v.status === 5}))
})
let timer: ReturnType<typeof setTimeout> | undefined, alive = true, serial = 0
async function rpc(method: string, params: unknown = {}): Promise<State> {
  const controller = new AbortController(), timeout = setTimeout(() => controller.abort(), 15000)
  try {
    const response = await fetch('/api/cellular-advanced', {method:'POST', credentials:'same-origin', cache:'no-store', signal:controller.signal, headers:{'Content-Type':'application/json'},body:JSON.stringify({jsonrpc:'2.0',id:++serial,method,params})})
    const v = await response.json();if (!response.ok || v.error || !v.result) throw new Error(v.error?.message || '蜂窝设置失败，请重试')
    return v.result
  } finally { clearTimeout(timeout) }
}
function fill() {
  if (state.value.operator) { operatorMode.value = state.value.operator.mode === 'manual' ? 'manual' : 'auto'; plmn.value = state.value.operator.plmn }
  if (state.value.apn) { const v = state.value.apn; apnMode.value = v.automatic ? 'auto' : 'manual'; apn.value = v.apn; username.value = v.username; auth.value = v.auth; iptype.value = v.iptype; password.value = ''; passwordChanged.value = false }
}
async function poll(initial = false) {
  try {
    const before = state.value.phase;const next = await rpc('status');if (!alive) return;state.value = next
    if (initial || before === 'running' && next.phase !== 'running') fill()
  } catch (e) { if (alive) error.value = errorText(e instanceof Error ? e.message : '') }
  if (alive && busy.value) timer = setTimeout(() => void poll(), 1500)
}
async function perform(method: string, value?: unknown) {
  if (busy.value) return;pending.value = true;error.value = '';confirm.value = ''
  const request_id = globalThis.crypto?.randomUUID?.() ?? 'cell-' + Date.now() + '-' + Math.random().toString(16).slice(2)
  try { state.value = await rpc(method, {request_id,expected_revision:state.value.revision,confirm:true,value}); fill() }
  catch (e) { error.value = errorText(e instanceof Error ? e.message : '') }
  finally { pending.value = false;clearTimeout(timer);if (alive) void poll() }
}
function apply() {
  const method = confirm.value
  if (method === 'operator.set') void perform(method,{mode:operatorMode.value,plmn:plmn.value})
  else if (method === 'apn.set') {
    if(apnMode.value==='manual' && auth.value!=='0' && !(passwordChanged.value?password.value:state.value.apn?.has_password)){error.value=t('APN 凭据无效');confirm.value='';return}
    void perform(method,{automatic:apnMode.value === 'auto',apn:apn.value,username:username.value,...(passwordChanged.value ? {password:password.value} : {}),auth:auth.value,iptype:iptype.value})
  }
  else void perform(method)
}
onMounted(() => void poll(true))
onBeforeUnmount(() => { alive = false;clearTimeout(timer) })
</script>
<template>
  <div class="advanced-cellular page-stack">
      <StatusCard :title="t('运营商选择')" icon="globe">
        <SettingsRow label="当前选择"><span>{{ state.operator ? state.operator.mode === 'auto' ? t('自动') : state.operator.plmn || '—' : '—' }}</span></SettingsRow>
        <SettingsRow label="选择方式"><template #default="{ labelId }"><AppSelect v-model="operatorMode" :labelledby="labelId" :disabled="busy" :options="[{id:'auto',label:'自动'},{id:'manual',label:'手动'}]" /></template></SettingsRow>
        <template v-if="operatorMode === 'manual'">
          <SettingsRow v-if="operators.length" label="可用运营商"><template #default="{ labelId }"><AppSelect v-model="plmn" :labelledby="labelId" :disabled="busy" :options="operators" /></template></SettingsRow>
          <AppTextField v-model="plmn" label="运营商代码（MCC + MNC）" :disabled="busy" />
        </template>
        <div class="advanced-cellular__actions"><AppButton variant="secondary" :disabled="busy || !state.native_available" @click="confirm = 'operator.scan'">{{ t('搜索运营商') }}</AppButton><AppButton :disabled="busy || !state.native_available" @click="confirm = 'operator.set'">{{ t('应用') }}</AppButton></div>
      </StatusCard>
      <StatusCard :title="t('接入点 APN')" icon="network">
        <template v-if="state.apn?.available">
          <SettingsRow label="配置方式"><template #default="{ labelId }"><AppSelect v-model="apnMode" :labelledby="labelId" :disabled="busy" :options="[{id:'auto',label:'自动'},{id:'manual',label:'手动'}]" /></template></SettingsRow>
          <template v-if="apnMode === 'manual'">
            <AppTextField v-model="apn" label="APN 名称" :disabled="busy" />
            <SettingsRow label="认证方式"><template #default="{ labelId }"><AppSelect v-model="auth" :labelledby="labelId" :disabled="busy" :options="[{id:'0',label:'无需认证'},{id:'1',label:'PAP'},{id:'2',label:'CHAP'},{id:'3',label:'PAP / CHAP'}]" /></template></SettingsRow>
            <div v-if="auth !== '0'" class="advanced-cellular__fields"><AppTextField v-model="username" label="用户名" :disabled="busy" /><AppTextField v-model="password" type="password" label="密码" :placeholder="state.apn.has_password ? '保留已保存密码' : ''" :disabled="busy" @update:model-value="passwordChanged = true" /></div>
            <SettingsRow label="IP 类型"><template #default="{ labelId }"><AppSelect v-model="iptype" :labelledby="labelId" :disabled="busy" :options="[{id:'1',label:'IPv4'},{id:'2',label:'IPv6'},{id:'3',label:'IPv4 / IPv6'}]" /></template></SettingsRow>
          </template>
          <div class="advanced-cellular__actions"><AppButton :disabled="busy" @click="confirm = 'apn.set'">{{ t('应用') }}</AppButton></div>
        </template>
        <p v-else>{{ t('当前拨号接口不支持 APN 配置') }}</p>
      </StatusCard>
    <div class="advanced-cellular__status" role="status"><span v-if="busy">{{ state.method === 'operator.scan' ? t('正在搜索运营商，最长需要三分钟') : t('正在读取或应用蜂窝设置') }}</span><span v-else-if="error || state.error" role="alert">{{ error || errorText(state.error) }}</span><AppButton variant="secondary" :disabled="busy" @click="perform('refresh')">{{ t('刷新状态') }}</AppButton></div>
    <AppModal v-if="confirm" :title="t('确认蜂窝设置')" :busy="pending" @close="confirm = ''"><p>{{ confirm === 'operator.scan' ? t('搜索期间蜂窝连接可能短暂中断。是否继续？') : t('更改后蜂窝连接可能重新建立。是否继续？') }}</p><template #footer><AppButton variant="secondary" @click="confirm = ''">{{ t('取消') }}</AppButton><AppButton @click="apply">{{ t('确认') }}</AppButton></template></AppModal>
  </div>
</template>
<style scoped>
.advanced-cellular { min-width:0; }
.advanced-cellular__fields { display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:1.25rem; }
.advanced-cellular__actions,.advanced-cellular__status { display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap;gap:.75rem;margin-top:1rem; }
.advanced-cellular__status { min-height:2.75rem;margin-top:0;color:var(--text-secondary);font-size:.875rem; }
.advanced-cellular__status span { margin-right:auto;overflow-wrap:anywhere; }
.advanced-cellular__fields { margin-block:var(--space-4); }
.advanced-cellular :deep(.card-body > .text-field) { margin-block:var(--space-4); }
.advanced-cellular :deep(.card-body > .settings-row:first-child) { padding-top:0; }
@media(max-width:36rem){.advanced-cellular__fields{grid-template-columns:minmax(0,1fr);gap:var(--space-4)}}
</style>
