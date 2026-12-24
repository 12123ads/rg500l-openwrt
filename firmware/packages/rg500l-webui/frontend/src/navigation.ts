import type { IconName } from './components/AppIcon.vue'

export interface PageDefinition {
  id: string
  path: string
  title: string
  icon: IconName
  group: string
}
export const pages: PageDefinition[] = [
  { id: 'overview', path: '/', title: '总览', icon: 'home', group: 'overview' },
  { id: 'metrics', path: '/cellular/metrics', title: '蜂窝网络指标', icon: 'cellular', group: 'cellular' },
  { id: 'locking', path: '/cellular/locking', title: '锁定控制', icon: 'lock', group: 'cellular' },
  { id: 'network', path: '/cellular/network', title: '网络配置', icon: 'sliders', group: 'cellular' },
  { id: 'traffic', path: '/cellular/traffic', title: '流量限制', icon: 'chart', group: 'cellular' },
  { id: 'messages', path: '/messages', title: '短信', icon: 'message', group: 'messages' },
  { id: 'calls', path: '/calls', title: '通话', icon: 'phone', group: 'calls' },
  { id: 'wifi', path: '/wifi', title: 'Wi-Fi', icon: 'wifi', group: 'wifi' },
  { id: 'wifi-2g', path: '/wifi/2g', title: '2.4 GHz', icon: 'wifi', group: 'wifi' },
  { id: 'wifi-5g', path: '/wifi/5g', title: '5 GHz', icon: 'wifi', group: 'wifi' },
  { id: 'wifi-6g', path: '/wifi/6g', title: '6 GHz', icon: 'wifi', group: 'wifi' },
  { id: 'wifi-mode', path: '/wifi/mode', title: '多频合一 / MLO', icon: 'wifi', group: 'wifi' },
  { id: 'services', path: '/system/services', title: 'UPnP IGD 和 PCP/NAT-PMP 服务', icon: 'network', group: 'system' },
  { id: 'access', path: '/system/access', title: '管理权', icon: 'person', group: 'system' },
  { id: 'auxiliary', path: '/system/auxiliary', title: '辅助按钮配置', icon: 'auxiliary', group: 'system' },
  { id: 'usb', path: '/system/usb', title: 'USB 接口配置', icon: 'usb', group: 'system' },
  { id: 'upgrade', path: '/system/upgrade', title: '系统升级', icon: 'upgrade', group: 'system' },
  { id: 'qos', path: '/system/qos', title: '设备限速', icon: 'chart', group: 'system' },
  { id: 'led', path: '/system/led', title: 'LED 控制', icon: 'sun', group: 'system' },
  { id: 'maintenance', path: '/system/maintenance', title: '系统维护', icon: 'settings', group: 'system' },
  { id: 'plugins', path: '/toolbox/plugins', title: '安装本地插件', icon: 'tools', group: 'toolbox' },
  { id: 'about', path: '/system/about', title: '关于本机', icon: 'info', group: 'system' },
  { id: 'at', path: '/toolbox/at', title: 'AT 调试', icon: 'terminal', group: 'toolbox' },
  { id: 'ttyd', path: '/toolbox/ttyd', title: 'TTYD', icon: 'terminal', group: 'toolbox' },
  { id: 'speedtest', path: '/toolbox/speedtest', title: '网络测速', icon: 'speedometer', group: 'toolbox' },
  { id: 'signaling', path: '/toolbox/signaling', title: '信令分析', icon: 'waveform', group: 'toolbox' },
]
export interface NavigationItem { id: string; title: string; icon: IconName; page?: string; children?: string[] }
export const navigation: NavigationItem[] = [
  { id: 'overview', title: '总览', icon: 'home', page: 'overview' },
  { id: 'cellular', title: '蜂窝网络', icon: 'cellular', children: ['metrics', 'locking', 'network', 'traffic'] },
  { id: 'messages', title: '短信', icon: 'message', page: 'messages' },
  { id: 'calls', title: '通话', icon: 'phone', page: 'calls' },
  { id: 'wifi', title: 'Wi-Fi', icon: 'wifi', page: 'wifi' },
  { id: 'system', title: '系统偏好设置', icon: 'settings', children: ['services', 'access', 'auxiliary', 'qos', 'led', 'usb', 'upgrade', 'maintenance', 'about'] },
  { id: 'toolbox', title: '工具箱', icon: 'tools', children: ['at', 'ttyd', 'speedtest', 'plugins', 'luci'] },
]
export function pageById(id: string): PageDefinition {
  const page = pages.find(page => page.id === id)
  if (!page) throw new Error('Unknown page: ' + id)
  return page
}

