import { newsGenreLabel, readingBasisLabel, safeExternalUrl } from './api/discovery'
import type { TechnologyEvent, TechnologyTopic } from './api/ic-editor'

function markdownText(value: string) {
  return value.trim().replace(/\s+/g, ' ').replace(/[\\`*_{}\[\]<>()#+!|]/g, '\\$&').replace(/^(\d+)\./, '$1\\.')
}

export function topicEvidenceMarkdown(topic: TechnologyTopic, events: TechnologyEvent[]) {
  const lines = ['# ' + markdownText(topic.name), '']
  if (topic.question) lines.push('研究问题：' + markdownText(topic.question), '')
  for (const event of events) {
    lines.push('## ' + markdownText(event.title), '')
    lines.push([event.date, event.stage || ''].filter(Boolean).map(markdownText).join(' · '), '')
    if (event.summary) lines.push(markdownText(event.summary), '')
    if (event.boundary) lines.push('证据范围：' + markdownText(event.boundary), '')
    if (event.stage_changes?.length) {
      lines.push('### 阶段变化', '')
      for (const change of event.stage_changes) {
        lines.push('- ' + [change.date, change.from_stage + ' → ' + change.to_stage, change.summary].filter(Boolean).map(markdownText).join(' · '))
        if (change.boundary) lines.push('  - 证据范围：' + markdownText(change.boundary))
        const source = event.sources.find(row => row.id === change.source_id)
        const url = safeExternalUrl(source?.url)
        if (source) {
          const title = markdownText(source.title)
          lines.push('  - 出处：' + (url ? '[' + title + '](<' + url + '>)' : title))
        }
        if (change.evidence) lines.push('  - 引文：' + markdownText(change.evidence))
      }
      lines.push('')
    }
    if (!event.sources.length) continue
    lines.push('### 出处', '')
    for (const source of event.sources) {
      const url = safeExternalUrl(source.url)
      const title = markdownText(source.title)
      const label = url ? '[' + title + '](<' + url + '>)' : title
      const metadata = [source.source, source.published_at, readingBasisLabel(source.reading_basis, source.content_type), newsGenreLabel(source.news_genre)]
      lines.push('- ' + [label, ...metadata.filter(Boolean).map(markdownText)].join(' · '))
      if (source.verified_excerpt) lines.push('  - 引文：' + markdownText(source.verified_excerpt))
    }
    lines.push('')
  }
  return lines.join('\n')
}
