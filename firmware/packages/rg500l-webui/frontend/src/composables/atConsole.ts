import { t } from '../i18n'
import type { Terminal, IMarker } from '@xterm/xterm'
import { decodeBytes, terminalRpc, terminalToken } from './terminalRpc'

type Job = { job_id: string; state: string; final_result: string; response_base64: string; error: string; outcome_unknown: boolean; truncated: boolean }
export function atConsole(term: Terminal, status: (text: string) => void, fail: (text: string) => void) {
  let active = true, busy = false, line: string[] = [], cursor = 0, history: string[] = [], historyAt = 0, draft = ''
  let escape = '', bracketedPaste = false, paste = '', jobId = '', cancelRequested = false
  let marker: IMarker | undefined
  const controller = new AbortController()
  const prompt = () => { marker?.dispose(); term.write('\r\x1b[2K\x1b[36mAT\x1b[0m> ', () => { if (active) marker = term.registerMarker(0) }) }
  // AT input has one editable line; responses are rendered only as text.
  const width = (value: string) => Array.from(value).reduce((n, c) => n + (/\p{Mark}/u.test(c) ? 0 : c.codePointAt(0)! > 0x1100 ? 2 : 1), 0)
  function redraw() {
    term.write('', () => {
      if (!active || busy) return
      const available = Math.max(1, term.cols - 5)
      let start = cursor, end = cursor
      while (start > 0 && width(line.slice(start - 1, cursor).join('')) < available) start--
      while (end < line.length && width(line.slice(start, end + 1).join('')) <= available) end++
      const row = marker && !marker.isDisposed ? marker.line - term.buffer.active.baseY : term.buffer.active.cursorY
      const position = row >= 0 && row < term.rows ? `\x1b[${row + 1};1H\x1b[J` : '\r\x1b[2K'
      const back = width(line.slice(cursor, end).join(''))
      term.write(position + '\x1b[36mAT\x1b[0m> ' + line.slice(start, end).join('') + (back ? `\x1b[${back}D` : ''))
    })
  }
  function insert(text: string) {
    const chars = Array.from(text.replace(/[\x00-\x1f\x7f]/g, ''))
    if (new TextEncoder().encode([...line, ...chars].join('')).length > 1021) { fail('AT 指令最多 1021 字节。'); return }
    line.splice(cursor, 0, ...chars); cursor += chars.length; redraw()
  }
  async function submit() {
    const command = line.join('').trim()
    if (!command) { term.write('\r\n'); prompt(); return }
    if (!/^at/i.test(command)) { term.write('\r\n' + t('指令须以 AT 开头') + '\r\n'); line = []; cursor = 0; prompt(); return }
    history = [...history.filter(item => item !== command), command].slice(-50); historyAt = history.length
    line = []; cursor = 0; draft = ''; busy = true; jobId = ''; cancelRequested = false; status('正在执行')
    marker?.dispose(); marker = undefined; term.write('\r\n')
    let consumed = 0
    const decoder = new TextDecoder()
    try {
      const info = await terminalRpc<{ instance_id: string; accepting: boolean }>('at.info', {}, controller.signal)
      if (!info.accepting) throw new Error('AT 通道等待响应')
      if (!active) return
      // Never retry submission: loss of acknowledgement does not mean not sent.
      let job = await terminalRpc<Job>('at.submit', { instance_id: info.instance_id, request_id: terminalToken(), command }, controller.signal)
      jobId = job.job_id
      while (active) {
        const bytes = decodeBytes(job.response_base64)
        if (bytes.length > consumed) {
          const text = decoder.decode(bytes.slice(consumed), { stream: true })
          term.write(text.replace(/\x1b/g, '␛').replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, '').replace(/\r?\n/g, '\r\n'))
          consumed = bytes.length
        }
        if (job.state !== 'queued' && job.state !== 'running') {
          if (job.state !== 'done') term.write(`\r\n${t(job.outcome_unknown ? '执行结果未确认' : cancelRequested ? '已取消' : '执行失败')}\r\n`)
          if (job.truncated) term.write('\r\n' + t('响应过长，已截断显示。') + '\r\n')
          break
        }
        status(job.state === 'queued' ? '等待执行' : '正在执行')
        await new Promise(resolve => setTimeout(resolve, 120))
        if (!active) break
        job = await terminalRpc<Job>('at.status', { job_id: jobId }, controller.signal)
      }
    } catch (error) {
      if (active) { term.write('\r\n' + t('连接中断或指令未完成，未重复发送。') + '\r\n'); fail(error instanceof Error ? error.message : 'AT 服务暂时不可用。') }
    } finally {
      busy = false; jobId = ''; if (active) { status('已连接'); term.write('\r\n'); prompt() }
    }
  }
  function cancel() {
    if (busy) {
      if (jobId && !cancelRequested) {
        cancelRequested = true
        void terminalRpc<Job>('at.cancel', { job_id: jobId }).catch(() => undefined)
        term.write('\r\n' + t('取消中，等待响应') + '\r\n')
      }
    } else { line = []; cursor = 0; term.write('^C\r\n'); prompt() }
  }
  function data(input: string) {
    if (!active) return
    for (const char of input) {
      // A standalone Esc must not swallow the next typed character or Enter.
      if (escape === '\x1b' && char !== '[' && char !== 'O') escape = ''
      if (escape) {
        escape += char
        if (escape === '\x1b[200~') { bracketedPaste = true; paste = ''; escape = ''; continue }
        if (escape === '\x1b[201~') { bracketedPaste = false; if (!busy) insert(paste.replace(/[\r\n]+/g, ' ')); paste = ''; escape = ''; continue }
        const keys: Record<string, () => void> = {
          '\x1b[A': () => { if (historyAt === history.length) draft = line.join(''); historyAt = Math.max(0, historyAt - 1); line = Array.from(history[historyAt] || draft); cursor = line.length },
          '\x1b[B': () => { historyAt = Math.min(history.length, historyAt + 1); line = Array.from(history[historyAt] || draft); cursor = line.length },
          '\x1b[C': () => { cursor = Math.min(line.length, cursor + 1) }, '\x1b[D': () => { cursor = Math.max(0, cursor - 1) },
          '\x1b[H': () => { cursor = 0 }, '\x1b[F': () => { cursor = line.length }, '\x1b[3~': () => { line.splice(cursor, 1) },
        }
        if (keys[escape]) { if (!busy && !bracketedPaste) { keys[escape](); redraw() } escape = '' }
        // Consume unsupported CSI/SS3 keys completely, including modifiers,
        // so the tail of e.g. PageUp cannot enter the AT command as text.
        else if (escape.length > 64 || (escape.length > 2 && /[@-~]/.test(char))) escape = ''
        continue
      }
      if (char === '\x1b') { escape = char; continue }
      if (bracketedPaste) { paste += char; continue }
      if (char === '\x03') { cancel(); continue }
      if (busy) continue
      if (char === '\r' || char === '\n') { void submit(); continue }
      if (char === '\x7f' || char === '\b') { if (cursor) line.splice(--cursor, 1); redraw() }
      else if (char === '\x01') { cursor = 0; redraw() }
      else if (char === '\x05') { cursor = line.length; redraw() }
      else if (char === '\x15') { line.splice(0, cursor); cursor = 0; redraw() }
      else if (char === '\x0b') { line.splice(cursor); redraw() }
      else if (char === '\x0c') { term.clear(); redraw() }
      else if (char >= ' ') insert(char)
    }
  }
  term.write('\x1b[?2004h'); prompt()
  return { data, resize: () => { if (!busy) redraw() }, dispose: () => { active = false; controller.abort(); marker?.dispose(); if (jobId) void terminalRpc('at.cancel', { job_id: jobId }, undefined, true).catch(() => undefined); history = []; line = [] } }
}
