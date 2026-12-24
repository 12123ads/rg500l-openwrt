<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { t } from '../i18n'
import { accessInvalid, ruleLimit, validMac, validNote, type WifiAccess } from '../composables/wifiAccess'
import AppButton from './AppButton.vue'
import AppIcon from './AppIcon.vue'
import AppModal from './AppModal.vue'
import AppSelect from './AppSelect.vue'
import AppSwitch from './AppSwitch.vue'
import SettingsGroup from './SettingsGroup.vue'
import SettingsRow from './SettingsRow.vue'

const props = defineProps<{ access: WifiAccess; disabled: boolean; warning?: string }>()
const id = useId()
const list = computed(() => props.access[props.access.mode])
const options = computed(() => [{ id: 'deny', label: t('黑名单') }, { id: 'allow', label: t('白名单') }])
const editor = ref<{ index: number; note: string; mac: string }>()
const deleting = ref<number>()
const pasteError = ref<'mac' | 'note'>()
const noteError = computed(() => editor.value && (pasteError.value === 'note' || !validNote(editor.value.note)))
const macError = computed(() => {
  const v = editor.value
  if (!v) return ''
  if (pasteError.value === 'mac' || v.mac && !validMac(v.mac)) return t('请输入有效的单播 MAC 地址')
  if (list.value.some((r, i) => i !== v.index && r.mac === v.mac.toUpperCase())) return t('此 MAC 地址已在名单中')
  return ''
})
const canSave = computed(() => !props.disabled && editor.value && validMac(editor.value.mac) && !macError.value && !noteError.value)
function edit(index = -1) {
  const rule = list.value[index]
  pasteError.value = undefined
  editor.value = { index, mac: rule?.mac ?? '', note: rule?.note ?? '' }
}
// Text inputs otherwise remove pasted line breaks before validation.
function paste(event: ClipboardEvent, field: 'mac' | 'note') {
  if (/[\r\n]/.test(event.clipboardData?.getData('text') ?? '')) {
    event.preventDefault()
    pasteError.value = field
  }
}
function save() {
  if (!canSave.value || !editor.value) return
  const { index, note, mac } = editor.value
  const value = { note, mac: mac.toUpperCase() }
  if (index < 0) {
    if (list.value.length >= ruleLimit) return
    list.value.push(value)
  } else list.value.splice(index, 1, value)
  editor.value = undefined
}
function remove() {
  if (deleting.value === undefined || props.disabled) return
  list.value.splice(deleting.value, 1)
  deleting.value = undefined
}
</script>

