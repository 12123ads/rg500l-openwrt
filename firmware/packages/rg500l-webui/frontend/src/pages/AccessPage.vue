<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AppButton from '../components/AppButton.vue'
import AppSelect from '../components/AppSelect.vue'
import AppSwitch from '../components/AppSwitch.vue'
import PasswordField from '../components/WifiPasswordField.vue'
import SettingsGroup from '../components/SettingsGroup.vue'
import SettingsRow from '../components/SettingsRow.vue'
import { AccessError, accessRpc, normalizeAccess, type AccessSettings, type AccessSession, type SshInstance } from '../composables/accessRpc'
import '../styles/access.css'
import { changePassword } from '../composables/useAuth'
import { validPassword } from '../composables/passwordPolicy'

const tabs = [{ id: 'password', label: '路由器密码' }, { id: 'ssh', label: 'SSH 访问' }, { id: 'keys', label: 'SSH 公钥' }]
const tab = ref('password'), settings = ref<AccessSettings>(), session = ref<AccessSession>()
const busy = ref(false), loading = ref(true), error = ref('')
const password = ref(''), confirmation = ref(''), currentPassword = ref('')
const instances = ref<SshInstance[]>([]), keyText = ref(''), removing = ref(''), fileInput = ref<HTMLInputElement>()
const dragging = ref(false)
let nextInstance = 0, mounted = true
const dirty = computed(() => JSON.stringify(instances.value) !== JSON.stringify(settings.value?.instances || []))
const interfaceOptions = computed(() => [{ id: '', label: '全部接口' }, ...(settings.value?.interfaces || []).map(id => ({ id, label: id }))])
function options(row: SshInstance) {
  return interfaceOptions.value.some(option => option.id === row.interface) ? interfaceOptions.value :
    [...interfaceOptions.value, { id: row.interface, label: t('{interface}（未找到）', { interface: row.interface }), disabled: true }]
}
function accept(value: AccessSettings, replaceDraft = false) {
  if (!mounted) return
  settings.value = normalizeAccess(value)
  if (replaceDraft) instances.value = settings.value.instances.map(row => ({ ...row }))
}
function fail(cause: unknown) {
  if (!mounted) return
  error.value = cause instanceof Error ? cause.message : '管理操作失败'
  if (cause instanceof AccessError && cause.code === -32001) {
    if (session.value) session.value.authenticated = false
    password.value = confirmation.value = currentPassword.value = ''
  }
}
async function action(work: () => Promise<void>) {
  if (busy.value) return
  busy.value = true; error.value = ''
  try { await work() } catch (cause) { fail(cause) } finally { busy.value = false }
}
async function load() {
  await action(async () => {
    session.value = await accessRpc<AccessSession>('status')
    if (session.value.authenticated) accept(await accessRpc<AccessSettings>('get'), true)
  })
  loading.value = false
}
async function setPassword() {
  if (!validPassword(password.value)) { error.value = '新密码须为 8–16 位，包含大小写英文字母、数字和符号'; return }
  if (password.value !== confirmation.value) { error.value = '两次输入的密码不一致'; return }
  await action(async () => {
    await changePassword(password.value, confirmation.value)
    password.value = confirmation.value = ''
    if (settings.value) settings.value.password_set = true
    if (session.value) session.value.password_set = true
  })
}
function addInstance() {
  let port = 22
  while (instances.value.some(row => row.port === port)) port = port === 22 ? 2222 : port + 1
  instances.value.push({ id: 'new-' + ++nextInstance, interface: settings.value?.interfaces.includes('lan') ? 'lan' : '',
    port, enabled: true, password_auth: true, root_password_auth: true, gateway_ports: false, root_login: true })
}
async function applySsh() {
  if (!settings.value) return
  if (instances.value.some(row => !Number.isInteger(row.port) || row.port < 1 || row.port > 65535)) { error.value = 'SSH 端口须为 1–65535 的整数'; return }
  await action(async () => {
    accept(await accessRpc<AccessSettings>('ssh', { revision: settings.value!.revision, instances: instances.value }), true)
  })
}
async function readFiles(files: FileList | null) {
  if (!files?.length || busy.value) return
  await action(async () => {
    if (files.length > 16) throw new Error('一次最多选择 16 个公钥文件')
    const values: string[] = []
    for (const file of Array.from(files)) {
      if (!file.name.toLowerCase().endsWith('.pub')) throw new Error('请选择 .pub 公钥文件')
      if (file.size > 16384) throw new Error('公钥文件过大')
      const text = await file.text()
      if (text.includes('PRIVATE KEY')) throw new Error('仅支持公钥（.pub）')
      values.push(text.trim())
    }
    const next = [keyText.value.trim(), ...values].filter(Boolean).join('\n')
    if (new TextEncoder().encode(next).length > 32768) throw new Error('公钥内容过大')
    keyText.value = next
  })
  if (fileInput.value) fileInput.value.value = ''
}
function drop(event: DragEvent) {
  dragging.value = false
  void readFiles(event.dataTransfer?.files || null)
}
async function addKey() {
  if (!settings.value) return
  await action(async () => {
    accept(await accessRpc<AccessSettings>('key_add', { revision: settings.value!.keys_revision, text: keyText.value }))
    keyText.value = ''
  })
}
async function removeKey(id: string) {
  if (!settings.value) return
  await action(async () => {
    accept(await accessRpc<AccessSettings>('key_remove', { revision: settings.value!.keys_revision, id }))
    removing.value = ''
  })
}
function selectTab(event: KeyboardEvent, index: number) {
  let next = index
  if (event.key === 'ArrowRight') next = (index + 1) % tabs.length
  else if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length
  else if (event.key === 'Home') next = 0
  else if (event.key === 'End') next = tabs.length - 1
  else return
  event.preventDefault(); tab.value = tabs[next].id
  document.getElementById('access-tab-' + tab.value)?.focus()
}
onMounted(() => { void load() })
onBeforeUnmount(() => { mounted = false; password.value = confirmation.value = currentPassword.value = '' })
</script>

