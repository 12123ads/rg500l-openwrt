<script setup lang="ts">
import { t, errorText } from '../i18n'
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { useWifi, refreshWifi } from '../composables/useWifi'
import { useDeviceCapabilities } from '../composables/useDeviceCapabilities'
import { useAuxiliaryButton } from '../composables/useAuxiliaryButton'
import AppIcon from '../components/AppIcon.vue'
import AppSelect from '../components/AppSelect.vue'
import SettingsRow from '../components/SettingsRow.vue'
import SettingsGroup from '../components/SettingsGroup.vue'
const { auxiliary, status } = useDeviceCapabilities()
const { snapshot, saving, error, save } = useAuxiliaryButton()
const { index } = useWifi()
const blocked = computed(() => auxiliary.value?.wifi_mode_blacklist?.[index.value?.mode || ''] || [])
const actions = computed(() => auxiliary.value?.actions.filter(action => !blocked.value.includes(action.id)) || [])
function options(gesture: string) {
  const selected = snapshot.value?.bindings[gesture]
  if (!selected || !blocked.value.includes(selected)) return actions.value
  const action = auxiliary.value?.actions.find(a => a.id === selected)
  return [{ id: selected, label: t('{action}（当前模式停用）', { action: t(action?.label || selected) }), disabled: true }, ...actions.value]
}
let modeTimer: ReturnType<typeof setInterval> | undefined
onMounted(() => {
  void refreshWifi(true)
  // Only the light index is refreshed; no per-band configuration enumeration.
  modeTimer = setInterval(() => { if (!document.hidden) void refreshWifi(true) }, 10000)
})
onBeforeUnmount(() => { clearInterval(modeTimer) })
watch(() => snapshot.value?.last_action, (action, previous) => {
  if (action?.action.startsWith('wifi.') && action.status === 'applied' &&
      (previous?.status !== 'applied' || previous.started_ms !== action.started_ms)) void refreshWifi(true)
})
const showFan = computed(() => Object.values(snapshot.value?.bindings ?? {}).includes('fan.cycle'))
const pro1 = computed(() => snapshot.value?.board_id === 'fiberhome,lg6851f')
const fan = computed(() => {
  const value = snapshot.value?.fan
  if (!pro1.value || !value || ![1, 2].includes(value.enable) ||
      !Number.isInteger(value.pwm) || value.pwm < 0 || value.pwm > 255) return null
  const step = auxiliary.value?.fan_cycle?.find(item => value.enable === 2
    ? item.id === 'auto'
    : item.duty_percent !== null && Math.round(item.duty_percent * 255 / 100) === value.pwm)
  return { id: step?.id, stopped: value.pwm === 0 }
})
</script>
<template>
  <div class="settings-page auxiliary-page">
    <template v-if="auxiliary">
      <SettingsGroup>
        <SettingsRow v-for="gesture in auxiliary.gestures" :key="gesture.id" :label="gesture.label">
          <template #default="{ labelId }"><AppSelect :model-value="snapshot?.bindings[gesture.id] ?? ''" :labelledby="labelId" :options="options(gesture.id)"
            :disabled="!snapshot || !auxiliary.runtime_enabled" :pending="saving" @update:model-value="save(gesture.id, $event)" /></template>
        </SettingsRow>
      </SettingsGroup>
      <Transition name="popover">
        <section v-if="showFan" class="fan-cycle" :aria-label="t('风扇循环顺序')">
          <div v-for="(mode, level) in auxiliary.fan_cycle" :key="mode.id" class="fan-cycle__step"
               :aria-current="fan?.id === mode.id ? 'step' : undefined">
            <span>{{ t(mode.label) }}</span>
            <span v-if="pro1 && level" class="fan-cycle__bars" aria-hidden="true">
              <i v-for="bar in 3" :key="bar" :class="{ filled: bar <= level }" />
            </span>
            <span v-else-if="pro1 && fan?.id === 'auto' && fan.stopped" class="fan-cycle__off">{{ t('已关闭') }}</span>
            <strong v-else-if="!pro1 && mode.duty_percent !== null">{{ mode.duty_percent }}<small>%</small></strong>
            <AppIcon v-else name="upgrade" :size="20" />
          </div>
          <span class="fan-cycle__return">
            <AppIcon name="upgrade" :size="14" />
            {{ pro1 ? t('三档后恢复自动，低温时立即停转') : t('循环') }}
          </span>
          <span v-if="pro1 && snapshot?.last_action?.action === 'fan.cycle' && snapshot.last_action.status === 'failed'"
                class="fan-cycle__error auxiliary-error" role="alert">{{ t('风扇切换失败') }}</span>
        </section>
      </Transition>
      <p v-if="error" class="auxiliary-error" role="alert">{{ errorText(error) }}</p>
    </template>
    <div v-else class="auxiliary-unavailable" role="status">{{ status === 'loading' ? t('正在读取设备信息…') : status === 'unavailable' ? t('暂时无法读取设备信息') : t('暂不可用') }}</div>
  </div>
</template>
