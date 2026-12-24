<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { t, errorText } from '../i18n'
import AppButton from './AppButton.vue'
import AppModal from './AppModal.vue'
import AppSelect from './AppSelect.vue'
import AppSwitch from './AppSwitch.vue'
import AppTextField from './AppTextField.vue'
import SettingsRow from './SettingsRow.vue'
import MetricDisclosure from './MetricDisclosure.vue'
import { useCellLocks, type CellState, type Mode, type Observation, type Rat, type Rule, type Scope } from '../composables/useCellLocks'

const props = defineProps<{scope: Scope; bands: number[]; disabled: boolean}>()
const emit = defineEmits<{busy: [value: boolean]}>()
const { status, config, stamp, busy, pending, scanning, feedback, connected, run, refresh } = useCellLocks(() => props.scope)
watch(busy, b => emit('busy', b))
const rats = ['lte','nr'] as const
const labels = { lte: '4G', nr: '5G' }
const ids = { lte: 'ECI', nr: 'NCI' }
const days = ['周一','周二','周三','周四','周五','周六','周日']
const stateNames: Record<CellState, string> = {
  matched: '已锁定', unconfirmed: '未确认', scheduled: '等待时段', unbound: '待匹配',
  clock: '等待校时', inactive: '未应用', active: '已应用'
}
const physical = computed(() => props.scope === 'physical')
const identity = computed(() => !physical.value && config.value?.mode === 'identity')
const modes = [{id:'pci',label:'PCI'},{id:'identity',label:'ECI/NCI'}]
const periodOptions = [{id:'all',label:'全天'},{id:'timed',label:'定时'}]
const unavailable = computed(() => props.disabled || !connected.value || busy.value)
// Never present the last observation as a live match across disconnection,
// another radio change, or a scan that may have detached the modem.
const hasObservation = computed(() => connected.value && !props.disabled && !scanning.value && !status.value?.legacy?.enabled)
function matches(r: Rat) {
  const cells = hasObservation.value ? status.value?.matched[r] : undefined
  return cells?.length ? (identity.value ? ids[r] : 'PCI') + ' ' + cells.join(' / ') : '—'
}
function ruleState(r: Rat, index: number) {
  const label = status.value?.states[r]?.[index] ?? 'inactive'
  if (!hasObservation.value && (label === 'matched' || label === 'active')) return '未确认'
  return stateNames[label]
}
const writable = computed(() => !unavailable.value && !!status.value?.capabilities?.list && !status.value.legacy?.enabled)
const canScan = computed(() => !unavailable.value && !!status.value?.capabilities?.scan)
const bandOptions = computed(() => [{ id: '', label: '请选择' }, ...props.bands.map(n => ({id: String(n), label:'n' + n}))])
const scan = computed(() => {
  const s = status.value?.scan
  return s && !physical.value && s.mode === config.value?.mode && (!identity.value || s.kind === 'offline') ? s : undefined
})
const resultsOpen = ref(true)
watch(() => scan.value?.id, () => { resultsOpen.value = true })
const rows = computed(() => {
  const p = config.value
  if (!p) return { lte: [], nr: [] }
  return physical.value ? { lte: p.physical.lte.items as Rule[], nr: p.physical.nr.items as Rule[] } : p.rules[p.mode]
})
const alert = computed(() => feedback.value || status.value?.issue ||
  (status.value?.capabilities && !status.value.capabilities.list ? '模组不支持此操作' : ''))
