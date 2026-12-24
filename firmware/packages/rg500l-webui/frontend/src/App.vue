<script setup lang="ts">
import { installAppearance } from './composables/useAppearance'
import { authState, installAuth } from './composables/useAuth'
import AuthPage from './pages/AuthPage.vue'
import AuthenticatedShell from './components/AuthenticatedShell.vue'
installAppearance()
installAuth()
</script>
<template>
  <Transition name="auth-shell" mode="out-in">
    <div v-if="authState?.authenticated && !authState.must_change" key="panel"><AuthenticatedShell /></div>
    <AuthPage v-else key="auth" />
  </Transition>
</template>
