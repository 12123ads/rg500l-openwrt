<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, ref } from 'vue'
import { useUsb } from '../composables/useUsb'
import AppSwitch from './AppSwitch.vue'
import AppSelect from './AppSelect.vue'
import SettingsGroup from './SettingsGroup.vue'
import SettingsRow from './SettingsRow.vue'
import StatusCard from './StatusCard.vue'
const props = defineProps<{ boardId: string; roleSwitch: boolean }>()
const { snapshot, saving, error, devicesFresh, save } = useUsb(props.boardId)
const modes = [{ id: 'rndis', label: 'RNDIS' }, { id: 'ecm', label: 'ECM' }, { id: 'ncm', label: 'NCM' }]
const roles = [{ id: 'rc', label: 'RC 模式' }, { id: 'ep', label: 'EP 模式' }]
const networkSwitch = ref<InstanceType<typeof AppSwitch>>(), roleSelect = ref<InstanceType<typeof AppSelect>>()
const role = computed(() => props.roleSwitch ? snapshot.value?.role ?? 'none' : 'ep')
function restoreModeFocus(element: Element) {
  if (element.contains(document.activeElement)) networkSwitch.value?.$el.focus({ preventScroll: true })
}
function restoreRoleFocus(element: Element) {
  if (element.contains(document.activeElement)) roleSelect.value?.$el.querySelector('button')?.focus({ preventScroll: true })
}
function speed(value: number) {
  return value >= 1000 ? `${value / 1000} Gbps` : value > 0 ? `${value} Mbps` : '—'
}
</script>
<template>
  <SettingsGroup>
    <SettingsRow v-if="roleSwitch" :label="t('USB 角色')">
      <template #default="{ labelId }">
        <AppSelect ref="roleSelect" :model-value="snapshot?.role ?? ''" :labelledby="labelId" :options="roles"
          :disabled="!snapshot?.role_switch_available" :pending="saving || snapshot?.busy" @update:model-value="save('role', $event)" />
      </template>
    </SettingsRow>
    <Transition name="usb-mode" mode="out-in" @before-leave="restoreRoleFocus">
      <div v-if="role === 'ep'" key="ep" class="usb-mode usb-role-content">
        <div class="usb-mode__content">
          <SettingsRow label="USB ADB">
            <template #default="{ labelId }"><AppSwitch :model-value="snapshot?.adb_enabled ?? null" label="USB ADB" :labelledby="labelId"
              :pending="saving || snapshot?.busy" @update:model-value="save('adb_enabled', $event)" /></template>
          </SettingsRow>
          <SettingsRow v-if="typeof snapshot?.at_enabled === 'boolean'" label="USB AT">
            <template #default="{ labelId }"><AppSwitch :model-value="snapshot.at_enabled" label="USB AT" :labelledby="labelId"
              :pending="saving || snapshot.busy" @update:model-value="save('at_enabled', $event)" /></template>
          </SettingsRow>
          <SettingsRow :label="t('USB 网络共享')">
            <template #default="{ labelId }"><AppSwitch ref="networkSwitch" :model-value="snapshot?.tethering_enabled ?? null" :label="t('USB 网络共享')" :labelledby="labelId"
              :pending="saving || snapshot?.busy" @update:model-value="save('tethering_enabled', $event)" /></template>
          </SettingsRow>
          <Transition name="usb-mode" @before-leave="restoreModeFocus">
            <div v-if="snapshot?.tethering_enabled" class="usb-mode">
              <div class="usb-mode__content">
                <SettingsRow :label="t('共享模式')">
                  <template #default="{ labelId }"><AppSelect :model-value="snapshot.mode" :labelledby="labelId" :options="modes"
                    :pending="saving || snapshot.busy" @update:model-value="save('mode', $event)" /></template>
                </SettingsRow>
              </div>
            </div>
          </Transition>
        </div>
      </div>
    </Transition>
  </SettingsGroup>
  <Transition name="usb-mode">
      <div v-if="role === 'rc'" class="usb-mode">
        <div class="usb-mode__content">
        <StatusCard class="usb-device-card" :title="t('已连接设备')" icon="usb">
          <TransitionGroup v-if="devicesFresh && snapshot?.devices?.length" name="usb-device" tag="ul" class="usb-devices" :aria-label="t('已连接 USB 设备')">
            <li v-for="device in snapshot.devices" :key="device.id" class="usb-device">
              <div class="usb-device__identity">
                <span class="usb-device__name">{{ device.name }}</span>
                <span class="usb-device__ids">{{ device.vid.toLowerCase() }}:{{ device.pid.toLowerCase() }}</span>
              </div>
              <span class="usb-device__speed">{{ speed(device.speed_mbps) }}</span>
            </li>
          </TransitionGroup>
          <p v-else class="usb-devices-empty" role="status">{{ devicesFresh ? t('未连接设备') : '—' }}</p>
        </StatusCard>
        </div>
      </div>
  </Transition>
  <p v-if="error" class="auxiliary-error" role="alert">{{ errorText(error) }}</p>
</template>