const modal = ref<{kind:'offline'|'remove'|'legacy'; stamp:string; rat?:Rat; index?:number; text?:string; revision:number}>()
type Editor = {
  rat: Rat; index?: number; stamp: string; scanId?: string; scope:Scope; mode:Mode
  band:string; arfcn:string; pci:string; cid:string; period:string; days:number[]; start:string; finish:string
}
const editor = ref<Editor>()
const invalid = ref('')
const stale = computed(() => {
  const e = editor.value
  return e ? e.stamp !== stamp.value || e.mode !== config.value?.mode || e.scope !== props.scope ||
    (!physical.value && e.scanId !== scan.value?.id) : !!modal.value && (modal.value.stamp !== stamp.value || modal.value.revision !== status.value?.revision)
})
const dialogError = computed(() => stale.value ? '状态已更新，请重试' : invalid.value || feedback.value)
function coordinates(c: Rule, rat: Rat) {
  return [c.band ? (rat === 'nr' ? 'n' : 'B') + c.band : '', c.arfcn == null ? '' : t('频点') + ' ' + c.arfcn, c.pci == null ? '' : 'PCI ' + c.pci].filter(Boolean).join(' · ')
}
function describe(r: Rat, v: Rule) {
  return identity.value ? ids[r] + ' ' + v.cid : coordinates(v,r)
}
function period(v: Rule) {
  const s = v.schedule
  if (!s || s.all_day) return t('全天')
  return s.days?.map(d => t(days[d-1])).join(' · ') + '  ' + s.start + '–' + (s.finish! < s.start! ? t('次日') + ' ' : '') + s.finish
}
function toggleDay(e: Editor, d: number) {
  e.days = e.days.includes(d) ? e.days.filter(x => x !== d) : [...e.days, d]
  invalid.value = ''
}
function pendingRule(entry: Observation) {
  const matches = rows.value[entry.rat].flatMap((v, i) =>
    (identity.value ? entry.cid && v.cid === entry.cid && !v.binding : v.pci === entry.pci && v.arfcn == null) ? [i] : [])
  return matches.length === 1 ? matches[0] : undefined
}
function open(rat: Rat, index?: number, observation?: Observation) {
  if (!writable.value || !config.value) return
  const v: Rule = { ...(index === undefined ? {} : rows.value[rat][index]), ...observation }
  const s = v.schedule
  feedback.value = invalid.value = ''
  editor.value = {
    rat, index, stamp: stamp.value, scope: props.scope, mode: config.value.mode,
    scanId: scan.value?.id,
    band: String(v.band ?? ''), arfcn: String(v.arfcn ?? ''), pci: String(v.pci ?? ''), cid: String(v.cid ?? ''),
    period: s?.all_day === false ? 'timed' : 'all', days: [...(s?.days ?? [1,2,3,4,5,6,7])],
    start: s?.start ?? '', finish: s?.finish ?? ''
  }
}
function power(enabled: boolean, rat?: Rat) {
  if (!writable.value || !config.value) return
  if (enabled && rat && !config.value.physical[rat].items.length) return open(rat)
  void run('locks.edit', { action:'power', scope:props.scope, rat, enabled })
}
function changeMode(mode: string) {
  if (writable.value && config.value?.mode !== mode) void run('locks.edit', { action:'mode', mode })
}
function ask(kind: 'offline'|'remove'|'legacy', rat?:Rat, index?:number) {
  if (!status.value) return
  invalid.value = feedback.value = ''
  modal.value = {kind, rat, index, stamp:stamp.value, revision:status.value.revision,
    text:rat && index !== undefined ? describe(rat,rows.value[rat][index]) : undefined}
}
async function confirm() {
  const m = modal.value
  if (!m || stale.value || unavailable.value) return
  if (m.kind === 'offline' && canScan.value) {
    modal.value = undefined
    void run('locks.scan', {kind:'offline',mode:config.value?.mode,disconnect:true},m.stamp)
  } else if (m.kind === 'legacy' && status.value?.legacy?.enabled) {
    if (await run('cell.set', {enabled:false},m.stamp)) modal.value = undefined
  } else if (m.kind === 'remove' && writable.value) {
    if (await run('locks.edit', {action:'remove',scope:props.scope,rat:m.rat,mode:config.value?.mode,index:m.index! + 1},m.stamp)) modal.value = undefined
  }
}
async function fetchCurrent() {
  const e = editor.value
  if (!e || !physical.value) return
  invalid.value = ''
  if (!await run('locks.current') || e !== editor.value || stale.value) return
  const row = status.value?.current?.[e.rat]
  if (!row) {invalid.value = '未获取到当前小区'; return}
  e.arfcn = String(row.arfcn); e.pci = String(row.pci)
  if (e.rat === 'nr') {
    e.band = row.band && props.bands.includes(row.band) ? String(row.band) : ''
    if (!e.band) invalid.value = '请选择对应的 5G 频段'
  }
}
const digits = (text:string, min:number, max:number) => /^[0-9]{1,11}$/.test(text) && Number(text) >= min && Number(text) <= max
const time = (value:string) => /^([01]\d|2[0-3]):[0-5]\d$/.test(value)
function validate(e: Editor, item: Rule) {
  const nr = e.rat === 'nr'
  if (identity.value) {
    if (!digits(e.cid,1,nr ? 68719476734 : 268435454) || Number(e.cid) === 268435455) return 'ECI 或 NCI 超出范围'
    item.cid = Number(e.cid)
  } else {
    if (!digits(e.pci,0,nr ? 1007 : 503)) return 'PCI 或频点超出范围'
    item.pci = Number(e.pci)
    if (e.arfcn || (nr && e.band) || physical.value) {
      if (!digits(e.arfcn,nr ? 1 : 0,nr ? 3279165 : 262143)) return 'PCI 或频点超出范围'
      item.arfcn = Number(e.arfcn)
      if (nr) {
        if (!props.bands.includes(Number(e.band))) return '请选择对应的 5G 频段'
        item.band = Number(e.band)
      }
    }
  }
  if (!physical.value) {
    if (e.period === 'all') item.schedule = {all_day:true}
    else {
      if (!e.days.length || !time(e.start) || !time(e.finish) || e.start === e.finish) return '请选择星期并填写有效的起止时间'
      item.schedule = {all_day:false,days:e.days,start:e.start,finish:e.finish}
    }
  }
  return ''
}
async function save() {
  const e = editor.value, item: Rule = {}
  if (!e || stale.value || !writable.value) return
  invalid.value = validate(e,item)
  if (invalid.value) return
  const action = { action:'save', scope:e.scope, rat:e.rat, mode:e.mode, index:e.index === undefined ? undefined : e.index + 1,
    scan_id:e.scanId, item }
  if (await run('locks.edit', action, e.stamp)) editor.value = undefined
}
</script>

