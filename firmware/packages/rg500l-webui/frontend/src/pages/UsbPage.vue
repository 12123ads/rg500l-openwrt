<script setup lang="ts">
import { t } from '../i18n'
import { useDeviceCapabilities } from '../composables/useDeviceCapabilities'
import UsbSettings from '../components/UsbSettings.vue'
const { usb, status } = useDeviceCapabilities()
</script>
<template>
  <div class="settings-page usb-page">
    <UsbSettings v-if="usb" :key="usb.boardId" :board-id="usb.boardId" :role-switch="usb.roleSwitch" />
    <div v-else class="auxiliary-unavailable" role="status">{{ status === 'loading' ? t('正在读取设备信息…') : status === 'unavailable' ? t('暂时无法读取设备信息') : t('暂不可用') }}</div>
  </div>
</template>
