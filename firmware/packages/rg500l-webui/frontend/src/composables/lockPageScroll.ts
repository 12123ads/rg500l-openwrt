// Keep the document in place on touch browsers as well as desktop. Each modal
// releases only its own lock; closing a nested modal cannot unlock its parent.
const locks: Array<{ root: HTMLElement }> = []
let restore: (() => void) | undefined
export function lockPageScroll(root: HTMLElement) {
  const entry = { root }
  if (!locks.length) {
    const body = document.body, html = document.documentElement
    const x = window.scrollX, y = window.scrollY
    const properties = ['position', 'top', 'left', 'width', 'overflow', 'padding-right']
    const saved = properties.map(name => [name, body.style.getPropertyValue(name), body.style.getPropertyPriority(name)])
    const overscroll = html.style.overscrollBehavior, overflow = html.style.overflow
    const gutter = Math.max(0, window.innerWidth - html.clientWidth)
    const padding = parseFloat(getComputedStyle(body).paddingRight) || 0
    Object.assign(body.style, { position: 'fixed', top: `${-y}px`, left: `${-x}px`, width: '100%', overflow: 'hidden', paddingRight: `${padding + gutter}px` })
    html.style.overflow = 'hidden'; html.style.overscrollBehavior = 'none'
    // Contain edge gestures as well as gestures over the backdrop. The list
    // itself still uses the browser's native scrolling and momentum.
    function canScroll(target: EventTarget | null, delta: number) {
      const modal = locks.at(-1)?.root
      let el = target instanceof Element ? target : null
      if (!modal || !el || !modal.contains(el)) return false
      while (el) {
        const css = getComputedStyle(el)
        if (/(auto|scroll)/.test(css.overflowY) && el.scrollHeight > el.clientHeight + 1 && (delta < 0 ? el.scrollTop > 0 : el.scrollTop + el.clientHeight < el.scrollHeight - 1)) return true
        if (el === modal) break
        el = el.parentElement
      }
      return false
    }
    const wheel = (event: WheelEvent) => { if (!event.ctrlKey && !canScroll(event.target, event.deltaY)) event.preventDefault() }
    let touchY = 0
    const touchStart = (event: TouchEvent) => { touchY = event.touches[0]?.clientY || 0 }
    const touchMove = (event: TouchEvent) => {
      if (event.touches.length !== 1) return
      const next = event.touches[0].clientY, delta = touchY - next; touchY = next
      if (!canScroll(event.target, delta)) event.preventDefault()
    }
    document.addEventListener('wheel', wheel, { passive: false, capture: true })
    document.addEventListener('touchstart', touchStart, { passive: true, capture: true })
    document.addEventListener('touchmove', touchMove, { passive: false, capture: true })
    restore = () => {
      document.removeEventListener('wheel', wheel, true)
      document.removeEventListener('touchstart', touchStart, true)
      document.removeEventListener('touchmove', touchMove, true)
      for (const [name, value, priority] of saved) body.style.setProperty(name, value, priority)
      html.style.overflow = overflow; html.style.overscrollBehavior = overscroll
      const behavior = html.style.scrollBehavior
      html.style.scrollBehavior = 'auto'; window.scrollTo(x, y); html.style.scrollBehavior = behavior
    }
  }
  locks.push(entry)
  let released = false
  return () => {
    if (released) return
    released = true; locks.splice(locks.indexOf(entry), 1)
    if (!locks.length) { restore?.(); restore = undefined }
  }
}