<template>
  <div class="cell-locks">
    <div v-if="status?.legacy?.enabled" class="lock-line lock-legacy">
      <div class="lock-data">
        <strong>{{ t('原有单小区锁定') }}</strong>
        <span>{{ labels[status.legacy.rat] }} · {{ coordinates(status.legacy,status.legacy.rat) }}</span>
      </div>
      <AppButton variant="secondary" :disabled="unavailable || !status.capabilities?.legacy" @click="ask('legacy')">{{ t('解除锁定') }}</AppButton>
    </div>
    <template v-if="config && status">
      <div v-if="!physical" class="lock-controls">
        <SettingsRow label="小区锁定">
          <AppSwitch label="小区锁定" :model-value="config.enabled" :pending="pending === 'locks.edit'" :disabled="!writable" @update:model-value="power($event)" />
        </SettingsRow>
        <template v-if="config.enabled">
          <SettingsRow label="锁定模式">
            <template #default="{ labelId }">
              <AppSelect :model-value="config.mode" :options="modes" :labelledby="labelId" :disabled="!writable" @update:model-value="changeMode" />
            </template>
          </SettingsRow>
          <div class="lock-actions lock-scan-actions">
            <AppButton v-if="!identity" icon="search" variant="secondary" :disabled="!canScan" @click="run('locks.scan',{kind:'neighbor',mode:'pci'})">{{ t('扫描邻区') }}</AppButton>
            <AppButton variant="secondary" :disabled="!canScan" @click="ask('offline')">{{ t('断网扫描全部小区') }}</AppButton>
          </div>
          <p v-if="scanning" class="lock-note" role="status">{{ t('正在扫描小区，请稍候') }}</p>
          <MetricDisclosure v-else-if="scan" :key="scan.id" v-model:open="resultsOpen" class="lock-results"
            title="扫描结果" :count="scan.entries.length">
            <ul v-if="scan.entries.length" class="lock-list">
              <li v-for="(entry,i) in scan.entries" :key="i" class="lock-line">
                <div class="lock-data">
                  <strong>{{ labels[entry.rat] }} · {{ coordinates(entry,entry.rat) }}</strong>
                  <span v-if="entry.cid || entry.plmn || entry.rsrp != null">{{ [entry.cid ? ids[entry.rat] + ' ' + entry.cid : '',entry.plmn,entry.rsrp != null ? entry.rsrp + ' dBm' : ''].filter(Boolean).join(' · ') }}</span>
                </div>
                <AppButton variant="secondary" :disabled="!writable || (identity && !entry.cid)" @click="open(entry.rat,pendingRule(entry),entry)">{{ t(pendingRule(entry) === undefined ? '添加' : '匹配') }}</AppButton>
              </li>
            </ul>
            <p v-else class="lock-note">{{ t('未扫描到小区') }}</p>
          </MetricDisclosure>
        </template>
      </div>
      <div v-if="physical || config.enabled" class="band-groups cell-groups">
        <section v-for="r in rats" :key="r" class="band-group" :data-rat="r" :aria-labelledby="'cells-' + r">
          <header class="band-group-header">
            <h3 :id="'cells-' + r">{{ t(physical ? '{generation} 物理锁小区' : '{generation} 已锁定小区', { generation: labels[r] }) }}</h3>
            <AppSwitch v-if="physical" :model-value="config.physical[r].enabled" :label="t('{generation} 物理锁小区', {generation:labels[r]})"
              :pending="pending === 'locks.edit'" :disabled="!writable" @update:model-value="power($event,r)" />
            <span v-else class="lock-match">{{ matches(r) }}</span>
          </header>
          <p v-if="physical && status.override[r] && config.physical[r].enabled" class="lock-note">{{ t('小区锁定规则生效期间，暂停此物理锁定。') }}</p>
          <p v-else-if="physical && config.physical[r].enabled" class="lock-note">{{ t(!hasObservation ? '未确认' : status.applied ? '已应用' : '未应用') }}</p>
          <ul v-if="rows[r].length" class="lock-list" :aria-label="t(physical ? '物理小区列表' : '锁定规则')">
            <li v-for="(v,index) in rows[r]" :key="index" class="lock-line">
              <div class="lock-data">
                <strong>{{ describe(r,v) }}</strong>
                <span v-if="!physical">{{ period(v) }} · {{ t(ruleState(r,index)) }}</span>
                <span v-if="identity && !v.binding">{{ t('断网扫描后，编辑并保存规则以匹配小区。') }}</span>
                <span v-else-if="!identity && !physical && v.arfcn == null">{{ t('请从扫描结果中匹配小区，或编辑规则补充频点。') }}</span>
              </div>
              <div class="lock-actions">
                <AppButton variant="secondary" :disabled="!writable" :aria-label="t('编辑 {name}',{name:describe(r,v)})" @click="open(r,index)">{{ t('编辑') }}</AppButton>
                <AppButton variant="secondary" icon="trash" class="access-delete" :disabled="!writable" :aria-label="t('删除 {name}',{name:describe(r,v)})" @click="ask('remove',r,index)" />
              </div>
            </li>
          </ul>
          <div class="lock-actions">
            <AppButton variant="secondary" :disabled="!writable || rows[r].length >= 32" @click="open(r)">{{ t('添加 {generation} 小区', {generation:labels[r]}) }}</AppButton>
          </div>
        </section>
      </div>
    </template>
    <div v-else class="band-placeholder" aria-hidden="true">—</div>
    <div v-if="alert || !connected && status" role="alert" class="lock-line lock-alert">
      <span>{{ errorText(alert || '暂时无法获取数据') }}</span>
      <AppButton variant="secondary" :disabled="!!pending" @click="refresh">{{ t('刷新状态') }}</AppButton>
    </div>

    <AppModal v-if="editor" :busy="busy" :title="t(editor.index === undefined ? '添加 {generation} 小区' : '编辑 {generation} 小区',{generation:labels[editor.rat]})" @close="editor = undefined">
      <div class="lock-form" @input="invalid = ''">
        <AppTextField v-if="identity" v-model="editor.cid" :label="ids[editor.rat]" inputmode="numeric" :disabled="busy" />
        <template v-else>
          <AppButton v-if="physical" variant="secondary" :disabled="unavailable || !status?.capabilities?.serving" @click="fetchCurrent">{{ t('获取当前小区') }}</AppButton>
          <SettingsRow v-if="editor.rat === 'nr'" :label="physical ? '频段' : '频段（选填）'">
            <template #default="{labelId}">
              <AppSelect v-model="editor.band" :labelledby="labelId" :options="bandOptions" :disabled="busy || !bands.length" @update:model-value="invalid = ''" />
            </template>
          </SettingsRow>
          <AppTextField v-model="editor.arfcn" :label="physical ? '频点' : '频点（选填）'" :placeholder="editor.rat === 'nr' ? 'NR-ARFCN' : 'EARFCN'" inputmode="numeric" :disabled="busy" />
          <AppTextField v-model="editor.pci" label="物理小区 ID（PCI）" :placeholder="editor.rat === 'nr' ? '0–1007' : '0–503'" inputmode="numeric" :disabled="busy" />
        </template>
        <template v-if="!physical">
          <SettingsRow label="锁定时段">
            <template #default="{labelId}">
              <AppSelect v-model="editor.period" :labelledby="labelId" :options="periodOptions" :disabled="busy" @update:model-value="invalid = ''" />
            </template>
          </SettingsRow>
          <template v-if="editor.period === 'timed'">
            <div class="lock-choices" role="group" :aria-label="t('重复日期')">
              <AppButton v-for="(day,i) in days" :key="i" variant="secondary" :aria-pressed="editor.days.includes(i+1)" :disabled="busy" @click="toggleDay(editor,i+1)">{{ t(day) }}</AppButton>
            </div>
            <div class="lock-pair">
              <AppTextField v-model="editor.start" label="开始时间" placeholder="HH:MM" :disabled="busy" />
              <AppTextField v-model="editor.finish" label="结束时间" placeholder="HH:MM" :disabled="busy" />
            </div>
            <p class="lock-note">{{ t('按设备本地时间执行。结束时间早于开始时间时，次日结束。') }}</p>
          </template>
          <p v-if="identity" class="lock-note">{{ t('仅匹配断网扫描中唯一对应的小区。无法匹配时保留规则。') }}</p>
          <p v-else-if="!editor.arfcn && !editor.band" class="lock-note">{{ t('只填 PCI 时，需匹配唯一的扫描结果才能生效。') }}</p>
        </template>
        <p v-if="dialogError" role="alert" class="lock-note lock-error">{{ errorText(dialogError) }}</p>
      </div>
      <template #footer>
        <AppButton variant="secondary" :disabled="busy" @click="editor = undefined">{{ t('取消') }}</AppButton>
        <AppButton :disabled="!writable || stale" @click="save">{{ t(physical && !config?.physical[editor.rat].enabled ? '保存并开启' : '保存') }}</AppButton>
      </template>
    </AppModal>
    <AppModal v-if="modal" :busy="busy" :title="modal.kind === 'offline' ? '断网扫描全部小区' : modal.kind === 'legacy' ? '解除锁定' : '删除小区'" @close="modal = undefined">
      <p>{{ modal.kind === 'offline' ? t('扫描期间蜂窝网络会断开，远程管理可能中断。是否继续？') :
            modal.kind === 'legacy' ? t('是否解除原有单小区锁定？') : t('是否删除 {name}？',{name:modal.text ?? ''}) }}</p>
      <p v-if="dialogError" role="alert" class="lock-error">{{ errorText(dialogError) }}</p>
      <template #footer>
        <AppButton variant="secondary" :disabled="busy" @click="modal = undefined">{{ t('取消') }}</AppButton>
        <AppButton :disabled="unavailable || stale" :variant="modal.kind === 'remove' ? 'danger' : 'primary'" @click="confirm">{{ t(modal.kind === 'remove' ? '删除' : '确认') }}</AppButton>
      </template>
    </AppModal>
  </div>
</template>
