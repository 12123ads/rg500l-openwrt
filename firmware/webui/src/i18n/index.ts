import { computed, ref, watch } from 'vue'
import { messages } from './messages'
import { isPreference, languageStorageKey, negotiateLanguage, type LanguagePreference } from './locale'

function savedPreference(): LanguagePreference {
  try {
    const saved = localStorage.getItem(languageStorageKey)
    if (isPreference(saved)) return saved
  } catch { /* Language selection also works when browser storage is blocked. */ }
  return 'auto'
}
function browserLanguages() {
  return typeof navigator === 'undefined' ? [] : navigator.languages?.length ? [...navigator.languages] : [navigator.language]
}
const browser = ref(browserLanguages())
export const languagePreference = ref<LanguagePreference>(savedPreference())
export const locale = computed(() => languagePreference.value === 'auto' ? negotiateLanguage(browser.value) : languagePreference.value)

export function t(source: string): string {
  const language = locale.value
  return language === 'zh-CN' ? source : messages[source]?.[language] ?? source
}

export function setLanguage(value: LanguagePreference) {
  if (!isPreference(value)) return
  languagePreference.value = value
  try {
    if (value === 'auto') localStorage.removeItem(languageStorageKey)
    else localStorage.setItem(languageStorageKey, value)
  } catch { /* Keep the current in-memory preference. */ }
}

let installed = false
export function installLanguage() {
  if (installed) return
  installed = true
  watch(locale, value => { document.documentElement.lang = value }, { immediate: true, flush: 'sync' })
  window.addEventListener('languagechange', () => { browser.value = browserLanguages() })
  window.addEventListener('storage', event => {
    if (event.key === languageStorageKey || event.key === null) languagePreference.value = savedPreference()
  })
}

