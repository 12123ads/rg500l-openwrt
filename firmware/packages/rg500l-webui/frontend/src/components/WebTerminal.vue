<script setup lang="ts">
import { tokenColor } from '../composables/designTokens'
import { t, errorText, locale } from '../i18n'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Terminal } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'
import '../styles/terminal.css'
import AppButton from './AppButton.vue'
import { native, section } from '../native/core'

const props = defineProps<{ kind: 'shell' | 'at' }>()
const host = ref<HTMLDivElement>(), panel = ref<HTMLElement>(), pasteInput = ref<HTMLTextAreaElement>()
const title = computed(() => props.kind === 'at' ? 'AT 调试' : 'TTYD')
const state = ref('正在连接'), connected = ref(false), error = ref(''), expanded = ref(false), pasteOpen = ref(false), pasteText = ref('')
const clipboardMode = ref<'paste' | 'copy'>('paste')
let term: Terminal, fit: FitAddon, resizeObserver: ResizeObserver, themeObserver: MutationObserver
let active=true,generation=0,fitting=false,socket:WebSocket|undefined
let requestController = new AbortController(), resizeTimer: ReturnType<typeof setTimeout> | undefined
let themeFrame = 0
const encoder = new TextEncoder()
const shortcuts = [
  { label: 'Ctrl+C', data: '\x03', title: '中断当前命令' }, { label: 'Ctrl+V', data: '', title: '粘贴' },
  { label: 'Ctrl+X', data: '\x18', title: '发送 Ctrl+X' }, { label: 'Tab', data: '\t', title: '补全' },
  { label: 'Esc', data: '\x1b', title: '退出当前操作' }, { label: 'Ctrl+D', data: '\x04', title: '发送 EOF' },
  { label: 'Ctrl+L', data: '\x0c', title: '刷新终端' }, { label: '↑', data: '\x1b[A', title: '上一条 / 向上' },
  { label: '↓', data: '\x1b[B', title: '下一条 / 向下' }, { label: '←', data: '\x1b[D', title: '向左' },
  { label: '→', data: '\x1b[C', title: '向右' }, { label: 'Enter', data: '\r', title: '回车' },
]
function theme() {
  cancelAnimationFrame(themeFrame)
  if (!active || !term) return
  const get = tokenColor
  term.options.theme = { background: get('--surface'), foreground: get('--text'), cursor: get('--accent'), cursorAccent: get('--surface'),
    selectionBackground: get('--accent-soft'), selectionForeground: get('--text'),
    black: get('--text-tertiary'), red: get('--danger-text'), green: get('--success-text'), yellow: get('--warning-text'),
    blue: get('--accent-text'), magenta: get('--terminal-magenta'), cyan: get('--terminal-cyan'), white: get('--text'),
    brightBlack: get('--text-secondary'), brightRed: get('--danger-text'), brightGreen: get('--success-text'), brightYellow: get('--warning-text'),
    brightBlue: get('--accent'), brightMagenta: get('--terminal-magenta'), brightCyan: get('--terminal-cyan'), brightWhite: get('--text') }

  if (document.documentElement.dataset.appearanceTransition === 'fade' && !document.hidden) themeFrame = requestAnimationFrame(theme)
}
function send(data:string){
  if(!connected.value || socket?.readyState!==WebSocket.OPEN)return
  socket.send(new Blob(['0',encoder.encode(data)]))
}
function closeSession(){socket?.close();socket=undefined}
async function connect(){
  const epoch=++generation
  requestController.abort();requestController=new AbortController()
  closeSession();connected.value=false;term.reset();state.value='正在连接';error.value=''
  try {
    if(props.kind==='at')throw new Error('本机未提供网页任意 AT 指令通道')
    const [config,service]=await Promise.all([section('ttyd'),native('rc','list',{name:'ttyd'})])
    if(!active || epoch!==generation)return
    const row=Object.values(config).find(v=>v['.type']==='ttyd' && v.enable==='1')
    if(!row || !service.ttyd?.running)throw new Error('本机终端服务未启用')
    const url=row.url_override?new URL(row.url_override,location.href):new URL((row.ssl==='1'?'https:':'http:')+'//'+location.hostname+':'+(row.port??7681))
    if(url.origin!==location.origin)throw new Error('终端服务与此页面端口不同，无法建立同源连接')
    url.pathname=url.pathname.replace(/\/$/,'')+'/';url.search='';url.hash=''
    const response=await fetch(new URL('token',url),{credentials:'same-origin',cache:'no-store',signal:requestController.signal})
    if(!response.ok)throw new Error('终端认证未通过')
    const token=(await response.json()).token
    if(!active || epoch!==generation)return
    const endpoint=new URL('ws',url);endpoint.protocol=url.protocol==='https:'?'wss:':'ws:'
    const ws=new WebSocket(endpoint,'tty');socket=ws;ws.binaryType='arraybuffer'
    ws.onopen=()=>{if(epoch===generation && active)ws.send(JSON.stringify({AuthToken:token??'',columns:term.cols,rows:term.rows}))}
    ws.onmessage=e=>{
      if(epoch!==generation || !active)return
      const bytes=new Uint8Array(e.data)
      if(bytes[0]===48){term.write(bytes.subarray(1));connected.value=true;state.value='已连接'}
    }
    ws.onerror=()=>{if(active && epoch===generation)error.value='无法连接终端服务'}
    ws.onclose=()=>{if(active && epoch===generation){connected.value=false;state.value='会话已结束'}}
  }catch(e){if(active && epoch===generation){state.value='无法连接';error.value=e instanceof Error?e.message:'终端服务不可用'}}
}
function dimensions() {
  if (!host.value || fitting) return
  fitting = true
  requestAnimationFrame(() => {
    if (!active) return
    const box = host.value!.getBoundingClientRect(), visual = window.visualViewport
    // A clipboard field can scroll the document while it receives focus. Keep
    // the normal panel anchored to its document position so that scroll does
    // not enlarge the terminal and create a resize/scroll feedback loop.
    const bottom = visual ? visual.height + (expanded.value ? visual.offsetTop : 0) : innerHeight
    const top = Math.max(0, box.top + (expanded.value ? 0 : window.scrollY))
    const footer = panel.value?.querySelector('.terminal-shortcuts')?.getBoundingClientRect().height || 100
    const available = Math.max(128, bottom - top - footer - 24)
    host.value!.style.height = `${Math.min(expanded.value ? available : 640, available)}px`
    try { fit.fit() } finally { fitting = false }
    clearTimeout(resizeTimer)
    resizeTimer = setTimeout(() => {
      if (!connected.value) return
      if(socket?.readyState===WebSocket.OPEN)socket.send('1'+JSON.stringify({columns:term.cols,rows:term.rows}))
    }, 80)
  })
}
async function openPaste() { clipboardMode.value = 'paste'; pasteOpen.value = true; pasteText.value = ''; await nextTick(); pasteInput.value?.focus() }
async function pasteClipboard() {
  try {
    if (!navigator.clipboard?.readText) { await openPaste(); return }
    const text = await navigator.clipboard.readText(); term.paste(text); term.focus()
  } catch { await openPaste() }
}
function pasteConfirm() { term.paste(pasteText.value); pasteOpen.value = false; pasteText.value = ''; term.focus() }
async function copy() {
  const selected = term.getSelection()
  if (!selected) {
    const buffer = term.buffer.active, lines: string[] = []
    for (let i = 0; i < buffer.length; i++) lines.push(buffer.getLine(i)?.translateToString(true) || '')
    clipboardMode.value = 'copy'; pasteText.value = lines.join('\n').trimEnd(); pasteOpen.value = true
    await nextTick(); pasteInput.value?.focus(); pasteInput.value?.select(); return
  }
  try { await navigator.clipboard.writeText(selected) }
  catch {
    clipboardMode.value = 'copy'; pasteText.value = selected; pasteOpen.value = true; await nextTick(); pasteInput.value?.focus(); pasteInput.value?.select()
  }
}
function press(key: typeof shortcuts[number]) { if (key.label === 'Ctrl+V') void pasteClipboard(); else { send(key.data); term.focus() } }
function holdMouseFocus(event: PointerEvent) {
  // WebKit suppresses the following touch click if pointerdown is cancelled.
  if (event.pointerType === 'mouse') event.preventDefault()
}
function toggleExpanded() { expanded.value = !expanded.value; nextTick(dimensions) }
function keydown(event: KeyboardEvent) { if (event.key === 'Escape' && pasteOpen.value) { pasteOpen.value = false; term.focus() } }
function pagehide() { ++generation; connected.value = false; requestController.abort(); closeSession() }
function pageshow(event: PageTransitionEvent) { if (event.persisted) void connect() }
function localizeTerminal() {
  Terminal.strings.promptLabel = t('终端输入')
  Terminal.strings.tooMuchOutput = t('部分输出未朗读')
  term?.textarea?.setAttribute('aria-label', t(title.value) + ' · ' + t('终端输入'))
}
watch(locale, localizeTerminal)
onMounted(async () => {
  localizeTerminal()
  term = new Terminal({ fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace', fontSize: 16, lineHeight: 1.5, minimumContrastRatio: 4.5,
    cursorBlink: !matchMedia('(prefers-reduced-motion: reduce)').matches, scrollback: 3000, screenReaderMode: true,
    allowProposedApi: false, allowTransparency: false, convertEol: false })
  fit = new FitAddon(); term.loadAddon(fit); term.open(host.value!); theme(); term.onData(send)
  term.attachCustomKeyEventHandler(event => {
    if (event.type !== 'keydown') return true
    if (event.key === 'Tab' && event.shiftKey && !event.ctrlKey && !event.altKey && !event.metaKey) {
      event.preventDefault()
      panel.value?.querySelector<HTMLButtonElement>('.terminal-actions button')?.focus()
      return false
    }
    if ((event.metaKey && ['c', 'v', 'x'].includes(event.key.toLowerCase())) || (event.ctrlKey && event.shiftKey && ['C', 'V'].includes(event.key))) return false
    return true
  })
  const inputNode = term.textarea
  if (inputNode) { inputNode.setAttribute('aria-label', t(title.value) + ' · ' + t('终端输入')); inputNode.setAttribute('autocapitalize', 'off'); inputNode.setAttribute('autocomplete', 'off'); inputNode.setAttribute('autocorrect', 'off'); inputNode.spellcheck = false }
  resizeObserver = new ResizeObserver(dimensions); resizeObserver.observe(panel.value!)
  themeObserver = new MutationObserver(theme); themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'style', 'class'] })
  window.addEventListener('39wrt-appearance-settled', theme)
  window.addEventListener('resize', dimensions); window.visualViewport?.addEventListener('resize', dimensions)
  window.addEventListener('pagehide', pagehide); window.addEventListener('pageshow', pageshow); window.addEventListener('keydown', keydown)
  await nextTick(); dimensions(); requestAnimationFrame(() => { if (active) void connect() })
})
onBeforeUnmount(() => {
  active = false; ++generation; connected.value = false; requestController.abort(); closeSession(); clearTimeout(resizeTimer)
  resizeObserver?.disconnect(); themeObserver?.disconnect(); term?.dispose()
  cancelAnimationFrame(themeFrame);window.removeEventListener('39wrt-appearance-settled', theme)
  window.removeEventListener('resize', dimensions); window.visualViewport?.removeEventListener('resize', dimensions)
  window.removeEventListener('pagehide', pagehide); window.removeEventListener('pageshow', pageshow); window.removeEventListener('keydown', keydown)
})
</script>
<template>
  <section ref="panel" class="web-terminal" :class="{ 'web-terminal--expanded': expanded }" :aria-label="t(title)">
    <header class="terminal-toolbar">
      <div class="terminal-heading"><strong>{{ t(title) }}</strong><span class="terminal-state" role="status"><i :class="{ 'is-connected': connected }" />{{ t(state) }}</span></div>
      <div class="terminal-actions">
        <AppButton variant="secondary" @click="copy">{{ t('复制') }}</AppButton>
        <AppButton variant="secondary" :disabled="!connected" @click="pasteClipboard">{{ t('粘贴') }}</AppButton>
        <AppButton variant="secondary" :disabled="!connected" @click="term.clear(); term.focus()">{{ t('清屏') }}</AppButton>
        <AppButton v-if="!connected && state !== '正在连接'" variant="secondary" @click="connect">{{ t('重新连接') }}</AppButton>
        <AppButton variant="secondary" :aria-pressed="expanded" @click="toggleExpanded">{{ expanded ? t('收起') : t('展开') }}</AppButton>
      </div>
    </header>
    <div ref="host" class="terminal-screen" />
    <div class="terminal-shortcuts" role="toolbar" :aria-label="t('终端快捷键')">
      <button v-for="key in shortcuts" :key="key.label" type="button" :aria-label="key.label + ', ' + t(key.title)"
        :disabled="!connected" @pointerdown="holdMouseFocus" @click="press(key)">{{ key.label }}</button>
      <button type="button" :disabled="!connected" @click="term.focus()">{{ t('键盘') }}</button>
    </div>
    <Transition name="terminal-message"><p v-if="error" class="terminal-error" role="alert">{{ errorText(error) }}</p></Transition>
    <Transition name="terminal-message">
      <div v-if="pasteOpen" class="terminal-paste">
        <label for="terminal-paste-input">{{ clipboardMode === 'paste' ? t('粘贴内容') : t('复制内容') }}</label>
        <textarea id="terminal-paste-input" ref="pasteInput" v-model="pasteText" :readonly="clipboardMode === 'copy'" rows="3" spellcheck="false" autocapitalize="off" />
        <div class="terminal-actions"><AppButton variant="secondary" @click="pasteOpen = false; term.focus()">{{ clipboardMode === 'paste' ? t('取消') : t('关闭窗口') }}</AppButton><AppButton v-if="clipboardMode === 'paste'" :disabled="!pasteText || !connected" @click="pasteConfirm">{{ t('发送到终端') }}</AppButton></div>
      </div>
    </Transition>
  </section>
</template>
