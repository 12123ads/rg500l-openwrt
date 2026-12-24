/** Resolve CSS tokens for APIs that only accept RGB/hex (Canvas, xterm, browser chrome). */
let pixel: CanvasRenderingContext2D | null
export function tokenChannels(name: string): number[] {
  pixel ??= document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  if (!pixel) return [0, 0, 0]
  pixel.clearRect(0, 0, 1, 1)
  pixel.fillStyle = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  pixel.fillRect(0, 0, 1, 1)
  return [...pixel.getImageData(0, 0, 1, 1).data].slice(0, 3)
}
export function tokenColor(name: string): string { return '#' + tokenChannels(name).map(v => v.toString(16).padStart(2, '0')).join('') }
export function syncBrowserColors() {
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', tokenColor('--canvas'))
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40"><rect width="40" height="40" rx="11" fill="${tokenColor('--accent-fill')}"/><text x="20" y="27" text-anchor="middle" font-family="system-ui,sans-serif" font-size="21" font-weight="700" fill="${tokenColor('--on-accent')}">39</text></svg>`
  document.querySelector('link[rel="icon"]')?.setAttribute('href', 'data:image/svg+xml,' + encodeURIComponent(svg))
}
