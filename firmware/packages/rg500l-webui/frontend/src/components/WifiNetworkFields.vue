<script setup lang="ts">
import { t } from '../i18n'
import { computed } from 'vue'
import AppSelect from './AppSelect.vue'
import AppSwitch from './AppSwitch.vue'
import InfoHint from './InfoHint.vue'
import SettingsRow from './SettingsRow.vue'
import WifiPasswordField from './WifiPasswordField.vue'
import { readWifiPassword, type WifiConfig } from '../composables/useWifi'
const props = defineProps<{ config: WifiConfig; ssidState: { valid: boolean; hint: string }; revision: string; encryptions: string[]; disabled: boolean; linked?: boolean; invalidKey?: boolean }>()
const emit = defineEmits<{ compatibility: [enabled: boolean] }>()
const labels: Record<string, string> = { none: 'Open', owe: 'OWE', psk2: 'WPA2-PSK', 'psk-mixed': 'WPA/WPA2-PSK', sae: 'WPA3-PSK', 'sae-mixed': 'WPA2/WPA3-PSK' }
const options = computed(() => (props.config.observed ? [props.config.encryption].filter(Boolean) : [...new Set([...props.encryptions, props.config.encryption].filter(Boolean))]).map(id => ({ id, label: labels[id] || id })))
const needsPassword = computed(() => !!props.config.encryption && !['none', 'owe'].includes(props.config.encryption) && (!props.config.encryptions || ['psk2', 'psk-mixed', 'sae', 'sae-mixed'].includes(props.config.encryption)))
</script>
<template>
  <SettingsRow :label="t('SSID 名称')">
    <template #default="{ labelId }">
      <div class="wifi-ssid">
        <input v-model="config.ssid" class="wifi-input" :aria-labelledby="labelId" :aria-describedby="labelId + '-bytes'"
          :aria-invalid="!ssidState.valid" :disabled="disabled" autocomplete="off" autocapitalize="off" autocorrect="off" spellcheck="false" />
        <span :id="labelId + '-bytes'" class="wifi-ssid__hint" :class="{ 'is-invalid': !ssidState.valid }" aria-live="polite">{{ ssidState.hint }}</span>
      </div>
    </template>
  </SettingsRow>
  <SettingsRow v-if="!linked" :label="t('SSID 广播')"><template #default="{ labelId }"><AppSwitch v-model="config.broadcast" :label="t('SSID 广播')" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
  <SettingsRow v-if="!linked && config.band === '2g' && config.compatibility !== undefined" :label="t('兼容网络')">
    <template #default="{ labelId }">
      <div class="wifi-compatibility">
        <InfoHint speech :id="labelId + '-hint'" :label="t('兼容网络说明')"
          :text="t('老旧设备或物联网设备无法连接时，请开启此开关。2.4 GHz 将停用 Wi-Fi 7，改用 802.11b/g/n，速率可能降低。')" />
        <AppSwitch :model-value="config.compatibility" :label="t('兼容网络')" :labelledby="labelId"
          :disabled="disabled" @update:model-value="emit('compatibility', $event)" />
      </div>
    </template>
  </SettingsRow>
  <SettingsRow :label="t('加密方式')"><template #default="{ labelId }"><AppSelect v-model="config.encryption" :options="options" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
  <Transition name="wifi-reveal"><div v-if="needsPassword" class="wifi-reveal"><div class="wifi-reveal__inner">
    <SettingsRow :label="t('Wi-Fi 密码')"><template #default="{ labelId }">
      <div class="wifi-key">
        <WifiPasswordField :invalid="invalidKey" :describedby="invalidKey ? labelId + '-key' : undefined" :key="config.interface + ':' + config.encryption" v-model="config.password" :labelledby="labelId"
          :placeholder="config.observed ? '—' : config.has_password ? t('已设置') : t('8–63 字节')" :disabled="disabled" :context="config"
          :saved-password="config.has_password ? () => readWifiPassword(config.interface, revision) : undefined" />
        <span v-if="invalidKey" :id="labelId + '-key'" class="wifi-key__hint is-invalid" role="status">{{ t('密码需为 8–63 字节；WPA2 也支持 64 位十六进制密钥') }}</span>
      </div>
    </template></SettingsRow>
  </div></div></Transition>
  <SettingsRow v-if="!linked" :label="t('AP 隔离')"><template #default="{ labelId }"><AppSwitch v-model="config.isolation" :label="t('AP 隔离')" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
</template>

<style scoped>
.wifi-compatibility { display: inline-flex; align-items: center; gap: .25rem; }
.wifi-ssid, .wifi-key { width: 100%; min-width: 0; }
.wifi-ssid__hint, .wifi-key__hint { display: block; margin-top: .35rem; text-align: end; color: var(--text-secondary); font-size: var(--font-sm); font-variant-numeric: tabular-nums; line-height: 1.4; }
.wifi-ssid__hint.is-invalid, .wifi-key__hint.is-invalid { color: var(--danger-text); }
.wifi-ssid .wifi-input[aria-invalid='true'] { border-color: var(--danger-text); }
</style>
