<script setup lang="ts">
import { t, errorText, locale } from '../i18n'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import AppButton from '../components/AppButton.vue'
import { canonicalNumber, operationId, smsLength, smsRpc, validNumber, type Conversation, type SmsHistory, type SmsMessage, type SmsOperation, type SmsState } from '../composables/messagesRpc'
import { sessionUser } from '../composables/useAuth'
import { nativeId } from '../native/sms'
import '../styles/messages.css'

const state = ref<SmsState>(), selected = ref(''), composing = ref(false), recipient = ref(''), query = ref('')
const rows = ref<SmsMessage[]>([]), drafts = ref<Record<string, string>>({}), loading = ref(true), error = ref(''), historyBusy = ref(false), hasMore = ref(false)
const messageList = ref<HTMLElement>(), composer = ref<HTMLTextAreaElement>(), numberInput = ref<HTMLInputElement>(), confirmDialog = ref<HTMLDialogElement>()
const deleteTarget = ref<Conversation>(), deleteOperation = ref<SmsOperation>(), retrying = ref('')
const menu = ref<{ address: string; x: number; y: number }>(), menuPanel = ref<HTMLElement>(), menuButton = ref<HTMLButtonElement>()
const busy = ref(false)
const smscDialog = ref<HTMLDialogElement>(), smscValue = ref(''), smscBusy = ref(false)
function showSmsc() { smscValue.value = state.value?.smsc || ''; smscDialog.value?.showModal() }
async function saveSmsc() {
  if (!state.value || !validNumber(smscValue.value) || smscBusy.value) return
  error.value='本机短信中心只支持读取'
  smscDialog.value?.close()
}
const pending = ref<string>()
const storageKey = 'rg500l-webui:sms-operation:' + sessionUser.value
let readCard = true, deleteRevision: number | undefined
let mounted = true, generation = 0, polling = false, timer: ReturnType<typeof setTimeout> | undefined
let held: ReturnType<typeof setTimeout> | undefined, down = { x: 0, y: 0 }, suppressed = 0, menuOrigin: HTMLElement | undefined
let lastHistory = '', observedSim = '', resolving = false
const draftKey = computed(() => composing.value ? 'new' : selected.value)
const draft = computed({ get: () => drafts.value[draftKey.value] || '', set: value => { drafts.value[draftKey.value] = value } })
const address = computed(() => canonicalNumber(composing.value ? recipient.value : selected.value))
const length = computed(() => smsLength(draft.value))
const chatOpen = computed(() => composing.value || !!selected.value)
const conversations = computed(() => [...(state.value?.conversations || [])].sort((a, b) => (b.timestamp ?? -Infinity) - (a.timestamp ?? -Infinity) || b.sequence - a.sequence))
const filtered = computed(() => conversations.value.filter(c => (c.address + c.preview).toLowerCase().includes(query.value.toLowerCase())))
const canSend = computed(() => state.value?.can_send && validNumber(address.value) && length.value.valid && !busy.value && !pending.value)
const serviceText = computed(() => state.value?.available && !state.value.can_send ? '本账号或设备策略不允许发送短信' : ({ loading: '正在读取短信…', no_sim: '未检测到 SIM 卡', unsupported: '短信接口不可用', unavailable: '短信服务暂不可用', storage_error: '短信存储不可用' }[state.value?.state || 'loading'] || ''))
function time(value:number|null,full=false) {
  if(value===null)return '—'
  const date = new Date(value), today = new Date()
  return full ? date.toLocaleString(locale.value, { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }) :
    date.toDateString() === today.toDateString() ? date.toLocaleTimeString(locale.value, { hour: '2-digit', minute: '2-digit', hour12: false }) : date.toLocaleDateString(locale.value, { month: 'numeric', day: 'numeric' })
}
function status(message: SmsMessage) { return { queued: '等待发送', sending: '正在发送', sent: '已发送', failed: '发送失败', unknown: '发送结果待确认', received: '' }[message.status] }
function failure(cause: unknown) { if (mounted) error.value = cause instanceof Error ? cause.message : '暂时无法连接短信服务' }
function remember(id?:string) {
  if(id) sessionStorage.setItem(storageKey,id)
  else sessionStorage.removeItem(storageKey)
  pending.value=id
}
async function scrollBottom(force = false) {
  const list = messageList.value, near = !list || list.scrollHeight - list.scrollTop - list.clientHeight < 100
  await nextTick(); if (messageList.value && (force || near)) messageList.value.scrollTop = messageList.value.scrollHeight
}
async function history(force = false) {
  if (!selected.value || composing.value || !state.value?.sim) return
  const key = `${state.value.instance}:${state.value.sim}:${selected.value}:${state.value.revision}`
  if (!force && key === lastHistory) return
  const epoch = generation, target = selected.value, sim = state.value.sim
  const result = await smsRpc<SmsHistory>('history', { sim, address: target })
  if (!mounted || epoch !== generation || sim !== state.value?.sim || target !== selected.value) return
  const atBottom = !messageList.value || messageList.value.scrollHeight - messageList.value.scrollTop - messageList.value.clientHeight < 100
  const ids = new Set(result.messages.map(m => m.id)), oldest = result.messages[0]?.timestamp ?? Infinity
  const older = rows.value.filter(m => (m.timestamp ?? -Infinity) < oldest && !ids.has(m.id))
  rows.value = [...older, ...result.messages]; hasMore.value = result.has_more && !older.length ? true : hasMore.value && !!older.length
  lastHistory = key
  if (atBottom) await scrollBottom(true)
  const unread = result.messages.filter(m => m.unread).map(m => m.id)
  if (unread.length && !document.hidden) await smsRpc('mark_read', { sim, address: target, ids: unread })
}
async function older() {
  if (!state.value || !rows.value[0] || historyBusy.value) return
  historyBusy.value = true
  const epoch = generation, previousHeight = messageList.value?.scrollHeight || 0
  try {
    const result = await smsRpc<SmsHistory>('history', { sim: state.value.sim, address: selected.value, before: rows.value[0].id })
    if (epoch !== generation || !mounted) return
    rows.value = [...result.messages, ...rows.value]; hasMore.value = result.has_more
    await nextTick(); if (messageList.value) messageList.value.scrollTop += messageList.value.scrollHeight - previousHeight
  } catch (cause) { failure(cause) } finally { historyBusy.value = false }
}
async function resolvePending(manual?:Event) {
  const id=pending.value
  if(!id || resolving || busy.value)return
  resolving=true
  try {
    const op=await smsRpc<SmsOperation>('operation',{operation_id:id})
    if(!mounted || pending.value!==id)return
    if(op.status==='done'||op.status==='failed') { remember(); error.value=op.status==='done'?'基带已接受发送请求':'发送未完成，请核对发送记录' }
    else if(op.status==='unknown') throw new Error('发送结果未知')
  } catch(cause) {
    if(mounted){failure(cause);error.value+='。已保留操作号，仅查询结果。'
      if(manual && window.confirm('无法确认此前发送结果。放弃此操作号后，再次发送可能重复计费。确定放弃跟踪？')) remember()
    }
  } finally {resolving=false}
}
async function poll() {
  if(polling || !mounted || document.hidden)return
  clearTimeout(timer);polling=true
  try {
    await resolvePending()
    const withCard=readCard;readCard=false
    const next=await smsRpc<SmsState>('state',{read_card:withCard})
    if(!mounted)return
    if(next.instance!==observedSim){observedSim=next.instance;generation++;lastHistory=''}
    state.value=next;loading.value=false;if(next.read_warning && !pending.value)error.value=next.read_warning;await history()
  }catch(cause){if(mounted){loading.value=false;failure(cause)}}
  finally{polling=false;if(mounted&&!document.hidden)timer=setTimeout(poll,pending.value?5000:30000)}
}
async function select(item: Conversation) {
  if (Date.now() < suppressed) return
  menu.value = undefined; selected.value = item.address; composing.value = false; rows.value = []; hasMore.value = false; generation++; lastHistory = ''
  historyBusy.value = true
  try { await history(true); await scrollBottom(true) } catch (cause) { failure(cause) } finally { historyBusy.value = false }
}
async function create() { generation++; menu.value = undefined; composing.value = true; selected.value = ''; recipient.value = ''; rows.value = []; await nextTick(); numberInput.value?.focus() }
function back() { generation++; composing.value = false; selected.value = ''; rows.value = []; menu.value = undefined }
async function submit(message?: SmsMessage) {
  if (!state.value?.can_send || busy.value || pending.value || (message ? message.status !== 'failed' : !canSend.value)) return
  const target=message?.address || address.value, body=message?.body || draft.value, length=smsLength(body)
  if(!length.valid || !validNumber(target))return
  if(!window.confirm('向 '+target+' 发送 '+length.parts+' 段短信？运营商可能分段计费。'))return
  const key=draftKey.value
  busy.value=true;error.value=''
  try {
    const gen=await smsRpc<{generation:number;boot:string}>('generation')
    if(!mounted)return
    const id=operationId(gen.generation,gen.boot)
    remember(id)
    if(message)retrying.value=message.id
    await smsRpc('send',{operation_id:id,address:target,body})
    if(mounted){if(drafts.value[key]===body)drafts.value[key]='';selected.value=target;composing.value=false;lastHistory=''}
  }catch(cause){failure(cause)}
  finally{busy.value=false;retrying.value='';if(mounted){await poll();await nextTick();if(!message)composer.value?.focus()}}
}
function keyboardSend(event: KeyboardEvent) { if (event.key === 'Enter' && (event.ctrlKey || event.metaKey) && !event.isComposing) { event.preventDefault(); void submit() } }
function closeMenu(restore = false) { menu.value = undefined; if (restore) menuOrigin?.focus() }
async function context(item: Conversation | undefined, x: number, y: number, origin?: HTMLElement) {
  if (!item) return
  cancelHold(); menuOrigin = origin; menu.value = { address: item.address, x, y }
  await nextTick()
  if (!menu.value || !menuPanel.value) return
  const viewport = window.visualViewport
  const viewportLeft = viewport?.offsetLeft ?? 0, viewportTop = viewport?.offsetTop ?? 0
  const frame = document.querySelector('.sms-page')?.getBoundingClientRect()
  const left = Math.max(viewportLeft + 16, (frame?.left ?? viewportLeft) + 16)
  const right = Math.min(viewportLeft + (viewport?.width ?? innerWidth) - 16, (frame?.right ?? innerWidth) - 16)
  const bottom = viewportTop + (viewport?.height ?? innerHeight) - 16
  menuPanel.value.style.maxWidth = Math.max(0, right - left) + 'px'
  menuPanel.value.style.maxHeight = Math.max(0, bottom - viewportTop - 16) + 'px'
  // Measure the actual menu, including translated/zoomed text, before clamping.
  menu.value.x = Math.max(left, Math.min(x, right - menuPanel.value.offsetWidth))
  menu.value.y = Math.max(viewportTop + 16, Math.min(y, bottom - menuPanel.value.offsetHeight))
  menuButton.value?.focus({ preventScroll: true })
}
function contextEvent(event: MouseEvent, item: Conversation | undefined) { event.preventDefault(); void context(item, event.clientX, event.clientY, event.currentTarget as HTMLElement) }
function resizeMenu() { cancelHold(); closeMenu() }
function cancelHold() { if (held) clearTimeout(held); held = undefined }
function press(event: PointerEvent, item: Conversation) {
  cancelHold(); if (event.pointerType === 'mouse' || !event.isPrimary) return
  down = { x: event.clientX, y: event.clientY }; const origin = event.currentTarget as HTMLElement
  held = setTimeout(() => { suppressed = Date.now() + 800; void context(item, down.x, down.y, origin) }, 500)
}
function move(event: PointerEvent) { if (Math.hypot(event.clientX - down.x, event.clientY - down.y) > 10) cancelHold() }
function menuKey(event: KeyboardEvent, item: Conversation) {
  if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) { event.preventDefault(); const element = event.currentTarget as HTMLElement, r = element.getBoundingClientRect(); void context(item, r.left + 36, r.top + 32, element) }
}
async function askDelete() {
  deleteTarget.value = conversations.value.find(c => c.address === menu.value?.address)
  deleteRevision=state.value?.revision
  closeMenu(); await nextTick(); if (deleteTarget.value) confirmDialog.value?.showModal()
}
async function remove() {
  if (!deleteTarget.value || !state.value || busy.value || pending.value) return
  const target=deleteTarget.value
  if(!window.confirm('删除已显示的本地会话，并按原始指纹删除该会话对应的卡上记录？'))return
  busy.value=true;confirmDialog.value?.close();deleteTarget.value=undefined
  try {await smsRpc('delete',{address:target.address,count:target.count,revision:deleteRevision});rows.value=[];selected.value='';generation++;lastHistory=''}
  catch(cause){failure(cause)}finally{busy.value=false;readCard=true;await poll()}
}
function outside(event: PointerEvent) { if (!(event.target as Element).closest('.sms-menu')) closeMenu() }
function escape(event: KeyboardEvent) {
  if (menu.value && (event.key === 'Escape' || event.key === 'Tab')) closeMenu(true)
}
function visibility() { if (!document.hidden) { clearTimeout(timer); void poll() } }
watch(draft, async () => { await nextTick(); if (composer.value) { composer.value.style.height = 'auto'; composer.value.style.height = Math.min(composer.value.scrollHeight, parseFloat(getComputedStyle(composer.value).maxHeight)) + 'px' } })
onMounted(() => {
  try { const id=sessionStorage.getItem(storageKey);if(id && nativeId.test(id))pending.value=id } catch { /* A paid submission requires usable tab storage. */ }
  void poll(); document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape); document.addEventListener('visibilitychange', visibility); window.addEventListener('resize', resizeMenu); window.visualViewport?.addEventListener('resize', resizeMenu)
})
onBeforeUnmount(() => { mounted = false; generation++; clearTimeout(timer); cancelHold(); document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); document.removeEventListener('visibilitychange', visibility); window.removeEventListener('resize', resizeMenu); window.visualViewport?.removeEventListener('resize', resizeMenu) })
</script>

