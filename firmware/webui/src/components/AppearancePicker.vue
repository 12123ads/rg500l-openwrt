<script setup lang="ts">
import { t } from '../i18n'
import { useAppearance, type Appearance } from '../composables/useAppearance'
import AppPopover from './AppPopover.vue'
import AppIcon, { type IconName } from './AppIcon.vue'
const { preference, resolvedAppearance, setAppearance } = useAppearance()
const options: { value: Appearance; label: string; icon: IconName }[] = [
  { value: 'light', label: '浅色', icon: 'sun' },
  { value: 'dark', label: '深色', icon: 'moon' },
  { value: 'system', label: '跟随系统', icon: 'appearance' },
]
function select(value: Appearance, event: MouseEvent, close: (restore?: boolean) => void) {
  const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const origin = event.detail ? { x: event.clientX, y: event.clientY } : { x: bounds.left + bounds.width / 2, y: bounds.top + bounds.height / 2 }
  close(true)
  setAppearance(value, origin)
}
</script>
<template>
  <AppPopover :label="t('外观')" align="end" icon-only>
    <template #trigger><AppIcon :name="resolvedAppearance === 'dark' ? 'moon' : 'sun'" :size="20" /></template>
    <template #default="{ close }">
      <p class="popover-label">{{ t('外观') }}</p>
      <div role="group" :aria-label="t('选择外观')">
        <button v-for="option in options" :key="option.value" type="button" class="appearance-option"
          :aria-pressed="preference === option.value" @click="select(option.value, $event, close)">
          <AppIcon :name="option.icon" :size="17" /><span>{{ t(option.label) }}</span>
          <AppIcon v-if="preference === option.value" name="check" :size="13" />
        </button>
      </div>
    </template>
  </AppPopover>
</template>

