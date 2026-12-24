<script setup lang="ts">
import { computed, nextTick, ref, useId } from 'vue'
import { t } from '../i18n'
import StatusCard from '../components/StatusCard.vue'
import AppSwitch from '../components/AppSwitch.vue'
import AppButton from '../components/AppButton.vue'
import AppModal from '../components/AppModal.vue'
import CellLocks from '../components/CellLocks.vue'
import { useBandLock, type BandSelection } from '../composables/useBandLock'
import '../styles/metrics.css'
import '../styles/access.css'
import '../styles/bands.css'

const { state, ready, busy, sending, storageOK, feedback, pendingBand, selected, disabled, toggle, unlock, restrict, stamp } = useBandLock()
const groups = [{ key: 'lte', title: '4G', prefix: 'B' }, { key: 'nr', title: '5G', prefix: 'n' }] as const
const tabs = [{ id: 'bands', title: '锁频段' }, { id: 'physical', title: '物理锁小区' }, { id: 'rules', title: '小区锁定' }] as const
const tab = ref<typeof tabs[number]['id']>('bands'), id = useId()
const cellBusy = ref(false)
const blocked = computed(() => !ready.value || !storageOK.value || busy.value || sending.value || cellBusy.value)
const dialog = ref<{ group: typeof groups[number]; stamp: string; bands: number[]; allowed: number[] }>()
const stale = computed(() => dialog.value && stamp.value !== dialog.value.stamp)
function move(e: KeyboardEvent, index: number) {
  const next = ({ArrowLeft: (index+tabs.length-1)%tabs.length, ArrowRight: (index+1)%tabs.length, Home: 0, End: tabs.length-1} as Record<string, number>)[e.key]
  if (next === undefined) return
  e.preventDefault()
  tab.value = tabs[next].id
  void nextTick(() => document.getElementById(id + '-' + tab.value)?.focus())
}
function restricted(r: keyof BandSelection) {
  return state.value ? state.value.value[r].length < state.value.supported[r].length : null
}
function power(group: typeof groups[number], on: boolean) {
  if (blocked.value || !state.value) return
  if (!on) return unlock(group.key)
  dialog.value = { group, stamp: stamp.value, bands: [], allowed: [...state.value.supported[group.key]] }
}
function choose(b: number) {
  const d = dialog.value
  if (d) d.bands = d.bands.includes(b) ? d.bands.filter(n => n !== b) : [...d.bands, b]
}
function apply() {
  const d = dialog.value
  if (!d || blocked.value || stale.value || !d.bands.length || d.bands.length >= d.allowed.length) return
  void restrict(d.group.key, d.bands, d.stamp)
  dialog.value = undefined
}
</script>

<template>
  <div class="page-stack metrics-page bands-page">
    <StatusCard title="锁定控制" icon="lock">
      <div class="access-tabs lock-tabs" role="tablist" :aria-label="t('锁定控制')">
        <button v-for="(item, i) in tabs" :id="id + '-' + item.id" :key="item.id" role="tab" type="button"
          :aria-selected="tab === item.id" :aria-controls="id + '-panel'" :tabindex="tab === item.id ? 0 : -1"
          @keydown="move($event, i)" @click="tab = item.id">{{ t(item.title) }}</button>
      </div>
      <div :id="id + '-panel'" role="tabpanel" :aria-labelledby="id + '-' + tab">
        <div v-if="tab === 'bands'" class="band-groups">
          <section v-for="group in groups" :key="group.key" class="band-group" :aria-labelledby="'band-' + group.key">
            <header class="band-group-header">
              <h3 :id="'band-' + group.key">{{ t('{generation} 频段锁定', {generation: group.title}) }}</h3>
              <AppSwitch :key="state ? 'known' : 'unknown'" :label="t('{generation} 频段锁定', {generation: group.title})"
                :model-value="restricted(group.key)" :disabled="blocked || (state?.supported[group.key].length ?? 0) < 2"
                :pending="sending && pendingBand === group.key + ':all'" @update:model-value="power(group, $event)" />
            </header>
            <div class="band-options">
              <div v-for="band in state?.supported[group.key] ?? []" :key="band" class="band-option">
                <span>{{ group.prefix }}{{ band }}</span>
                <AppSwitch :label="group.title + ' ' + group.prefix + band" :model-value="selected(group.key, band)"
                  :disabled="cellBusy || disabled(group.key, band)" :pending="sending && (pendingBand === group.key + ':' + band || pendingBand === group.key + ':all')"
                  @update:model-value="toggle(group.key, band)" />
              </div>
              <div v-if="!state" class="band-placeholder" aria-hidden="true">—</div>
            </div>
          </section>
          <div v-if="feedback || !storageOK" class="band-feedback" role="alert">{{ !storageOK ? t('配置存储不可用') : t(feedback) }}</div>
        </div>
        <CellLocks v-if="tab !== 'bands' || cellBusy" v-show="tab !== 'bands'" :scope="tab === 'physical' ? 'physical' : 'rules'" :bands="state?.supported.nr ?? []" :disabled="busy || sending" @busy="cellBusy = $event" />
      </div>
    </StatusCard>
    <AppModal v-if="dialog" :title="t('{generation} 频段锁定', {generation: dialog.group.title})" @close="dialog = undefined">
      <div class="lock-form">
        <div>{{ t('选择允许使用的频段。关闭锁定后允许使用所有频段。') }}</div>
        <div class="lock-choices" role="group" :aria-label="t('可用频段')">
          <AppButton v-for="b in dialog.allowed" :key="b" variant="secondary" :aria-pressed="dialog.bands.includes(b)"
            :disabled="!!stale || blocked" @click="choose(b)">{{ dialog.group.prefix }}{{ b }}</AppButton>
        </div>
        <div v-if="stale" role="alert">{{ t('状态已更新，请重试') }}</div>
      </div>
      <template #footer>
        <AppButton variant="secondary" @click="dialog = undefined">{{ t('取消') }}</AppButton>
        <AppButton :disabled="!!stale || blocked || !dialog.bands.length || dialog.bands.length === dialog.allowed.length" @click="apply">{{ t('应用') }}</AppButton>
      </template>
    </AppModal>
  </div>
</template>
