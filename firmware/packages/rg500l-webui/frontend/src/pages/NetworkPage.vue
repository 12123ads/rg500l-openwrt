<script setup lang="ts">
import CellularAdvanced from '../components/CellularAdvanced.vue'
import { errorText } from '../i18n'
import SettingsGroup from '../components/SettingsGroup.vue'
import SettingsRow from '../components/SettingsRow.vue'
import AppSelect from '../components/AppSelect.vue'
import AppSwitch from '../components/AppSwitch.vue'
import { computed } from 'vue'
import { useDeviceCapabilities } from '../composables/useDeviceCapabilities'
import { antennaModes, pro1AntennaModes, controlItems, useCellularControls } from '../composables/useCellularControls'
const { cellularAntenna, pro1Antenna } = useDeviceCapabilities()
const groups = computed(() => [controlItems.slice(0, 4), controlItems.slice(4).filter(
  item => item.key !== 'antenna_mode' || cellularAntenna.value,
)])
const antennas = computed(() => [...(pro1Antenna.value ? pro1AntennaModes : antennaModes)])
const { states, connected, storageOK, busy, sending, change, changeMode, changeAntenna, antennaDetail, available, failureMessage } = useCellularControls()
const modes = [{ id: 'auto', label: '自动' }, { id: 'only_4g', label: '仅 4G' }, { id: 'only_5g', label: '仅 5G' }]
</script>
<template>
  <div class="settings-page page-stack">
    <SettingsGroup v-for="(group, index) in groups" :key="index">
      <SettingsRow v-for="{ key, label } in group" :key="key" :label="key === 'antenna_mode' && pro1Antenna ? '天线选择' : label">
        <template #default="{ labelId }">
          <AppSelect v-if="key === 'network_mode'" class="network-mode-select"
            :model-value="typeof states[key].value === 'string' ? String(states[key].value) : ''"
            :options="modes" :labelledby="labelId" :pending="sending === key || states[key].pending"
            :disabled="!connected || !storageOK || busy || !available(key)" @update:model-value="changeMode" />
          <div v-else-if="key === 'antenna_mode'" class="antenna-picker">
            <AppSelect class="network-mode-select" :model-value="String(states[key].value ?? '')"
              :options="antennas" :labelledby="labelId" :pending="sending === key || states[key].pending"
              :disabled="!connected || !storageOK || busy || !available(key)" @update:model-value="changeAntenna" />
            <span v-if="antennaDetail" role="status">{{ antennaDetail }}</span>
          </div>
          <AppSwitch v-else :model-value="states[key].value === null ? null : states[key].value === 1"
            :label="label" :labelledby="labelId"
            :pending="sending === key || states[key].pending" :disabled="!connected || !storageOK || busy || !available(key)"
            @update:model-value="change(key, $event)" />
        </template>
      </SettingsRow>
    </SettingsGroup>
    <CellularAdvanced />
    <div v-if="failureMessage" class="control-error" role="alert">{{ errorText(failureMessage) }}</div>
  </div>
</template>

