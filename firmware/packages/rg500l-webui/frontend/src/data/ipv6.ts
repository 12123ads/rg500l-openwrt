// Parse only literal IPv6 addresses. The URL serializer removes leading zeros
// and contracts the first longest run of at least two zero groups to "::".
// Keep any interface scope and prefix length outside the address parser.
export function displayIPv6(value: unknown): string {
  if (typeof value !== 'string' || !value.trim()) return '—'
  const text = value.trim()
  const parts = /^([0-9a-f:]+)(%[\w.-]+)?(\/(?:\d|[1-9]\d|1[01]\d|12[0-8]))?$/i.exec(text)
  if (!parts || !parts[1].includes(':')) return text
  try {
    const host = new URL('http://[' + parts[1] + ']/').hostname
    return host.slice(1, -1) + (parts[2] ?? '') + (parts[3] ?? '')
  } catch {
    return text
  }
}
