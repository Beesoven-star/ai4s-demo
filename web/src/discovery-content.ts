import { readingBasisLabel } from './api/discovery'
import type { DiscoveryItem } from './discovery-types'

const readingBasis = {
  abstract: '作者摘要',
  abstract_excerpt: '作者摘要摘录',
  abstract_notes_excerpt: '作者摘要摘录',
  bibliography: '论文题录',
  report: '原报道',
  report_excerpt: '公开原文摘录',
  report_summary: '原文核对简述',
  news_listing: '官方列表或检索摘要',
  source_intro: '来源简介',
}

type ReadingNotes = NonNullable<DiscoveryItem['reading_notes']>

export function readingNotesBasis(basis: ReadingNotes['basis']) {
  return readingBasis[basis]
}

function withoutFeedFooter(value?: string | null) {
  return (value || '').trim().replace(/\s*The post [^\r\n]+ appeared first on [^\r\n]+\.?$/i, '').trim()
}

export function sameReadingText(left: string, right: string) {
  const normalize = (value: string) => value.toLowerCase().replace(/[\s。.!！?？]+$/u, '').replace(/\s+/g, ' ').trim()
  return normalize(left) === normalize(right)
}

export function sourceReading(item: DiscoveryItem) {
  const abstract = withoutFeedFooter(item.abstract_text)
  const summary = withoutFeedFooter(item.summary)
  const isPaper = item.content_type === 'paper'
  if (isPaper && abstract) return { title: '作者摘要', text: abstract }
  const title = isPaper ? '已收录简介' : item.verification_mode === 'official_search_listing_manual'
    ? '官方列表或检索摘要' : item.summary_kind === 'human' ? '报道简述' : '来源简介'
  const text = summary || abstract
  return { title, text: sameReadingText(text, item.title) ? '' : text }
}

export function discoveryIntro(item: DiscoveryItem) {
  const isPaper = item.content_type === 'paper'
  const editorial = item.editorial_intro?.trim()
  if (editorial) return { title: isPaper ? '文献导读' : '新闻导读', text: editorial }

  const notes = item.reading_notes
  const lead = notes?.points.find(point => point.text.trim())
  if (notes && lead) return { title: lead.label, text: lead.text.trim() }

  const review = item.published_source_check
  if (review?.summary?.trim()) return { title: readingBasisLabel(review.status, item.content_type) || '报道要点', text: review.summary.trim() }

  return sourceReading(item)
}

export function sourceLinkLabel(item: DiscoveryItem) {
  return item.verification_mode === 'official_search_listing_manual' ? '查看来源' : '查看原文'
}
