export function formatDuration(value: number): string {
  const n = Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0
  const seconds = String(n % 60).padStart(2, '0'), minutes = String(Math.floor(n / 60) % 60).padStart(2, '0')
  return n < 3600 ? `${minutes}:${seconds}` : `${String(Math.floor(n / 3600)).padStart(2, '0')}:${minutes}:${seconds}`
}