<template>
  <SettingsGroup class="wifi-access" :title="t('接入控制')">
    <slot />
    <p v-if="access.unsupported" role="alert" class="acl-warning">{{ t('已有接入规则无法识别，请先在原配置中检查') }}</p>
    <template v-else>
      <SettingsRow :label="t('启用接入控制')">
        <template #default="{ labelId }">
          <AppSwitch v-model="access.enabled" :label="t('启用接入控制')" :labelledby="labelId" :disabled="disabled" />
        </template>
      </SettingsRow>
      <p v-if="warning" role="status" class="acl-warning">{{ warning }}</p>
      <Transition name="wifi-reveal"><div v-if="access.enabled" class="wifi-reveal"><div class="wifi-reveal__inner">
        <SettingsRow :label="t('接入策略')">
          <template #default="{ labelId }">
            <AppSelect v-model="access.mode" :options="options" :labelledby="labelId" :disabled="disabled" />
          </template>
        </SettingsRow>
        <p class="acl-hint" :class="{ 'acl-error': accessInvalid(access) }" aria-live="polite">
          {{ accessInvalid(access) ? t('请至少添加一台白名单设备') : access.mode === 'allow' ? t('仅允许名单内的设备连接此 Wi-Fi。') : t('阻止名单内的设备连接此 Wi-Fi。') }}
        </p>
        <div class="acl-heading">
          <h3>{{ t('管控规则') }} <span>{{ list.length }} / {{ ruleLimit }}</span></h3>
          <AppButton variant="secondary" :disabled="disabled || list.length >= ruleLimit" @click="edit()">{{ t('添加规则') }}</AppButton>
        </div>
        <ul v-if="list.length" class="acl-list" :aria-label="t('管控规则')">
          <li v-for="(rule, i) in list" :key="rule.mac">
            <div class="acl-device">
              <strong v-if="rule.note">{{ rule.note }}</strong>
              <span :class="{ 'acl-secondary': rule.note }">{{ rule.mac }}</span>
            </div>
            <button class="icon-button" type="button" :aria-label="t('编辑') + ' ' + rule.mac" :title="t('编辑')" :disabled="disabled" @click="edit(i)"><AppIcon name="editUsage" :size="18" /></button>
            <button class="icon-button acl-delete" type="button" :aria-label="t('删除') + ' ' + rule.mac" :title="t('删除')" :disabled="disabled" @click="deleting = i"><AppIcon name="trash" :size="18" /></button>
          </li>
        </ul>
      </div></div></Transition>
      <AppModal v-if="editor" :title="editor.index < 0 ? t('添加规则') : t('编辑规则')" @close="editor = undefined">
        <form class="acl-editor" @submit.prevent="save">
          <label :for="id + '-note'">{{ t('设备备注') }} <span>{{ Array.from(editor.note).length }} / 8</span></label>
          <input :id="id + '-note'" v-model="editor.note" class="wifi-input" :disabled="disabled" :aria-invalid="!!noteError" :aria-describedby="id + '-help'" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false"
            @paste="paste($event, 'note')" @input="pasteError === 'note' && (pasteError = undefined)" />
          <small :id="id + '-help'" :class="{ 'acl-error': noteError }">{{ t('选填，最多 8 个简体汉字、英文字母或数字') }}</small>
          <label :for="id + '-mac'">{{ t('MAC 地址') }}</label>
          <input :id="id + '-mac'" v-model="editor.mac" class="wifi-input" :disabled="disabled" :aria-invalid="!!macError" :aria-describedby="id + '-mac-hint'" dir="ltr" placeholder="AA:BB:CC:DD:EE:FF" autocomplete="off" autocapitalize="characters" autocorrect="off" spellcheck="false" required
            @paste="paste($event, 'mac')" @input="pasteError === 'mac' && (pasteError = undefined)" />
          <small :id="id + '-mac-hint'" :class="{ 'acl-error': macError }" aria-live="polite">{{ macError || t('请填写设备连接此 Wi-Fi 时使用的 MAC 地址。') }}</small>
        </form>
        <template #footer>
          <AppButton variant="secondary" @click="editor = undefined">{{ t('取消') }}</AppButton>
          <AppButton :disabled="!canSave" @click="save">{{ t('保存') }}</AppButton>
        </template>
      </AppModal>
      <AppModal v-if="deleting !== undefined" :title="t('删除规则')" @close="deleting = undefined">
        <p>{{ t('确定从名单中删除 {device} 吗？', { device: list[deleting].mac }) }}</p>
        <template #footer>
          <AppButton variant="secondary" @click="deleting = undefined">{{ t('取消') }}</AppButton>
          <AppButton variant="danger" :disabled="disabled" @click="remove">{{ t('删除') }}</AppButton>
        </template>
      </AppModal>
    </template>
  </SettingsGroup>
</template>

<style scoped>
.acl-hint, .acl-warning, .acl-editor small, .acl-editor label span, .acl-heading h3 span, .acl-secondary {
  font-size:var(--font-sm); line-height:1.5; font-weight:400; color:var(--text-secondary);
}
.acl-hint { margin:-.35rem 0 1rem; }
.acl-warning { margin:.35rem 0 1rem; }
.acl-heading, .acl-list li { display:flex; align-items:center; gap:.4rem; border-top:1px solid var(--divider); padding:.8rem 0; }
.acl-heading { justify-content:space-between; flex-wrap:wrap; gap:.75rem; }
.acl-heading h3, .acl-device, .acl-editor label { margin:0; font-size:var(--font-md); font-weight:600; }
.acl-heading h3 span { margin-inline-start:.4rem; }
.acl-heading .app-button { min-height:2.5rem; padding:.5rem .9rem; color:var(--accent); }
.acl-heading .app-button:disabled { color:var(--disabled-text); }
.acl-list { list-style:none; padding:0; margin:0; }
.acl-device { flex:1; min-width:0; overflow-wrap:anywhere; display:grid; gap:.2rem; font-variant-numeric:tabular-nums; }
.acl-device strong { font-weight:600; }
.acl-list button { flex:none; width:2.75rem; height:2.75rem; }
.acl-list .acl-delete, .acl-hint.acl-error, .acl-editor .acl-error { color:var(--danger-text); }
.acl-editor { display:grid; min-width:0; gap:.4rem; }
.acl-editor label { display:flex; justify-content:space-between; gap:.5rem; }
.acl-editor small + label { margin-top:.8rem; }
.acl-editor input[aria-invalid="true"] { border-color:var(--danger-text); }
</style>
