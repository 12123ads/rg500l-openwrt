import { computed, ref, watch } from 'vue'
import { messages } from './messages'
import { apStatusMessages } from './apStatus'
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

// Source phrases are stable message IDs. Translate only application-owned UI
// labels at their presentation boundary, never SMS text, SSIDs or device data.
export function t(source: unknown, values: Record<string, string | number> = {}): string {
  const key = source == null ? '' : String(source)
  const message = messages[key] ?? apStatusMessages[key]
  const text = locale.value === 'zh-CN' ? key : message?.[locale.value] ?? key
  return text.replace(/\{(\w+)\}/g, (token, name: string) => Object.hasOwn(values, name) ? String(values[name]) : token)
}

// These API errors append an interface, field or key type. Keep the raw detail
// intact, and localize only the known application-owned prefix.
export function errorText(source: unknown): string {
  const text = source == null ? '' : String(source)
  for (const prefix of ['数值超出允许范围：', '网络接口不存在：', '设备的 SSH 服务不支持此公钥类型：']) {
    if (text.startsWith(prefix)) return t(prefix) + text.slice(prefix.length)
  }
  return t(text)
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

export function formatDate(value: number, options: Intl.DateTimeFormatOptions = {}) {
  return new Intl.DateTimeFormat(locale.value, options).format(new Date(value))
}
