export interface LANTransportInfo {
  http_port: number
  https_port: number
  native_lan?: boolean
  prefer_direct_lan?: boolean
}

export function speedtestEndpoints(info: LANTransportInfo, href: string) {
  const page = new URL(href)
  const endpoints: { url: string; compatible: boolean }[] = []
  const native = info.native_lan && page.protocol === 'https:'
  const addNative = () => endpoints.push({ url: new URL('/api/speedtest/lan', page).toString(), compatible: false })
  if (native && !info.prefer_direct_lan) addNative()
  const port = page.protocol === 'https:' ? info.https_port : info.http_port
  if (port) {
    const direct = new URL(page.origin)
    direct.port = String(port)
    direct.pathname = '/lan'
    endpoints.push({ url: direct.toString(), compatible: false })
  }
  if (native && info.prefer_direct_lan) addNative()
  endpoints.push({ url: new URL('/api/speedtest', page).toString(), compatible: true })
  return endpoints
}