<template>
  <section class="sms-page" :class="{ 'sms-page--chat': chatOpen }" :aria-label="t('短信')">
    <aside class="sms-sidebar" :aria-label="t('会话列表')">
      <div class="sms-heading"><h2>{{ t('短信') }} <span v-if="conversations.length">{{ conversations.length }}</span></h2>
        <button class="sms-icon-button sms-new" :aria-label="t('新建短信')" :title="t('新建短信')" :disabled="loading || !state?.available" @click="create"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13.5 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-7.5M16 3l5 5M10 14l1-4L18 3a2 2 0 0 1 3 3l-7 7-4 1Z" /></svg></button>
      </div>
      <label class="sms-search"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="10" cy="10" r="6" /><path d="m15 15 5 5" /></svg><input v-model="query" type="search" :placeholder="t('搜索')" :aria-label="t('搜索会话')" /></label>
      <p v-if="serviceText" class="sms-service" role="status">{{ t(serviceText) }}</p>
      <div class="sms-threads" @scroll="cancelHold">
        <p v-if="loading" class="sms-list-empty">{{ t('正在读取…') }}</p><p v-else-if="!filtered.length" class="sms-list-empty">{{ query ? t('没有匹配的会话') : t('暂无短信') }}</p>
        <button v-for="item in filtered" :key="item.address" type="button" class="sms-thread" :class="{ 'is-selected': !composing && selected === item.address }"
          :aria-current="!composing && selected === item.address ? 'true' : undefined" :aria-label="item.unread ? t('{address}，未读 {count} 条', { address: item.address, count: item.unread }) : item.address" aria-haspopup="menu"
          @click="select(item)" @contextmenu="contextEvent($event, item)" @pointerdown="press($event, item)" @pointermove="move" @pointerup="cancelHold" @pointercancel="cancelHold" @pointerleave="cancelHold" @keydown="menuKey($event, item)">
          <span class="sms-avatar"><AppIcon name="person" :size="25" /><span v-if="item.unread" class="sms-unread-dot" /></span>
          <span class="sms-thread-copy"><span class="sms-thread-top"><strong>{{ item.address }}</strong><time :datetime="item.timestamp === null ? undefined : new Date(item.timestamp).toISOString()">{{ time(item.timestamp) }}</time></span><span class="sms-preview"><span v-if="item.last_status === 'failed'" class="sms-failed-label">{{ t('发送失败 ·') }} </span>{{ item.preview }}</span></span>
        </button>
      </div>
      <div class="sms-sidebar-foot"><button v-if="state?.smsc_supported" type="button" @click="showSmsc">{{ t('短信中心') }}</button><span v-if="state?.storage_full" role="status">{{ t('SIM 短信存储已满') }}</span><span v-if="state?.capacity">{{ t('存储') }} {{ state.used }} / {{ state.capacity }}</span><span v-if="deleteOperation" role="status">{{ t('正在删除…') }}</span></div>
    </aside>
    <div class="sms-chat">
      <div v-if="!chatOpen" class="sms-welcome"><span class="sms-empty-icon"><AppIcon name="message" :size="38" /></span><h3>{{ conversations.length ? t('选择一个会话') : t('暂无短信') }}</h3><AppButton v-if="state?.available" variant="secondary" @click="create">{{ t('新建短信') }}</AppButton></div>
      <template v-else>
        <header class="sms-chat-heading"><button class="sms-icon-button sms-back" :aria-label="t('返回会话列表')" @click="back"><AppIcon name="back" :size="21" /></button>
          <label v-if="composing" class="sms-recipient"><span>{{ t('收件人') }}</span><input ref="numberInput" v-model="recipient" type="tel" inputmode="tel" autocomplete="tel" :placeholder="t('手机号码')" :aria-label="t('收件人号码')" :disabled="!!pending" /></label>
          <div v-else class="sms-recipient-title"><span class="sms-small-avatar"><AppIcon name="person" :size="19" /></span><h3>{{ selected }}</h3></div>
          <button v-if="!composing" class="sms-icon-button sms-more" :aria-label="t('会话操作')" aria-haspopup="menu" @click="contextEvent($event, conversations.find(c => c.address === selected))"><span aria-hidden="true">•••</span></button>
        </header>
        <div ref="messageList" class="sms-messages" role="log" :aria-label="t('短信记录')" aria-live="polite" aria-relevant="additions text">
          <button v-if="hasMore" class="sms-older" :disabled="historyBusy" @click="older">{{ historyBusy ? t('正在读取…') : t('更早的短信') }}</button>
          <p v-if="historyBusy && !rows.length" class="sms-list-empty">{{ t('正在读取…') }}</p><p v-else-if="!rows.length" class="sms-list-empty">{{ t('暂无短信') }}</p>
          <template v-for="(message, index) in rows" :key="message.id">
            <div v-if="index === 0 || message.timestamp !== null && message.timestamp - (rows[index - 1].timestamp ?? 0) > 300000" class="sms-date">{{ time(message.timestamp, true) }}</div>
            <div class="sms-message" :class="{ 'is-outgoing': message.direction === 'outgoing', 'is-failed': message.status === 'failed' }" :data-message-id="message.id" :data-status="message.status">
              <div class="sms-bubble-row"><button v-if="message.status === 'failed'" class="sms-retry" :disabled="!!pending || !state?.available || !!retrying" :aria-label="t('重新发送这条短信')" :title="errorText(message.error) || t('重新发送这条短信')" @click="submit(message)">!</button><div class="sms-bubble">{{ message.body }}</div></div>
              <span v-if="message.direction === 'outgoing'" class="sms-message-status"><span v-if="['queued', 'sending'].includes(message.status) || retrying === message.id" class="sms-spinner" />{{ retrying === message.id ? t('正在重试') : t(status(message)) }}<template v-if="(message.segments || 1) > 1"> · {{ message.sent_parts || 0 }} / {{ message.segments }}</template></span>
              <span v-else-if="message.incomplete" class="sms-message-status">{{ t('正在接收剩余内容…') }}</span>
            </div>
          </template>
        </div>
        <form class="sms-compose" @submit.prevent="submit()"><div class="sms-compose-field"><textarea ref="composer" v-model="draft" rows="1" :placeholder="t('短信')" :aria-label="t('短信内容')" :disabled="!!pending && !retrying" @keydown="keyboardSend" /><button type="submit" class="sms-send" :disabled="!canSend" :aria-label="t('发送短信')"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5m-6 6 6-6 6 6" /></svg></button></div><div class="sms-compose-caption"><span v-if="pending" role="status">{{ t('确认中…') }}</span><span v-else-if="!state?.available">{{ t(serviceText) || t('暂时无法发送') }}</span><span v-else-if="draft && !length.valid">{{ length.tooLong ? t('短信内容过长，最多支持 8 段') : t('含不支持的字符') }}</span><span v-else /><span :class="{ 'is-over': !length.valid && !!draft }">{{ length.used }} / {{ length.limit }}<template v-if="length.parts > 1"> · {{ t('{count} 段', { count: length.parts }) }}</template></span></div></form>
      </template>
    </div>
    <div v-if="error" class="sms-feedback is-error" role="alert"><span>{{ errorText(error) }}</span><button v-if="pending" @click="resolvePending">{{ t('重试连接') }}</button><button v-else :aria-label="t('关闭提示')" @click="error = ''"><AppIcon name="close" :size="14" /></button></div>
    <dialog ref="smscDialog" class="sms-confirm"><h2>{{ t('短信中心') }}</h2><input v-model="smscValue" :readonly="!state?.smsc_writable" class="text-field__input" type="tel" :aria-label="t('短信中心号码')" maxlength="21" /><div class="sms-confirm-actions"><AppButton variant="secondary" :disabled="smscBusy" @click="smscDialog?.close()">{{ t('取消') }}</AppButton><AppButton :disabled="smscBusy || !state?.smsc_writable || !validNumber(smscValue)" @click="saveSmsc">{{ t('保存') }}</AppButton></div></dialog>
    <Teleport to="body"><Transition name="sms-popup"><div v-if="menu" ref="menuPanel" class="sms-menu" role="menu" :aria-label="t('会话操作')" :style="{ left: menu.x + 'px', top: menu.y + 'px' }" @keydown.esc.prevent="closeMenu(true)"><button ref="menuButton" role="menuitem" :disabled="!!pending || !!deleteOperation" @click="askDelete"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7" /></svg>{{ t('删除会话') }}</button></div></Transition></Teleport>
    <dialog ref="confirmDialog" class="sms-confirm" aria-labelledby="sms-delete-title" @close="deleteTarget = undefined"><form method="dialog"><h3 id="sms-delete-title">{{ t('删除会话？') }}</h3><p>{{ t('{address} · {count} 条短信', { address: deleteTarget?.address || '', count: deleteTarget?.count || 0 }) }}</p><div><AppButton variant="secondary" @click="confirmDialog?.close()">{{ t('取消') }}</AppButton><AppButton class="sms-danger" :disabled="busy" @click="remove">{{ t('删除') }}</AppButton></div></form></dialog>
  </section>
</template>
