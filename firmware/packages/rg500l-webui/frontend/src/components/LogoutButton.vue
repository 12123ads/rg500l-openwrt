<script setup lang="ts">
import { t, errorText } from '../i18n'
import { ref } from 'vue'
import { logout } from '../composables/useAuth'
const busy=ref(false), error=ref('')
async function signOut() { busy.value=true;error.value='';try { await logout() } catch (cause) { error.value=(cause as Error).message } finally { busy.value=false } }
</script>
<template>
  <button class="logout-button" type="button" :disabled="busy" @click="signOut"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5M9 12h12m-4-4 4 4-4 4" /></svg><span>{{ busy ? t('退出中…') : t('退出登录') }}</span></button>
  <p v-if="error" role="alert" class="logout-error">{{ errorText(error) }}</p>
</template>
