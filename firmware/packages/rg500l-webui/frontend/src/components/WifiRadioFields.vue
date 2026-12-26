<script setup lang="ts">
import { t } from '../i18n'
import { computed } from 'vue'
import AppSelect from './AppSelect.vue'
import AppSwitch from './AppSwitch.vue'
import SettingsRow from './SettingsRow.vue'
import type { WifiConfig } from '../composables/useWifi'
const props = defineProps<{ config: WifiConfig; disabled: boolean; powerOnly?: boolean }>()
const power = computed({ get: () => props.config.txpower == null ? 'auto' : String(props.config.txpower), set: value => { props.config.txpower = value === 'auto' ? null : Number(value) } })
const powers = computed(() => {
  if (props.config.powers) {
    const selected = props.config.txpower
    const values = new Set([...props.config.powers, ...(selected == null ? [] : [selected])])
    return [{ id: 'auto', label: '自动' }, ...[...values].sort((a,b) => a-b).map(v => ({ id: String(v), label: v + ' dBm' }))]
  }
  if (props.config.observed) {
    const dbm = props.config.txpower
    return dbm == null ? [] : [{ id: String(dbm), label: dbm + ' dBm' }]
  }
  const options = [{ id: '25', label: '低（25%）' }, { id: '50', label: '中（50%）' }, { id: '75', label: '高（75%）' }, { id: '100', label: '最大（100%）' }]
  if (!options.some(v => v.id === power.value)) options.unshift({ id: power.value, label: t('当前（{value}%）', { value: power.value }) })
  return options
})
const channels = computed(() => {
  const options = [{ id: 'auto', label: '自动' }, ...props.config.channels.map(c => ({ id: String(c.channel), label: String(c.channel) + (c.dfs ? ' · DFS' : '') }))]
  if (!options.some(o => o.id === props.config.channel)) options.push({ id: props.config.channel, label: props.config.channel })
  return options
})
</script>
<template>
  <SettingsRow v-if="!powerOnly" label="Wi-Fi"><template #default="{ labelId }"><AppSwitch v-model="config.enabled" label="Wi-Fi" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
  <SettingsRow :label="t('发射功率')"><template #default="{ labelId }"><AppSelect v-model="power" :options="powers" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
  <SettingsRow v-if="!powerOnly" :label="t('信道')"><template #default="{ labelId }"><AppSelect v-model="config.channel" :options="channels" :labelledby="labelId" :disabled="disabled" /></template></SettingsRow>
</template>
