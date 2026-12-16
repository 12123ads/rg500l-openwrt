import { createApp } from 'vue'
import App from './App.vue'
import { installLanguage } from './i18n'
import { installKeyboardFocus } from './keyboardFocus'
import './styles/tokens.css'
import './styles/base.css'
import './styles/components.css'
import './styles/pages.css'
import './styles/appearance.css'
import './styles/layout.css'

async function mount() {
  const [link, rpc, poll] = await Promise.all([L.require('rg500l.link'), L.require('rpc'), L.require('poll')])
  installLanguage()
  installKeyboardFocus()
  const app = createApp(App, { link, rpc, poll })
  app.mount('#app')
  window.addEventListener('pagehide', () => app.unmount(), { once: true })
  window.addEventListener('pageshow', event => { if (event.persisted) location.reload() })
}

if (L.loaded) void mount()
else document.addEventListener('luci-loaded', mount, { once: true })
