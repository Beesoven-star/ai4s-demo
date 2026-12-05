import type { AnalysisFilters, AnalysisOptions, AnalysisPreview, AnalysisSource } from './analysis'
import type { DiscoveryItem } from '../discovery-types'
import { collectionDay, loadSnapshot } from './static-data'
import { hasSavedQuestion, questionFollowup, readQuestions, saveQuestion } from './static-questions'

const MAX_SOURCES = 80
const TECH_PREFIX = 'tech:'

function filterOptions(data: Awaited<ReturnType<typeof loadSnapshot>>): AnalysisOptions {
  if (data.analysis_options) return data.analysis_options
  const catalog = data.ic_briefing?.['30']?.topic_catalog
  return {
    today: data.facets.today!, max_sources: MAX_SOURCES,
    tracks: [
      ...(catalog?.categories || []).map(row => ({id: TECH_PREFIX + row.id, name: row.name, group: 'technology' as const})),
      ...Object.entries({any_ai: '两类 AI 交叉研究', ...data.exploration.tracks})
        .map(([id, name]) => ({id, name, group: 'research' as const})),
    ],
    topics: [
      ...(catalog?.topics || []).filter(row => row.status !== 'merged').map(row => ({
        id: TECH_PREFIX + row.id, name: row.name, group: 'technology' as const,
        track_ids: row.category_ids.map(id => TECH_PREFIX + id),
      })),
      ...data.exploration.topics.map(row => ({...row, group: 'research' as const,
        track_ids: row.track === 'general_ic' ? [row.track] : [row.track, 'any_ai']})),
    ],
  }
}
function validDay(value: string): boolean {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false
  const day = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(day.getTime()) && day.toISOString().slice(0, 10) === value
}
function plain(value: string | null | undefined): string { return (value || '').replace(/\s+/g, ' ').trim() }

function toSource(item: DiscoveryItem, useTechnology: boolean): AnalysisSource {
  const paper = item.content_type === 'paper'
  const analysis = item.analysis_classification || item.ic_ai
  let text = plain(item.abstract_text)
  let quality = paper ? 'source_abstract' : 'source_brief'
  if (!text && ['source', 'human'].includes(item.summary_kind || '')) {
    text = plain(item.summary)
    if (item.summary_kind === 'human') quality = 'human_summary'
  }
  return {
    ref: '', id: item.id, content_type: item.content_type, title: item.title, source: item.source, url: item.url,
    doi: item.doi || undefined, arxiv_id: item.arxiv_id || undefined, published_at: item.published_at || undefined,
    publication_month: item.publication_month || undefined, publication_year: item.publication_year || undefined,
    collected_at: item.collected_at, venue_type: item.venue_type || undefined, venue: item.venue_name || item.journal || undefined,
    excerpt: text.slice(0, 4000), excerpt_truncated: text.length > 4000, evidence_quality: text ? quality : 'title_only',
    tracks: analysis?.tracks || [], topics: useTechnology
      ? [...new Set([...(analysis?.topics || []), ...(item.observation_classification?.topics || []).map(topic => topic.name)])]
      : analysis?.topics || [],
    classification_basis: paper && analysis?.reviewed_on ? 'reviewed' : 'title_brief_rules',
  }
}

