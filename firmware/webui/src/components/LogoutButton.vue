<script setup lang="ts">
import AppIcon from './AppIcon.vue'
import { t } from '../i18n'
import { logout } from '../navigation'
</script>
<template>
  <a class="logout-button" :href="logout"><AppIcon name="logout" :size="18" />{{ t('退出') }}</a>
</template>
