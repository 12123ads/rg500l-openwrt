<script setup lang="ts">
import { computed, ref } from 'vue'
import { t, errorText } from '../i18n'
import { refreshAuth, restoreRaw1, uploadRaw1, beginRaw1Reconnect, stopRaw1Reconnect, raw1Reconnecting, raw1ReconnectTimedOut, type Raw1Preview, type FactoryPartition, type RecoveryState } from '../composables/useAuth'
const props=withDefaults(defineProps<{recovery:RecoveryState;partition?:FactoryPartition}>(),{partition:'raw1'})
const fhdata=computed(() => props.partition==='fh_data')
const qraw=computed(() => props.partition==='qraw')
const sizeError=computed(() => qraw.value?'请选择完整的 3 MiB qraw 分区备份':fhdata.value?'请选择完整的 160 MiB fh_data 分区备份':'请选择完整的 2 MiB raw1 分区备份')
const chooseLabel=computed(() => qraw.value?'选择 qraw 备份':fhdata.value?'选择 fh_data 备份':'选择 raw1 备份')
const preview=ref<Raw1Preview>(), filename=ref(''), sn=ref(''), own=ref(false), busy=ref(false), error=ref('')
const rebooting=computed(() => raw1Reconnecting.value || props.recovery.state==='rebooting')
const confirmed=computed(() => own.value && preview.value && (fhdata.value?/^[A-Za-z0-9]{1,64}$/:/^\d{14}$/).test(sn.value) && !/^0+$/.test(sn.value))
if(props.recovery.state==='rebooting' && !raw1Reconnecting.value) beginRaw1Reconnect()
async function select(event:Event) {
  const input=event.target as HTMLInputElement, file=input.files?.[0];input.value=''
  if(!file || busy.value) return
  preview.value=undefined;error.value='';sn.value='';own.value=false;filename.value=''
  if(file.size!==props.recovery.size) { error.value=sizeError.value;return }
  busy.value=true
  try {
    const result=await uploadRaw1(file,props.partition)
    if((qraw.value || result.partition==='qraw') && (result.partition!==props.partition || result.size!==props.recovery.size)) throw new Error('分区状态已变化，请重新选择备份')
    preview.value=result;filename.value=file.name
  }
  catch(cause) { error.value=cause instanceof Error?cause.message:'原厂数据恢复失败' }
  finally { busy.value=false }
}
async function restore() {
  if(busy.value || !confirmed.value || !preview.value) return
  busy.value=true;error.value=''
  beginRaw1Reconnect()
  try { await restoreRaw1(preview.value.token,sn.value,own.value,props.partition);beginRaw1Reconnect();preview.value=undefined;sn.value='' }
  catch(cause) {
    error.value=cause instanceof Error?cause.message:'原厂数据恢复失败'
    if((cause as {recoveryUncertain?:boolean})?.recoveryUncertain) beginRaw1Reconnect();else stopRaw1Reconnect()
    await refreshAuth()
  }
  finally { busy.value=false }
}
</script>
<template>
  <div class="auth-step-label">{{ t('设备初始化') }}</div>
  <h1 id="auth-title" tabindex="-1">{{ rebooting ? t('正在重新连接') : t('恢复原厂数据') }}</h1>
  <template v-if="rebooting">
    <p class="auth-description" role="status">{{ raw1ReconnectTimedOut ? t('设备尚未重新连接，请检查电源和网络连接后重试。') : t('正在等待设备完成恢复和重启。请保持连接，随后使用机身标签上的管理密码登录。') }}</p>
    <span v-if="!raw1ReconnectTimedOut" class="auth-loader" />
    <button type="button" class="auth-back" @click="beginRaw1Reconnect">{{ t('重新连接') }}</button>
  </template>
  <template v-else-if="recovery.state==='blocked'">
    <p class="auth-description" role="alert">{{ t(fhdata?'找不到匹配的 fh_data 分区，请先刷入 LG6151M 分区表':'无法安全确认原厂分区，请检查分区表和读取状态后重试。') }}</p>
    <button type="button" class="auth-back" @click="refreshAuth">{{ t('重试') }}</button>
  </template>
  <template v-else>
    <p class="auth-description">{{ t(qraw?'缺少有效的 qraw 数据。请上传这台 Air6 在线刷前保存的完整 qraw 分区备份。':fhdata?'未找到有效的出厂设置。请上传这台 LG6151M 在线刷前保存的完整 fh_data 分区备份。':'未找到有效的出厂设置。请上传这台设备在线刷前保存的完整 raw1 分区备份。') }}</p>
    <div class="raw1-upload">
      <label class="app-button app-button--secondary auth-submit raw1-file" :class="{'raw1-file--disabled':busy}">
        <span>{{ busy ? t('正在处理…') : preview ? t('重新选择备份') : t(chooseLabel) }}</span>
        <input type="file" :disabled="busy" :aria-label="t(chooseLabel)" @change="select" />
      </label>
      <p class="raw1-file-hint">{{ filename || t(qraw?'完整分区镜像 · 3 MiB · 无需压缩':fhdata?'完整分区镜像 · 160 MiB · 请先解压备份包':'完整分区镜像 · 2 MiB · 无需压缩') }}</p>
    </div>
    <form v-if="preview" @submit.prevent="restore">
      <p v-if="qraw" class="auth-description">{{ t('qraw 备份无法核对设备序列号。下方的 SN 只用于确认当前设备。') }}</p>
      <dl v-else class="raw1-identity"><div><dt>SN</dt><dd>••••••••••{{ preview.sn_suffix }}</dd></div><div><dt>{{ t('MAC 地址') }}</dt><dd>{{ preview.mac }}</dd></div></dl>
      <div class="auth-field"><label for="raw1-label-sn">{{ t('输入机身标签上的 SN') }}</label><input id="raw1-label-sn" v-model="sn" class="wifi-input" :inputmode="fhdata?'text':'numeric'" :maxlength="fhdata?64:14" autocomplete="off" :spellcheck="false" :disabled="busy" /></div>
      <label class="raw1-own"><input v-model="own" type="checkbox" :disabled="busy" /><span>{{ t(qraw?'我确认该 qraw 备份来自这台 Air6。':fhdata?'我确认此备份属于这台 LG6151M，SN 与机身标签一致。':'我确认此备份属于这台设备，SN 和 MAC 与机身标签一致。') }}</span></label>
      <p class="raw1-file-hint">{{ t('恢复完成后设备会重启，请勿断电。') }}</p>
      <button class="app-button app-button--primary auth-submit" :disabled="busy || !confirmed" type="submit">{{ busy ? t('正在恢复…') : t('恢复并重启') }}</button>
    </form>
    <p v-if="error" class="auth-error" role="alert">{{ errorText(error) }}</p>
  </template>
</template>
