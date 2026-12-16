import type { IconName } from './components/AppIcon.vue'

const access = document.getElementById('app')!.dataset
export const canReadSystem = access.overview === '1'
export const navigation: { id: string; title: string; icon: IconName; href: string }[] = [
  { id: 'home', title: '总览', icon: 'home', href: L.url('admin/rg500l') },
  { id: 'network', title: '蜂窝网络', icon: 'network', href: L.url('admin/network/rg500l') },
  { id: 'advanced', title: '高级管理', icon: 'settings', href: L.url(canReadSystem ? 'admin/status/overview' : '') }
]
if (access.flash === '1')
  navigation.push({ id: 'flash', title: '系统升级', icon: 'upgrade', href: L.url('admin/system/flash') })
export const logout = L.url('admin/logout')
