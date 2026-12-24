<script setup lang="ts">
import { useId } from 'vue'
import { t } from '../i18n'
import AppIcon from '../components/AppIcon.vue'
import Air6Activation from '../components/Air6Activation.vue'
import SettingsGroup from '../components/SettingsGroup.vue'
import SettingsRow from '../components/SettingsRow.vue'
import { useAbout } from '../composables/useAbout'
import { useWirelessAdb } from '../composables/useWirelessAdb'
import { storageMb, storageStatus, type AboutField } from '../data/about'
const { data, error, loading } = useAbout(), storageId = useId()
const { tapVersion, activating, notice } = useWirelessAdb(() => data.value.version)
const groups: { title: string; fields: [AboutField, string][] }[] = [
  { title: '设备标识', fields: [['manufacturer', '设备厂商'], ['model', '设备型号'], ['sn', '设备 SN'], ['imei', '模组当前 IMEI'], ['mac', '设备 MAC']] },
  { title: '模组与固件', fields: [['module_model', '设备模组型号'], ['version', '设备固件版本'], ['firmware_build_time', '设备固件编译时间'], ['baseband', '基带固件版本'], ['baseband_build_time', '基带编译时间']] },
]
const amounts = [['total_bytes', '总量'], ['used_bytes', '已用'], ['free_bytes', '空闲']] as const
</script>
<template>
  <div class="settings-page page-stack about-page" :aria-busy="loading">
    <SettingsGroup v-for="group in groups" :key="group.title" :title="group.title">
      <SettingsRow v-for="[key, label] in group.fields" :key="key" :class="{ 'about-firmware': key === 'version' }"
        :label="label" v-slot="{ labelId }">
        <button v-if="key === 'version' && data.version" type="button" class="about-value version-trigger"
          :data-about-field="key" :aria-labelledby="labelId + ' ' + labelId + '-value'" :aria-busy="activating" :aria-disabled="activating"
          @keydown="event => { if (event.repeat) event.preventDefault() }"
          @click="tapVersion"><span :id="labelId + '-value'">{{ data.version }}</span></button>
        <span v-else class="about-value" :data-about-field="key" :aria-labelledby="labelId">{{ data[key] ?? '—' }}</span>
      </SettingsRow>
    </SettingsGroup>
    <Teleport to="body">
      <div class="adb-notice" role="status" aria-live="polite" aria-atomic="true">
        <Transition name="adb-float">
          <div v-if="notice" class="adb-island" :class="{ 'adb-island--error': !notice.ok }">
            <span class="adb-island__icon"><AppIcon :name="notice.ok ? 'terminal' : 'info'" :size="19" /></span>
            <span>{{ t(notice.message) }}</span>
            <AppIcon v-if="notice.ok" class="adb-island__check" name="ruleMet" :size="19" />
          </div>
        </Transition>
      </div>
    </Teleport>
    <Air6Activation />
    <section class="settings-group" :aria-labelledby="storageId">
      <h2 :id="storageId" class="section-label">{{ t('存储空间') }}</h2>
      <div class="about-storage-grid">
        <article v-for="item in data.storage" :key="item.path" class="about-storage-card" :aria-label="item.path" :data-storage="item.path">
          <header class="about-storage__header">
            <div class="about-storage__title"><AppIcon name="layers" :size="16" /><h3>{{ item.path }}</h3></div>
            <div class="about-storage__usage"><strong>{{ item.used_percent === null ? '—' : item.used_percent.toFixed(1) }}</strong><span v-if="item.used_percent !== null">%</span></div>
          </header>
          <div class="about-storage__bar" :role="item.used_percent !== null ? 'progressbar' : undefined" :aria-hidden="item.used_percent === null ? true : undefined" :aria-label="`${item.path} ${t('使用率')}`" :aria-valuemin="item.used_percent !== null ? 0 : undefined" :aria-valuemax="item.used_percent !== null ? 100 : undefined" :aria-valuenow="item.used_percent ?? undefined">
            <span :style="{ width: `${item.used_percent ?? 0}%` }" />
          </div>
          <dl class="about-storage__stats">
            <div v-for="[key, label] in amounts" :key="key"><dt>{{ t(label) }}</dt><dd><strong>{{ storageMb(item[key]) }}</strong><span v-if="item[key] !== null">MB</span></dd></div>
          </dl>
          <p class="about-storage__state">{{ loading && !item.mounted && !error ? '' : t(storageStatus(item.state)) }}</p>
        </article>
      </div>
    </section>
    <p class="about-status" role="status">{{ t(error) }}</p>
  </div>
