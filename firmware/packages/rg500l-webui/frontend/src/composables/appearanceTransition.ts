import { nextTick } from 'vue'

export type AppearanceOrigin = { x: number; y: number }
const root = document.documentElement
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const colorTokens = ['canvas', 'surface', 'surface-subtle', 'surface-hover', 'header', 'text', 'text-secondary', 'text-tertiary', 'accent', 'accent-hover', 'accent-soft', 'accent-text', 'border', 'divider', 'switch-off', 'thumb', 'disabled-bg', 'disabled-text', 'focus', 'chart-line', 'upload']
let generation = 0
let active: ViewTransition | undefined
let timer: ReturnType<typeof setTimeout> | undefined
let pending: (() => void) | undefined
let colorsRegistered = false

function clearVisuals() {
  clearTimeout(timer)
  timer = undefined
  active?.skipTransition()
  active = undefined
  delete root.dataset.appearanceTransition
  delete root.dataset.appearanceUntyped
  for (const name of ['x', 'y', 'radius', 'feather']) root.style.removeProperty(`--appearance-${name}`)
}

// Visibility/viewport changes finish the latest choice, never leave a snapshot
// covering an interactive page. A superseding choice instead discards old work.
export function finishAppearanceTransition() {
  pending?.()
  pending = undefined
  generation++
  clearVisuals()
  window.dispatchEvent(new Event('39wrt-appearance-settled'))
}

function registerColors() {
  if (colorsRegistered || typeof CSS.registerProperty !== 'function') return
  colorsRegistered = true
  const style = getComputedStyle(root)
  for (const token of colorTokens) {
    const name = `--${token}`
    try { CSS.registerProperty({ name, syntax: '<color>', inherits: true, initialValue: style.getPropertyValue(name).trim() }) }
    catch { /* Existing registrations or older engines still keep CSS usable. */ }
  }
}

function fade(id: number, update: () => void) {
  registerColors()
  if (typeof CSS.registerProperty !== 'function') root.dataset.appearanceUntyped = ''
  root.dataset.appearanceTransition = 'fade'
  // Establish the old computed colors before changing inherited tokens.
  void root.offsetWidth
  update()
  timer = setTimeout(() => { if (id === generation) finishAppearanceTransition() }, 460)
}

export async function transitionAppearance(theme: 'light' | 'dark', apply: () => void, origin?: AppearanceOrigin) {
  const id = ++generation
  clearVisuals()
  let applied = false
  const update = () => {
    if (id !== generation || applied) return
    applied = true
    apply()
  }
  pending = update
  if (root.dataset.theme === theme || document.hidden || reducedMotion.matches) {
    update()
    pending = undefined
    window.dispatchEvent(new Event('39wrt-appearance-settled'))
    return
  }
  if (typeof document.startViewTransition !== 'function') { fade(id, update); return }

  const width = root.clientWidth, height = window.innerHeight
  const x = Math.max(0, Math.min(width, Number.isFinite(origin?.x) ? origin!.x : width / 2))
  const y = Math.max(0, Math.min(height, Number.isFinite(origin?.y) ? origin!.y : height / 2))
  const feather = Math.min(100, Math.max(48, width * .055))
  const radius = Math.hypot(Math.max(x, width - x), Math.max(y, height - y)) + feather
  for (const [name, value] of Object.entries({ x, y, radius, feather })) root.style.setProperty(`--appearance-${name}`, `${value}px`)
  root.dataset.appearanceTransition = typeof CSS.registerProperty === 'function' ? 'reveal' : 'circle'
  // Close the picker before capture. Change the theme and canvas palette only
  // inside the snapshot callback, after the old page has been captured.
  await nextTick()
  if (id !== generation) return
  let view: ViewTransition
  try {
    view = document.startViewTransition(async () => { update(); await nextTick() })
  } catch { if (id === generation) fade(id, update); return }
  active = view
  // Observe both promises: hidden tabs or rapid choices can skip a transition
  // without making the chosen theme fail or leaving an unhandled rejection.
  const finished = view.finished.catch(() => undefined)
  await view.ready.catch(() => undefined)
  await finished
  if (id === generation) {
    update()
    pending = undefined
    clearVisuals()
    window.dispatchEvent(new Event('39wrt-appearance-settled'))
  }
}
