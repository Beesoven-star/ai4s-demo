import { IS_STATIC } from '../static-mode'
import { staticAnalysisRequest } from './static-analysis'

export const evidenceQualityLabels: Record<string, string> = {
  source_abstract: '原始摘要', source_brief: '来源简介', human_summary: '人工简述', title_only: '仅题名',
}

export interface AnalysisFilters {
  date_from: string; date_to: string; date_basis: 'published'|'collected'
  include_papers: boolean; include_news: boolean
  literature_scope: string; news_scope: string; research_track: string; topic: string; keyword: string
}
export interface AnalysisSource {
  ref: string; id: string; content_type: 'paper'|'news'; title: string; source: string; url: string
  doi?: string; arxiv_id?: string; published_at?: string; publication_month?: string; publication_year?: number
  collected_at?: string; venue_type?: string; venue?: string; excerpt: string; excerpt_truncated: boolean
  evidence_quality: string; tracks: string[]; topics: string[]; classification_basis: string
}
export interface AnalysisPreview {
  filters: AnalysisFilters; sources: AnalysisSource[]; fingerprint: string; total: number
  counts: Record<string,number>; excluded: Record<string,number>; max_sources: number
}
export interface AnalysisClaim {
  text: string; source_ids: string[]; evidence: {source_id: string; quote: string; evidence_id?: string|null}[]
}
export interface ResearchQuestion {
  question: AnalysisClaim; motivation: AnalysisClaim; approach: string[]; validation: string[]
}
export interface SavedResearchQuestion extends ResearchQuestion {
  run_id: string; saved_at: string; report_title: string
  limitations?: string[]
  sources: {ref: string; id: string; title: string; source: string; url: string | null; published_at: string | null
    content_type?: 'paper' | 'news' | null; venue_type?: string | null; evidence_quality?: string | null}[]
}
export interface FollowupMaterial {
  id: string; title: string; content_type: 'paper' | 'news'; source: string; url: string | null
  published_at: string | null; created_at: string
  reasons: {topic?: string; field: string; term: string}[]
}
export interface QuestionFollowup {new: FollowupMaterial[]; recent: FollowupMaterial[]; new_examined: number}
export interface QuestionFollowupResponse {lookback_days: number; questions: Record<string, QuestionFollowup>}
export interface AnalysisReport {
  title: string; overview: AnalysisClaim
  trends: {title: string; observation: AnalysisClaim; interpretation: AnalysisClaim}[]
  connections: AnalysisClaim[]
  research_question: ResearchQuestion
  limitations: string[]
}
export interface AnalysisRun {
  id: string; status: 'running'|'success'|'failed'; created_at: string; finished_at?: string
  filters: AnalysisFilters; matched_count: number; source_count: number; counts: Record<string,number>
  filter_labels?: { research_track: string; topic: string }
  question_saved?: boolean
  model: string; service_url: string; report?: AnalysisReport; sources?: AnalysisSource[]; error?: string
  retry_of?: string; elapsed_seconds?: number
  usage?: {prompt_tokens?: number; completion_tokens?: number; total_tokens?: number; reasoning_tokens?: number}
  generation_policy?: {max_tokens: number; timeout_seconds: number; reasoning_effort?: string}
  draft_report?: AnalysisReport
  error_code?: string
  citation_issues?: {path: string; source_id: string; evidence_id?: string|null; quote: string; reason: string; source_title: string}[]
  citation_repairs?: {path: string; source_id: string; reason: string}[]
  citation_policy?: string
}
export interface ModelConnection {model: string; base_url: string; key_configured: boolean; key_source?: string; paused_paper_count?: number}
export interface AnalysisChoice {id: string; name: string; group: 'technology' | 'research'}
export interface AnalysisOptions {
  today: string; max_sources: number; tracks: AnalysisChoice[]
  topics: (AnalysisChoice & {track_ids: string[]})[]
}

export async function loadAnalysisOptions(): Promise<AnalysisOptions> {
  const data = await analysisRequest<AnalysisOptions | null>('/options')
  if (!data?.today || !Array.isArray(data.tracks) || !Array.isArray(data.topics)
    || !data.topics.every(topic => Array.isArray(topic.track_ids))) {
    throw new Error('当前工作台服务与页面版本不一致，请重新启动本地工作台。')
  }
  return data
}

export async function analysisRequest<T>(path: string, body?: unknown, method?: string): Promise<T> {
  if (IS_STATIC) return staticAnalysisRequest<T>(path, body, method)
  const response = await fetch('/api/analysis'+path, {
    method: method || (body === undefined ? 'GET' : 'POST'),
    cache: path === '/options' || path.startsWith('/questions') || path.startsWith('/runs/') ? 'no-store' : undefined,
    headers: body === undefined ? undefined : {'Content-Type':'application/json'},
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = data.detail
    throw new Error(typeof detail === 'string' ? detail : Array.isArray(detail)
      ? detail.map(entry => entry.msg || '参数无效').join('；') : `请求失败（${response.status}）`)
  }
  return data as T
}