<template>
  <div class="settings-page wifi-page access-page" :aria-busy="busy">
    <div class="wifi-heading"><h2>{{ t('管理权') }}</h2></div>
    <p v-if="error" class="auxiliary-error access-feedback" role="alert">{{ errorText(error) }}</p>
    <div v-if="loading" class="wifi-empty" role="status">{{ t('正在读取管理设置…') }}</div>
    <template v-else-if="settings">
      <div class="access-tabs" role="tablist" :aria-label="t('管理设置')">
        <button v-for="(item, index) in tabs" :id="'access-tab-' + item.id" :key="item.id" role="tab" type="button"
          :aria-selected="tab === item.id" :aria-controls="'access-panel-' + item.id" :tabindex="tab === item.id ? 0 : -1"
          @click="tab = item.id" @keydown="selectTab($event, index)">{{ t(item.label) }}</button>
      </div>
      <Transition name="access-panel" mode="out-in">
        <section :id="'access-panel-' + tab" :key="tab" role="tabpanel" :aria-labelledby="'access-tab-' + tab" tabindex="0">
          <form v-if="tab === 'password'" @submit.prevent="setPassword">
            <SettingsGroup>
              <SettingsRow :label="t('新密码')"><template #default="{ labelId }"><PasswordField v-model="password" :labelledby="labelId" :placeholder="t('8–16 位字符')" :disabled="busy" /></template></SettingsRow>
              <SettingsRow :label="t('确认密码')"><template #default="{ labelId }"><PasswordField v-model="confirmation" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
            </SettingsGroup>
            <div class="wifi-actions"><button type="submit" class="app-button app-button--primary" :disabled="busy || !password || !confirmation">{{ busy ? t('正在保存…') : t('保存密码') }}</button></div>
          </form>
          <template v-else-if="tab === 'ssh'">
            <div v-if="!settings.ssh_available" class="wifi-empty">{{ t('设备未安装 Dropbear') }}</div>
            <template v-else>
              <div v-if="!instances.length" class="access-empty">{{ t('尚未配置 SSH 访问') }}</div>
              <section v-for="(row, index) in instances" :key="row.id" class="access-instance" :aria-label="t('SSH 实例') + ' ' + (index + 1)">
                <div class="access-instance__heading"><h3>{{ t('SSH 实例') }} {{ index + 1 }}</h3><AppButton class="access-delete" variant="secondary" :disabled="busy" @click="instances.splice(index, 1)">{{ t('移除') }}</AppButton></div>
                <SettingsGroup>
                  <SettingsRow :label="t('启用')"><template #default="{ labelId }"><AppSwitch v-model="row.enabled" :label="t('启用')" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                  <SettingsRow :label="t('监听接口')"><template #default="{ labelId }"><AppSelect v-model="row.interface" :options="options(row)" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                  <SettingsRow :label="t('SSH 端口')"><template #default="{ labelId }"><input v-model.number="row.port" class="wifi-input" type="number" inputmode="numeric" min="1" max="65535" step="1" :aria-labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                  <SettingsRow :label="t('密码验证')"><template #default="{ labelId }"><AppSwitch v-model="row.password_auth" :label="t('密码验证')" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                  <SettingsRow :label="t('允许 root 用户凭密码登录')"><template #default="{ labelId }"><AppSwitch v-model="row.root_password_auth" :label="t('允许 root 用户凭密码登录')" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                  <SettingsRow :label="t('网关端口')"><template #default="{ labelId }"><AppSwitch v-model="row.gateway_ports" :label="t('网关端口')" :labelledby="labelId" :disabled="busy" /></template></SettingsRow>
                </SettingsGroup>
              </section>
              <AppButton variant="secondary" :disabled="busy || instances.length >= 16" @click="addInstance">{{ t('添加实例') }}</AppButton>
              <div class="wifi-actions access-actions"><AppButton v-if="dirty" variant="secondary" :disabled="busy" @click="instances = settings.instances.map(row => ({ ...row }))">{{ t('撤销修改') }}</AppButton><AppButton :disabled="busy || !dirty" @click="applySsh">{{ busy ? t('正在应用…') : t('应用设置') }}</AppButton></div>
            </template>
          </template>
          <template v-else>
            <div v-if="!settings.keys.length" class="access-empty">{{ t('暂无 SSH 公钥') }}</div>
            <ul v-else class="access-keys" :aria-label="t('已授权的 SSH 公钥')">
              <li v-for="key in settings.keys" :key="key.id" class="access-key">
                <div class="access-key__info"><strong>{{ key.comment || t('未命名公钥') }}</strong><span>{{ key.algorithm }}</span><code v-if="key.fingerprint">{{ key.fingerprint }}</code><span v-if="!key.valid">{{ t('格式无效') }}</span><span v-else-if="key.supported === false">{{ t('不支持此类型') }}</span></div>
                <div v-if="removing === key.id" class="access-key__actions"><AppButton variant="secondary" :disabled="busy" @click="removing = ''">{{ t('取消') }}</AppButton><AppButton class="access-delete" variant="secondary" :disabled="busy" @click="removeKey(key.id)">{{ t('确认删除') }}</AppButton></div>
                <AppButton v-else class="access-delete" variant="secondary" :disabled="busy" :aria-label="t('删除') + ' ' + (key.comment || key.algorithm)" @click="removing = key.id">{{ t('删除') }}</AppButton>
              </li>
            </ul>
            <div class="access-import" :class="{ 'is-dragging': dragging }" @dragover.prevent="dragging = true" @dragleave.self="dragging = false" @drop.prevent="drop">
              <label for="access-public-key">{{ t('添加 SSH 公钥') }}</label>
              <textarea id="access-public-key" v-model="keyText" class="wifi-input" rows="4" placeholder="ssh-ed25519 AAAA…" spellcheck="false" autocapitalize="off" autocorrect="off" :disabled="busy" />
              <input ref="fileInput" class="sr-only" type="file" accept=".pub" multiple tabindex="-1" :aria-label="t('选择公钥文件')" :disabled="busy" @change="readFiles(($event.target as HTMLInputElement).files)" />
              <div class="access-import__actions"><AppButton variant="secondary" :disabled="busy" @click="fileInput?.click()">{{ t('选择文件') }}</AppButton><AppButton :disabled="busy || !keyText.trim()" @click="addKey">{{ busy ? t('正在保存…') : t('添加公钥') }}</AppButton></div>
            </div>
          </template>
        </section>
      </Transition>
    </template>
  </div>
</template>