export async function previewStaticAnalysis(filters: AnalysisFilters): Promise<AnalysisPreview> {
  const data = await loadSnapshot()
  if (!validDay(filters.date_from) || !validDay(filters.date_to) || filters.date_from > filters.date_to
    || filters.date_to > data.facets.today!) throw new Error('日期范围需有效且不晚于展示数据截至日期')
  if (Date.parse(filters.date_to) - Date.parse(filters.date_from) > 3660 * 86400000) throw new Error('单次筛选范围最多十年')
  if (!filters.include_papers && !filters.include_news) throw new Error('请至少选择文献或新闻')
  const options = filterOptions(data)
  const track = options.tracks.find(row => row.id === filters.research_track)
  const topic = options.topics.find(row => row.id === filters.topic)
  if (filters.research_track && !track) throw new Error('研究主线无效')
  if (filters.topic && !topic) throw new Error('研究专题无效')
  if (topic && track && !topic.track_ids.includes(track.id)) {
    throw new Error('专题与研究主线不一致')
  }
  let incomplete = 0
  const dateOf = (item: DiscoveryItem) => filters.date_basis === 'published'
    ? item.published_at || ''
    : collectionDay(item.collected_at)
  const sources = data.items.filter(item => {
    const paper = item.content_type === 'paper'
    if (!(paper ? filters.include_papers : filters.include_news)) return false
    const analysis = item.analysis_classification || item.ic_ai
    const scope = paper ? analysis?.scope : item.news_scope || 'main'
    const wanted = paper ? filters.literature_scope : filters.news_scope
    if (wanted !== 'all' && scope !== wanted || scope === 'excluded' || scope === 'pending') return false
    const body = [item.title, item.abstract_text, item.summary, item.journal, item.venue_name].join(' ').toLowerCase()
    if (!body.includes(filters.keyword.trim().toLowerCase())) return false
    const tracks = analysis?.tracks || []
    const observation = item.observation_classification
    if (track?.group === 'technology') {
      if (!observation?.categories.some(row => TECH_PREFIX + row.id === track.id)) return false
    } else if (track?.id === 'any_ai' ? !tracks.some(id => ['ai_for_ic', 'ic_for_ai'].includes(id))
      : !!track && !tracks.includes(track.id)) return false
    if (topic?.group === 'technology') {
      if (!observation?.topics.some(row => TECH_PREFIX + row.id === topic.id)) return false
    } else if (topic && !analysis?.topic_ids.includes(topic.id)) return false
    const date = dateOf(item)
    if (!validDay(date)) { incomplete++; return false }
    return date >= filters.date_from && date <= filters.date_to
  }).sort((a, b) => {
    const left = dateOf(a), right = dateOf(b)
    return left !== right ? left < right ? 1 : -1 : a.id < b.id ? 1 : a.id > b.id ? -1 : 0
  }).map(item => toSource(item, track?.group === 'technology' || topic?.group === 'technology'))
  const counts: Record<string, number> = {}
  sources.forEach((source, index) => { source.ref = `S${String(index + 1).padStart(3, '0')}`; counts[source.content_type] = (counts[source.content_type] || 0) + 1 })
  // No server generation token is issued by the static preview.
  return { filters: { ...filters }, sources, fingerprint: '', total: sources.length, counts,
    excluded: incomplete ? { incomplete_publication_date: incomplete } : {}, max_sources: MAX_SOURCES }
}

export async function staticAnalysisRequest<T>(path: string, body?: unknown, method?: string): Promise<T> {
  const verb = method || (body === undefined ? 'GET' : 'POST')
  if (path === '/questions' && verb === 'GET') return readQuestions() as T
  if (path === '/questions/follow-up' && verb === 'GET') return questionFollowup() as Promise<T>
  const data = await loadSnapshot()
  if (path === '/options' && verb === 'GET') {
    return filterOptions(data) as T
  }
  if (path === '/preview' && verb === 'POST') return previewStaticAnalysis(body as AnalysisFilters) as Promise<T>
  if (path === '/runs' && verb === 'GET') return data.reports as T
  const save = path.match(/^\/runs\/([^/]+)\/question$/)
  if (save && verb === 'POST') {
    const run = data.reports.find(run => run.id === decodeURIComponent(save[1]))
    if (!run) throw new Error('当前发布版本中没有这份分析报告')
    return saveQuestion(run) as T
  }
  const match = path.match(/^\/runs\/([^/]+)$/)
  if (match && verb === 'GET') {
    const run = data.reports.find(run => run.id === decodeURIComponent(match[1]))
    if (!run) throw new Error('当前发布版本中没有这份分析报告')
    return { ...run, question_saved: hasSavedQuestion(run.id) } as T
  }
  throw new Error('静态展示支持筛选材料和查看历史报告；生成新报告请使用本地完整版。')
}
