import { ref } from 'vue'
import type { Router } from 'vue-router'
import { hasWifiDrafts } from './wifiDrafts'

export const navigationIssue = ref<{ message: string; target: string; canReload: boolean }>()
export const retryingNavigation = ref(false)
function reopen(target: string) {
  const url = new URL(window.location.href)
  url.hash = '#' + target
  window.history.replaceState(window.history.state, '', url)
  window.location.reload()
}
export async function retryNavigation() {
  const issue = navigationIssue.value
  if (!issue || hasWifiDrafts() || retryingNavigation.value) return
  retryingNavigation.value = true
  const abort = new AbortController(), timeout = setTimeout(() => abort.abort(), 5000)
  try {
    // WebKit can retain an HTTP 404 for a module across a document reload.
    // Refresh the already requested assets before reopening the destination.
    const urls = new Set(Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="modulepreload"],link[rel="preload"][as="script"],link[rel="stylesheet"]'))
      .map(link => link.href).filter(url => new URL(url).origin === location.origin))
    await Promise.all(Array.from(urls, async url => {
      const response = await fetch(url, { cache: 'reload', signal: abort.signal })
      if (!response.ok) throw new Error('Asset still unavailable')
      await response.arrayBuffer()
    }))
    if (navigationIssue.value === issue && !hasWifiDrafts()) reopen(issue.target)
  } catch {
    if (navigationIssue.value === issue) issue.message = '页面加载失败'
  } finally { clearTimeout(timeout); retryingNavigation.value = false }
}
export function installNavigationRecovery(router: Router) {
  const importErrors = new WeakSet<object>()
  let navigation = 0
  window.addEventListener('vite:preloadError', event => {
    const payload = (event as Event & { payload?: object }).payload
    if (payload && typeof payload === 'object') importErrors.add(payload)
  })
  router.beforeEach(() => { navigation++; navigationIssue.value = undefined })
  router.onError(async (error, to) => {
    const attempt = navigation
    const isImportError = importErrors.has(error) || /dynamically imported module|Importing a module script|Loading chunk|preload CSS/i.test(error.message)
    if (isImportError && !hasWifiDrafts()) {
      const abort = new AbortController(), timeout = setTimeout(() => abort.abort(), 4000)
      try {
        const current = document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src
        const response = await fetch(new URL('./', document.baseURI), { cache: 'no-store', signal: abort.signal })
        if (response.ok) {
          const html = new DOMParser().parseFromString(await response.text(), 'text/html')
          const src = html.querySelector<HTMLScriptElement>('script[type="module"][src]')?.getAttribute('src')
          const next = src && new URL(src, response.url).href
          if (current && next && next !== current && new URL(next).origin === location.origin && navigation === attempt && !hasWifiDrafts()) {
            // At most one automatic reopen per version pair, even if a rollout is broken.
            const key = '39wrt-navigation-recovery', pair = current + '\n' + next
            if (sessionStorage.getItem(key) !== pair) {
              sessionStorage.setItem(key, pair)
              reopen(to.fullPath)
              return
            }
          }
        }
      } catch { /* Keep the current page interactive during a connection failure. */ }
      finally { clearTimeout(timeout) }
    }
    if (navigation !== attempt) return
    navigationIssue.value = {
      message: hasWifiDrafts() ? '请先应用或撤销 Wi-Fi 修改' : '页面加载失败',
      target: to.fullPath, canReload: !hasWifiDrafts(),
    }
  })
}
