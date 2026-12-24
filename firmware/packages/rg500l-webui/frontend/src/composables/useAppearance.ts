import { syncBrowserColors } from './designTokens'
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { transitionAppearance, finishAppearanceTransition, type AppearanceOrigin } from './appearanceTransition'
export type Appearance = 'system' | 'light' | 'dark'
const storageKey = '39wrt-fwa-appearance'
const preference = ref<Appearance>('system')
const systemDark = ref(false)
const media = window.matchMedia('(prefers-color-scheme: dark)')
const motion = window.matchMedia('(prefers-reduced-motion: reduce)')
export const resolvedAppearance = computed(() => preference.value === 'system' ? (systemDark.value ? 'dark' : 'light') : preference.value)
let requested: Appearance = 'system'

function valid(value: unknown): value is Appearance { return value === 'system' || value === 'light' || value === 'dark' }
function paint(value: Appearance, dark: boolean) {
  preference.value = value
  systemDark.value = dark
  document.documentElement.dataset.theme = resolvedAppearance.value
  syncBrowserColors()
}
function change(value: Appearance, origin?: AppearanceOrigin) {
  requested = value
  const dark = media.matches
  const theme = value === 'system' ? (dark ? 'dark' : 'light') : value
  void transitionAppearance(theme, () => paint(value, dark), origin)
}
export function setAppearance(value: Appearance, origin?: AppearanceOrigin) {
  if (!valid(value)) return
  try { localStorage.setItem(storageKey, value) } catch { /* Browsing without storage remains usable. */ }
  change(value, origin)
}
export function useAppearance() {
  return { preference, resolvedAppearance, setAppearance }
}
export function installAppearance() {
  try {
    const stored = localStorage.getItem(storageKey)
    if (valid(stored)) requested = stored
  } catch { /* Appearance defaults to the system preference. */ }
  // Initial paint has no transition. The head also sets this before CSS/JS load.
  paint(requested, media.matches)
  const onChange = () => { if (requested === 'system') change('system') }
  const onStorage = (event: StorageEvent) => {
    if (event.key === storageKey && (event.newValue === null || valid(event.newValue))) change(event.newValue || 'system')
  }
  const onVisibility = () => { if (document.hidden) finishAppearanceTransition() }
  const onMotion = () => { if (motion.matches) finishAppearanceTransition() }
  const tokens = new MutationObserver(syncBrowserColors)
  onMounted(() => {
    tokens.observe(document.documentElement, { attributes: true, attributeFilter: ['style', 'class'] })
    media.addEventListener('change', onChange)
    motion.addEventListener('change', onMotion)
    window.addEventListener('storage', onStorage)
    window.addEventListener('resize', finishAppearanceTransition)
    document.addEventListener('visibilitychange', onVisibility)
  })
  onUnmounted(() => {
    tokens.disconnect()
    media.removeEventListener('change', onChange)
    motion.removeEventListener('change', onMotion)
    window.removeEventListener('storage', onStorage)
    window.removeEventListener('resize', finishAppearanceTransition)
    document.removeEventListener('visibilitychange', onVisibility)
    finishAppearanceTransition()
  })
}

