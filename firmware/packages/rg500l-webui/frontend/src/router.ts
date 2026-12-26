import { watch } from 'vue'
import { deviceName, loadDeviceName } from './deviceName'
import { locale, t } from './i18n'
import { createRouter, createWebHashHistory } from 'vue-router'
import { pages } from './navigation'
import { installNavigationRecovery } from './composables/navigationRecovery'

const wiredOnly = import.meta.env.MODE === 'wired'
const views = {
  overview: () => import('./pages/OverviewPage.vue'),
  metrics: () => import('./pages/MetricsPage.vue'),
  locking: () => import('./pages/LockingPage.vue'),
  network: () => import('./pages/NetworkPage.vue'),
  traffic: () => import('./pages/TrafficPage.vue'),
  messages: () => import('./pages/MessagesPage.vue'),
  calls: () => import('./pages/CallsPage.vue'),
  ...(!wiredOnly && {
    wifi: () => import('./pages/WifiPage.vue'),
    'wifi-2g': () => import('./pages/WifiPage.vue'),
    'wifi-5g': () => import('./pages/WifiPage.vue'),
    'wifi-6g': () => import('./pages/WifiPage.vue'),
    'wifi-mode': () => import('./pages/WifiPage.vue'),
    auxiliary: () => import('./pages/AuxiliaryButtonPage.vue'),
  }),

  services: () => import('./pages/ServicesPage.vue'),
  access: () => import('./pages/AccessPage.vue'),
  usb: () => import('./pages/UsbPage.vue'),
  upgrade: () => import('./pages/UpgradePage.vue'),
  qos: () => import('./pages/QosPage.vue'),
  led: () => import('./pages/LedPage.vue'),
  maintenance: () => import('./pages/MaintenancePage.vue'),
  plugins: () => import('./pages/MaintenancePage.vue'),
  about: () => import('./pages/AboutPage.vue'),
  at: () => import('./pages/AtPage.vue'),
  ttyd: () => import('./pages/TerminalPage.vue'),
  speedtest: () => import('./pages/SpeedtestPage.vue'),
  signaling: () => import('./pages/FeaturePlaceholder.vue'),
}
export const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    ...pages.filter(page => page.id in views).map(page => ({
      path: page.path,
      name: page.id,
      component: views[page.id as keyof typeof views]!,
      meta: { page },
    })),
    { path: '/toolbox/plugin/:id', name: 'toolbox-plugin', component: () => import('./pages/ToolboxPluginPage.vue'), meta: { page: { id: 'toolbox-plugin', path: '/toolbox/plugin/:id', title: '工具箱', icon: 'tools', group: 'toolbox' } } },
    { path: '/toolbox', redirect: '/toolbox/at' },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior: (_to, _from, savedPosition) => savedPosition || { top: 0 },
})
installNavigationRecovery(router)
void loadDeviceName()
watch([router.currentRoute, locale, deviceName], ([route]) => {
  const title = (route.meta.page as typeof pages[number] | undefined)?.title
  document.title = title ? deviceName.value + ' · ' + t(title) : deviceName.value
}, { immediate: true })
