export const locales = ['zh-CN', 'ja', 'en'] as const
export type Locale = typeof locales[number]
export type LanguagePreference = Locale | 'auto'
export const languageStorageKey = 'rg500l-language'

export function isPreference(value: unknown): value is LanguagePreference {
  return value === 'auto' || locales.includes(value as Locale)
}

export function negotiateLanguage(languages: readonly string[]): Locale {
  for (const language of languages) {
    try {
      const base = new Intl.Locale(language).language
      if (base === 'zh') return 'zh-CN'
      if (base === 'ja' || base === 'en') return base
    } catch { /* Ignore malformed browser or stored language tags. */ }
  }
  return 'en'
}
