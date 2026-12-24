// Transfer work stays off the rendering thread. Each worker owns one connection.
type Transfer = { url: string; token: string; phase: 'download' | 'upload'; duration: number }
function uploadPayload() {
  const bytes = new Uint8Array(8 * 1024 * 1024)
  for (let i = 0; i < bytes.length; i += 65536) crypto.getRandomValues(bytes.subarray(i, i + 65536))
  // Blob slices reuse immutable storage instead of copying the typed array
  // into a new request body on every iteration. Release the source buffer.
  return new Blob([bytes], { type: 'application/octet-stream' })
}
let controller: AbortController | undefined
self.onmessage = async ({ data }: MessageEvent<Transfer | { stop: true }>) => {
  if ('stop' in data) { controller?.abort(); return }
  const { url, token, phase, duration } = data
  controller = new AbortController()
  const started = performance.now(), end = setTimeout(() => controller?.abort(), duration * 1000)
  let total = 0, warmBytes = 0, warmTime = started, finished = false
  const report = () => {
    const now = performance.now()
    if (now - started <= 1000) { warmBytes = total; warmTime = now }
    self.postMessage({ type: 'sample', bytes: total, elapsed: (now - started) / 1000 })
  }
  const timer = setInterval(report, 250)
  try {
    const headers = { 'X-Speedtest-Token': token, 'Content-Type': 'application/octet-stream' }
    if (phase === 'download') {
      const response = await fetch(url, { method: 'POST', headers, cache: 'no-store', signal: controller.signal })
      if (!response.ok || !response.body) throw new Error('transfer_failed')
      const reader = response.body.getReader()
      while (!controller.signal.aborted) {
        const { done, value } = await reader.read()
        if (done) { finished = true; break }
        total += value.byteLength
      }
    } else {
      // Random, reusable data without compression shortcuts. Grow only on
      // fast links and stay within the server's 8 MiB request limit.
      const payload = uploadPayload()
      let size = 256 * 1024
      while (!controller.signal.aborted) {
        const begin = performance.now()
        const response = await fetch(url, { method: 'POST', headers, body: payload.slice(0, size), cache: 'no-store', signal: controller.signal })
        if (!response.ok) throw new Error('transfer_failed')
        const ack = await response.json()
        if (ack.bytes !== size) throw new Error('transfer_failed')
        total += ack.bytes
        if (performance.now() - begin < 250 && size < payload.size) size *= 2
      }
    }
  } catch (error) {
    if (!controller.signal.aborted) self.postMessage({ type: 'error', message: error instanceof Error ? error.message : 'transfer_failed' })
  } finally {
    clearInterval(timer); clearTimeout(end)
    const seconds = Math.max(.001, (performance.now() - warmTime) / 1000)
    self.postMessage({ type: 'done', bytes: total, mbps: (total - warmBytes) * 8 / seconds / 1e6, early: finished && performance.now() - started < duration * 900 })
  }
}
export {}
