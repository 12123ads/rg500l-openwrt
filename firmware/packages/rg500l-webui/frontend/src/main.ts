import { createApp } from 'vue'
import App from './App.vue'
import { installLanguage } from './i18n'
import { installKeyboardFocus } from './keyboardFocus'
import { router } from './router'
import './styles/tokens.css'
import './styles/base.css'
import './styles/components.css'
import './styles/pages.css'
import './styles/appearance.css'
import './styles/layout.css'

installLanguage()
const removeKeyboardFocus = installKeyboardFocus()
if (import.meta.hot) import.meta.hot.dispose(removeKeyboardFocus)
createApp(App).use(router).mount('#app')