</template>
<style scoped>
.about-page { --settings-control-width:min(30rem,62%); }
.about-page :deep(.settings-group + .settings-group) { margin-top:0; }
.about-page :deep(.settings-row__control) { min-width:0; }
.about-firmware { position:relative; }
.version-trigger { display:block; color:inherit; font:inherit; padding:0; border:0; background:none; user-select:none; -webkit-user-select:none; touch-action:manipulation; }
.version-trigger::after { content:""; position:absolute; inset:0; border-radius:.75rem; touch-action:manipulation; }
.version-trigger:focus-visible { outline:none; }
.version-trigger:focus-visible::after { outline:2px solid var(--focus); outline-offset:-2px; }
.version-trigger:active { color:var(--accent-text); }
.adb-notice { position:fixed; inset-inline:1rem; bottom:calc(1.25rem + env(safe-area-inset-bottom, 0px)); z-index:1100; display:grid; justify-items:center; pointer-events:none; }
.adb-island {
  display:flex; align-items:center; gap:.75rem; width:fit-content; max-width:100%; min-width:0;
  padding:.5625rem 1rem .5625rem .5625rem; border-radius:2rem;
  color:var(--text); font-size:var(--font-md); font-weight:var(--weight-semibold);
  line-height:1.4; overflow-wrap:anywhere; background:var(--surface); border:1px solid var(--border);
  box-shadow:inset 0 1px 0 var(--glass-control),var(--shadow-popup);
}
@supports ((backdrop-filter:blur(1px)) or (-webkit-backdrop-filter:blur(1px))) {
  .adb-island { background:var(--glass-card); -webkit-backdrop-filter:saturate(170%) blur(24px); backdrop-filter:saturate(170%) blur(24px); }
}
.adb-island__icon { display:grid; place-items:center; flex:none; width:2.125rem; height:2.125rem; border-radius:50%; background:var(--accent-soft); color:var(--accent-text); }
.adb-island__check { color:var(--success-text); margin-inline-start:.25rem; }
.adb-island--error .adb-island__icon { background:var(--danger-soft); color:var(--danger-text); }
.adb-float-enter-active { transition:transform .38s cubic-bezier(.2,.9,.25,1.16),opacity .2s ease-out; }
.adb-float-leave-active { transition:transform .22s ease-in,opacity .18s ease-in; }
.adb-float-enter-from,.adb-float-leave-to { transform:translateY(1.15rem) scale(.94); opacity:0; }
@media (prefers-reduced-motion:reduce) { .adb-float-enter-active,.adb-float-leave-active { transition:none; } }
@media (prefers-reduced-transparency:reduce) { .adb-island { background:var(--surface); backdrop-filter:none; -webkit-backdrop-filter:none; } }
.about-value { min-width:0; max-width:100%; overflow-wrap:anywhere; text-align:end; font-variant-numeric:lining-nums tabular-nums; }
.about-storage-grid { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:var(--layout-gap); }
.about-storage-card { min-width:0; padding:var(--card-inset); background:var(--surface); border:1px solid var(--border); border-radius:var(--card-radius); box-shadow:var(--shadow-card); container:about-storage / inline-size; }
.about-storage__header { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:.75rem; }
.about-storage__title { display:flex; align-items:center; gap:.5rem; color:var(--text-secondary); }
.about-storage__title h3 { font-size:var(--font-md); font-weight:var(--weight-semibold); overflow-wrap:anywhere; }
.about-storage__usage { display:flex; align-items:baseline; gap:.25rem; font-variant-numeric:tabular-nums; }
.about-storage__usage strong { font-size:1.75rem; font-weight:var(--weight-semibold); line-height:1.4; }
.about-storage__usage span,.about-storage__stats dd > span { font-size:var(--data-unit-size); color:var(--text-secondary); }
.about-storage__bar { height:3px; margin:1rem 0; border-radius:2px; overflow:hidden; background:var(--divider); }
.about-storage__bar > span { display:block; height:100%; background:var(--accent); }
.about-storage__stats { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:.75rem; }
.about-storage__stats > div { display:block; min-width:0; }
.about-storage__stats dt { font-size:var(--font-sm); color:var(--text-secondary); overflow-wrap:anywhere; }
.about-storage__stats dd { display:flex; flex-wrap:wrap; align-items:baseline; gap:.25rem; margin:.375rem 0 0; font-variant-numeric:tabular-nums; overflow-wrap:anywhere; }
.about-storage__stats dd > strong { min-width:0; font-size:var(--font-base); font-weight:var(--weight-semibold); }
.about-storage__state { margin:.75rem 0 0; min-height:1.5em; font-size:var(--font-sm); color:var(--text-secondary); }
.about-status { min-height:1.5em; margin:0; font-size:var(--font-sm); color:var(--text-secondary); }
@container workspace (max-width:42rem) { .about-storage-grid { grid-template-columns:minmax(0,1fr); } }
@container workspace (max-width:31rem) { .about-value { text-align:start; } }
@container settings (max-width:25rem) { .about-value { text-align:start; } }
@container about-storage (max-width:17rem) {
  .about-storage__stats { grid-template-columns:minmax(0,1fr); gap:.625rem; }
  .about-storage__stats > div { display:grid; grid-template-columns:minmax(0,1fr) minmax(0,1.5fr); gap:.5rem; align-items:baseline; }
  .about-storage__stats dd { margin:0; justify-content:flex-end; }
}
@container about-storage (max-width:10rem) { .about-storage__stats > div { grid-template-columns:minmax(0,1fr); }.about-storage__stats dd { justify-content:flex-start; } }
</style>
