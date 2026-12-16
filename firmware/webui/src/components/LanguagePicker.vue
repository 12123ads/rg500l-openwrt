<script setup lang="ts">
import { languagePreference, setLanguage, t } from '../i18n'
import type { LanguagePreference } from '../i18n/locale'
import AppPopover from './AppPopover.vue'
import AppIcon from './AppIcon.vue'
const options: { id: LanguagePreference; label: string; lang?: string }[] = [
  { id: 'auto', label: '跟随浏览器' },
  { id: 'zh-CN', label: '简体中文', lang: 'zh-CN' },
  { id: 'ja', label: '日本語', lang: 'ja' },
  { id: 'en', label: 'English', lang: 'en' },
]
function choose(value: LanguagePreference, close: (restore?: boolean) => void) {
  close(true)
  setLanguage(value)
}
</script>
<template>
  <AppPopover :label="t('语言')" align="end" icon-only>
    <template #trigger><AppIcon name="language" :size="20" /></template>
    <template #default="{ close }">
      <p class="popover-label">{{ t('语言') }}</p>
      <div role="group" :aria-label="t('选择语言')">
        <button v-for="option in options" :key="option.id" type="button" class="appearance-option language-option"
          :lang="option.lang" :aria-pressed="languagePreference === option.id" @click="choose(option.id, close)">
          <span>{{ option.id === 'auto' ? t(option.label) : option.label }}</span>
          <AppIcon v-if="languagePreference === option.id" name="check" :size="13" />
        </button>
      </div>
    </template>
  </AppPopover>
</template>
