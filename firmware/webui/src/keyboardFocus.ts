// Browser :focus-visible heuristics differ: Chromium can enable it on Shift
// alone, while mobile WebKit can omit it after a scripted focus transfer.
// Only navigation/activation keys change modality; pointer focus stays quiet.
export function installKeyboardFocus() {
  const root = document.documentElement
  root.dataset.inputModality = 'keyboard'
  const keys = new Set(['Tab', 'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End', 'PageUp', 'PageDown', 'Enter', ' ', 'Escape', 'ContextMenu'])
  function keyboard(event: KeyboardEvent) {
    // Safari's Option+Tab navigates every control when plain Tab skips buttons.
    if (!event.isComposing && !event.metaKey && !event.ctrlKey && (!event.altKey || event.key === 'Tab') &&
      (keys.has(event.key) || (event.key === 'F10' && event.shiftKey))) root.dataset.inputModality = 'keyboard'
  }
  function pointer() { root.dataset.inputModality = 'pointer' }
  document.addEventListener('keydown', keyboard, true)
  document.addEventListener('pointerdown', pointer, true)
  return () => {
    document.removeEventListener('keydown', keyboard, true)
    document.removeEventListener('pointerdown', pointer, true)
    delete root.dataset.inputModality
  }
}
