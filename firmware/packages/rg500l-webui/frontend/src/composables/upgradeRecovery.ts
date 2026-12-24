export const UPGRADE_WAIT_SECONDS = 240

// Probe the running FWA service and its uncached entry page before navigating.
// Keeping this page alive lets reconnection continue while the router is offline.
export async function fwaHomeReady(signal: AbortSignal, previousBoot?: string): Promise<boolean> {
  const response = await fetch('/api/auth', {
    method: 'POST', credentials: 'same-origin', cache: 'no-store', signal,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 240, method: 'auth.status', params: {} }),
  })
  if (!response.ok) return false
  const data = await response.json()
  if (data.error || typeof data.result?.authenticated !== 'boolean') return false
  if (previousBoot && (!data.result.boot_token || data.result.boot_token === previousBoot)) return false
  const home = await fetch('/?fwa-reconnect=' + Date.now(), { cache: 'no-store', credentials: 'same-origin', signal })
  return home.ok && /<div\s+id=["']app["']/.test(await home.text())
}
