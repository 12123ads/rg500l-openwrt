<script setup lang="ts">
import { displayIPv6 } from '../data/ipv6'
import { t } from '../i18n'
import { useLoginInfo } from '../composables/useLoginInfo'
const info = useLoginInfo()
</script>
<template>
  <footer class="login-info" :aria-label="t('设备与上行地址')">
    <div class="login-info__capsule">
      <dl class="login-info__group"><dt>SN</dt><dd data-info="sn">{{ info.sn || '—' }}</dd><dt>{{ t('基带版本') }}</dt><dd data-info="baseband">{{ info.baseband || '—' }}</dd></dl>
      <dl class="login-info__group"><dt>IPv4</dt><dd data-info="ipv4">{{ info.ipv4 || '—' }}</dd><dt>IPv6</dt><dd data-info="ipv6">{{ displayIPv6(info.ipv6) }}</dd></dl>
    </div>
  </footer>
</template>
