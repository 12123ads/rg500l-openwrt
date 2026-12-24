import MarkdownIt from 'markdown-it'
export type ReleaseNotes = Partial<Record<'zh-CN' | 'en' | 'ja' | 'default', string>>
const markdown = new MarkdownIt({ html: false, linkify: false, typographer: false })
// Notes never fetch remote resources or render raw HTML from an uploaded file.
markdown.renderer.rules.image = (tokens, index) => markdown.utils.escapeHtml(tokens[index]?.content || '')
markdown.renderer.rules.link_open = (tokens, index, options, _env, self) => {
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  tokens[index]!.attrSet('target', '_blank')
  return self.renderToken(tokens, index, options)
}
export function selectReleaseNotes(notes: ReleaseNotes | undefined, locale: string): string {
  if (!notes) return ''
  return notes[locale as keyof ReleaseNotes] || notes.default || notes.en || notes['zh-CN'] || notes.ja || ''
}
export function renderReleaseNotes(text: string): string {
  return markdown.render(text.slice(0, 65536))
}
