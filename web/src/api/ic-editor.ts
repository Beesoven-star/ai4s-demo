import type { TopicEvaluation } from '../briefing-types'
import { IS_STATIC } from '../static-mode'
import { loadSnapshot } from './static-data'
import { snapshotArchive, type ObservationArchive } from './observation-archive'

export interface AutomaticRun {
  kind?: 'hbm_weekly'
  id: string; date: string; status: 'queued' | 'running' | 'published' | 'empty' | 'unchanged' | 'failed' | 'cancelled'
  error?: string | null; publications?: string[]; prompt_version: string; attempts: number
  usage?: { total_tokens?: number }; elapsed_seconds?: number
}

export interface TechnologyTopic {
  id: string; name: string; overview: string; question: string; follow_up: string
  seeded: boolean; established: boolean; category_id: string
  status: 'active' | 'history' | 'merged'; merged_into?: string; scope_reason?: string; latest_progress: string | null; reviewed_through: string | null
}

export interface TechnologyTopicIndexEntry extends TechnologyTopic {
  in_directory: boolean
  event_count: number
  evaluation_status?: 'ranked' | 'partial'
  latest_event: { title: string; summary: string; date: string; sources: string[] } | null
  parent_topics?: { id: string; name: string }[]
}

interface TopicSource {
  id: string; title: string; source: string; url: string
  published_at: string; content_type: 'news' | 'paper'; news_genre?: string
  reading_basis?: string
  verified_excerpt?: string
  organization?: string; authors?: string[]; affiliations?: string[]; author?: string
}

export interface TechnologyTopicDetail extends TechnologyTopic {
  evaluation?: TopicEvaluation
  events: TechnologyEvent[]
  formal?: boolean
  parent_topics?: { id: string; name: string }[]
}

export type SubjectLinkStatus = '' | 'linked' | 'pending'

export interface TopicMaterialPage {
  total: number
  subjects: number
  subjectCoverage: Record<Exclude<SubjectLinkStatus, ''>, number>
  items: { id: string; title: string; kind: 'paper' | 'news'; date: string | null; source: string; url: string;
    inLibrary: boolean; assignments: { id: string; name: string; terms: string[] }[];
    subjects: { id: string; name: string; scope: string; role: string }[] }[]
}

export interface TechnologyEvent {
  id: string; title: string; summary: string; boundary?: string; stage?: string; date: string; sources: TopicSource[]
  stage_changes?: { id: string; date: string; from_stage: string; to_stage: string; summary: string; boundary?: string; source_id: string; evidence: string }[]
  subjects?: string[]; comparison_only?: boolean
}

interface TopicRun {
  id: string; date: string; status: 'queued' | 'running' | 'complete' | 'unchanged' | 'empty' | 'failed'
  changes?: Pick<TechnologyTopic, 'id' | 'name' | 'status'>[]; error?: string
}

export interface TechnologyTopics {
  topics: TechnologyTopicIndexEntry[]; runs: TopicRun[]; cool_days: number; as_of?: string
  material_coverage?: Record<'paper' | 'news', {
    total: number; assigned: number; outOfScope: number; linked: number; pendingSubject: number
  }>
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/ic-editor${path}`, { cache: 'no-store', ...init })
  const result = await response.json()
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : `请求失败（${response.status}）`)
  return result
}

interface EvaluationSettings {
  focus: string; max_length: number; rank_rule: string; rubric: { label: string; criteria: string }[]
}

export function getEvaluationSettings() {
  return request<EvaluationSettings>('/evaluation-settings')
}

export function saveEvaluationSettings(focus: string) {
  return request<EvaluationSettings>('/evaluation-settings', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ focus }),
  })
}

export async function getTechnologyTopics(signal?: AbortSignal): Promise<TechnologyTopics> {
  if (IS_STATIC) {
    const snapshot = await loadSnapshot(signal)
    const index = snapshot.ic_topics
    return { topics: index?.topics || [], cool_days: index?.cool_days || 30, runs: [], as_of: snapshot.facets.today }
  }
  return request<TechnologyTopics>('/topics', { signal })
}

export async function getTechnologyTopic(id: string, signal?: AbortSignal): Promise<TechnologyTopicDetail> {
  if (IS_STATIC) {
    const details = (await loadSnapshot(signal)).ic_topics?.details
    if (!details || !Object.prototype.hasOwnProperty.call(details, id)) throw new Error('此专题未收录于本期展示')
    const { publicData } = await import('./public-judgment')
    const appended = (await publicData()).progress?.[id] || []
    return { ...details[id]!, events: [...details[id]!.events, ...appended] }
  }
  return request<TechnologyTopicDetail>(`/topics/${encodeURIComponent(id)}`, { signal })
}

export function getTopicMaterials(id: string, kind: string, offset: number, q: string, subjectStatus: SubjectLinkStatus, signal: AbortSignal) {
  const query = new URLSearchParams({ offset: String(offset), limit: '20' })
  if (kind) query.set('kind', kind)
  if (q) query.set('q', q)
  if (subjectStatus) query.set('subject_status', subjectStatus)
  return request<TopicMaterialPage>(`/topics/${encodeURIComponent(id)}/materials?${query}`, { signal })
}

export function getObservationAutomation() {
  return request<{ prompt: string; version: string; runs: AutomaticRun[] }>('/automation')
}

export function saveObservationPrompt(prompt: string) {
  return request<{ prompt: string; version: string }>('/automation/prompt', {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prompt }),
  })
}

export type ReadingPromptKind = 'paper' | 'news'
interface ReadingPrompt {
  prompt: string
  default_prompt: string
  request_footer: string
}

export function getReadingPrompts() {
  return request<{ prompts: Record<ReadingPromptKind, ReadingPrompt>; system_prompt: string; max_length: number }>('/reading-prompts')
}

export function saveReadingPrompt(kind: ReadingPromptKind, prompt: string | null) {
  return request<ReadingPrompt>(`/reading-prompts/${kind}`, {
    method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ prompt }),
  })
}

export function replayObservation(day: string) {
  return request<{ id: string }>('/automation/replay', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ day }),
  })
}

export async function getPublishedWeekly(day?: string, version?: string, signal?: AbortSignal): Promise<ObservationArchive> {
  if (IS_STATIC) {
    const snapshot = await loadSnapshot(signal)
    const original = snapshot.ic_briefing?.['7']
    return snapshotArchive(snapshot.weekly_observations || [], { day, version, naturalWeek: true, original: original && {
      id: 'original', date: original.window.date_to, date_from: original.window.date_from,
      title: original.weekly_story?.question || '本周技术观察',
    } })
  }
  const query = new URLSearchParams()
  if (day) query.set('day', day)
  if (version) query.set('version', version)
  return request<ObservationArchive>(`/weekly?${query}`, { signal })
}
