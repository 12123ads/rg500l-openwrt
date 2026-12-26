import { ref } from 'vue'
import type { Router } from 'vue-router'
import { hasWifiDrafts } from './wifiDrafts'

interface NavigationIssue {
  checking: boolean
  retry?: () => void
  otherTab?: string
}

export const navigationIssue = ref<NavigationIssue>()
const pendingReopen = 'rg500l-webui-pending-reopen'
const readOnlyPages: Record<string, true> = { overview: true, metrics: true, about: true, signaling: true }

function canReplaceDocument(router: Router) {
  const name = router.currentRoute.value.name
  // An unresolved first navigation can already show the login form.
  return (name == null || readOnlyPages[String(name)] === true) && !hasWifiDrafts() &&
    !document.querySelector('form, input:not([type="hidden"]), textarea, select, [contenteditable="true"]')
}

async function latestEntry(signal: AbortSignal) {
  const response = await fetch(location.href.split('#')[0], { cache: 'no-store', mode: 'same-origin', signal })
  if (!response.ok) return
  const html = new DOMParser().parseFromString(await response.text(), 'text/html')
  const src = html.querySelector('script[type="module"][src]')?.getAttribute('src')
  if (!src) return
  const entry = new URL(src, response.url)
  if (entry.origin === location.origin && /^\/rg500l-webui\/assets\/index-[\w-]+\.js$/.test(entry.pathname)) return entry.href
}

async function available(url: string, signal: AbortSignal, refresh: boolean) {
  const response = await fetch(url, { method: refresh ? 'GET' : 'HEAD', mode: 'same-origin', cache: refresh ? 'reload' : 'no-store', signal })
  const type = response.headers.get('content-type') || ''
  if (!response.ok || !(url.endsWith('.css') ? /text\/css/i : /javascript|ecmascript/i).test(type)) return false
  // Finish a same-version repair so WebKit can replace its cached failed request.
  if (refresh) await response.arrayBuffer()
  return true
}

export function installNavigationRecovery(router: Router) {
  const importErrors = new WeakSet<object>()
  window.addEventListener('vite:preloadError', event => {
    const payload = (event as Event & { payload?: object }).payload
    if (payload && typeof payload === 'object') importErrors.add(payload)
  })
  router.beforeEach(() => { navigationIssue.value = undefined })
  router.afterEach((_to, _from, failure) => {
    if (!failure) {
      try { sessionStorage.removeItem(pendingReopen) } catch { /* Storage is optional. */ }
    }
  })
  router.onError((error, to) => {
    const isImportError = importErrors.has(error) || /dynamically imported module|Importing a module script|Loading chunk|preload CSS/i.test(error.message)
    navigationIssue.value = { checking: false, retry: isImportError ? () => { void recover(true) } : undefined }
    const issue = navigationIssue.value
    if (isImportError) void recover(false)

    async function recover(manual: boolean) {
      if (issue.checking || navigationIssue.value !== issue) return
      issue.checking = true
      const abort = new AbortController(), timeout = setTimeout(() => abort.abort(), 5000)
      try {
        const current = document.querySelector<HTMLScriptElement>('script[type="module"][src]')?.src
        const next = await latestEntry(abort.signal)
        if (!current || !next) return
        if (next === current) {
          if (!manual) return
          const path = error.message.match(/(?:https?:\/\/[^/\s]+)?\/rg500l-webui\/assets\/[\w.-]+\.(?:js|css)\b/)?.[0]
          if (!path) return
          const failed = new URL(path, location.href)
          if (failed.origin !== location.origin || !await available(failed.href, abort.signal, true)) return
        } else if (!await available(next, abort.signal, false)) return

        if (navigationIssue.value !== issue) return
        const url = new URL(location.href)
        url.hash = '#' + to.fullPath
        if (!canReplaceDocument(router)) {
          issue.otherTab = url.href
          return
        }
        if (!manual) {
          // Do not chain reloads if the replacement document also fails to navigate.
          if (sessionStorage.getItem(pendingReopen)) return
          sessionStorage.setItem(pendingReopen, to.fullPath)
        }
        history.replaceState(history.state, '', url)
        location.reload()
      } catch { /* Keep the error and the current document available for retry. */ }
      finally { clearTimeout(timeout); issue.checking = false }
    }
  })
}
