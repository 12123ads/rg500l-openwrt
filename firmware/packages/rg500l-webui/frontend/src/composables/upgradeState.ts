import { ref } from 'vue'
// Keep the upgrade screen in place while services stop and credentials are reset.
export const upgradeInProgress = ref(false)
export const upgradeKind = ref<'system' | 'modem'>('system')
