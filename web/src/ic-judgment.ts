import { IS_STATIC } from './static-mode'
import { shallowReactive } from 'vue'
import MarkdownIt from 'markdown-it'
import type { SubjectScope } from './research-subjects'

export type EvidenceGrade = 'A' | 'B' | 'C' | 'D' | 'internal' | '待核定'
export interface Evidence {
  projectRole?: string
  title: string; url: string; grade?: EvidenceGrade; date?: string; reviewedOn?: string
  studyId?: string; bylineUrl?: string; aiUse?: string; question?: string; trackName?: string; track?: 'design' | 'compute'
  parties?: { id: string; name: string; author: string; affiliation: string }[]
}
export interface Benchmark {
  title: string; conditions: Record<string, string>; result: string; boundary: string; source: Evidence
}
export interface Work {
  id?: string; title: string; year: number; date: string; stage?: string; level?: number; reason: string; role?: string
  topic?: string; grade: EvidenceGrade; route?: string; relation?: string; boundary?: string; url?: string
  partnerName?: string; reviewedOn?: string
  readingAids?: Record<string, { text: string; url: string; kind: string }>
  progress?: string; evaluation: Record<string, string>; sources?: Evidence[]; sourceLabel?: string
  evidenceOnly?: boolean
  benchmarks?: Benchmark[]
  formalTopics?: string[]; materialId?: string
  materialLinks?: { id: string; title: string; kind: 'paper' | 'news' }[]
}
export interface TopicRecommendation { id: string; name: string; terms: string[]; scope: string; materials: number }
export interface SubjectProgress extends Evidence { key: string; level: number }
export interface Capability {
  progress?: SubjectProgress[]
  results: Work[]
  partners: { id: string; name: string; form: string; sources: Evidence[]; topic: string }[]
  formalTopics?: Record<string, string>
  stages?: Record<number, string>
  tasks?: { id: string; title: string; topic: string; direct: boolean }[]
}
export interface Contact {
  status: 'unknown' | 'contacted' | 'uncontacted'; date: string; contact: string; updated?: string
}
export interface Cell { value: string; status: string; evidence: Evidence; quote?: string; basisKind?: string; workUrl?: string }
export type TeamFit = 'priority' | 'potential' | 'reference'
interface PublicWork { title: string; url: string }
interface PriorProject extends PublicWork {
  role: string; period?: string; sponsor?: string; grantId?: string; principal?: string; host?: string
}
export interface TeamLead {
  id: string; name: string; url?: string; title?: string; grade?: string
  indicator?: string; label?: string; term?: string; project?: PriorProject
}
export type SupportType = 'direct' | 'observation' | 'environment' | 'byline' | 'unconfirmed' | 'reference'
export interface TeamContribution {
  attribution?: WorkAttribution
  id: string; name: string; group: TeamFit; role: string; why: string; check: string
  links: { indicator: string; label: string; use: string; gap?: string; supportType?: SupportType; cautions?: string[]; sourceUrl?: string; group?: TeamFit }[]
  facts: { kind: 'record' | 'excerpt' | 'experiment' | 'condition' | 'summary'; text: string }[]
  source: Evidence & { origin: boolean }
  background?: (PublicWork & { name: string; role?: string; kind: 'project' | 'authorProject' | 'record' })[]
}
export interface TeamSuggestion extends TeamContribution {
  contributions?: TeamContribution[]
}
export function teamContributions(team: TeamSuggestion): TeamContribution[] {
  return team.contributions?.length ? team.contributions : [team]
}
export interface TeamReport {
  portfolio?: { id: string; name: string
    steps: { indicator: string; label: string; role: string; source: Evidence; cautions: string[] }[] }[]
  coverage?: { indicator: string; label: string; direct: string[]; partial: string[]; reason: string; ask?: string
    sources?: { name: string; title: string; url: string; quotes: string[]; related?: string[]; basisLabel?: string; missing: string[]; reason: string; supportType?: SupportType; cautions?: string[] }[] }[]
  groups: Record<TeamFit, TeamSuggestion[]>
  model: string; created: string; reviewed: number; screened: number; available: number; teams: number
  omitted: number; uncovered: string[]; usage: { calls?: number; total_tokens?: number; rechecked?: number }
  limitations?: Record<string, string>
  retrieval?: {
    papers: number; documents: number; people: number; institutions: number; projects: number
    embedding: boolean; reranked: number; leads: TeamLead[]; paper?: PublicWork
  }
  search?: {
    warning?: string; searchedAt?: string; expires?: string; queries?: string[]; found?: number; checked?: number
    verified?: number; papersAdded?: number; groupsAdded?: number; groupsUpdated?: number
    requests?: { openalex?: number; crossref?: number }; channels?: Record<string, number>
    excluded?: Record<string, number>; quotaUsd?: number
    works?: { title: string; url: string; via: string; id?: string; name?: string; status?: string
      added: boolean; updated: boolean; linkedPreprint?: boolean; members: number }[]
  }
}
export interface TaskAnalysis {
  verification?: { date: string; papers: {
    title: string; url: string; pending?: string
    people: { name: string; unit: string; pending?: string; oid?: string; campusId?: string
      campus?: { warning?: string; failed?: number; domain?: string
        pages: { title: string; url: string; kind: string }[]
        matches: { title: string; url: string; note: string; unit: string }[]
      }
    }[]
    updates: { name: string; id: string; role: string; status: string }[]
  }[] }
  excluded?: number
  materials: number;
  sources?: { title: string; url: string; online?: boolean; byline?: string[] }[]
  search?: { query: string; found: number; added: number; warning?: string } | null
  usage?: { prompt_tokens?: number; completion_tokens?: number; total_tokens?: number }
  matches: { indicator: string; quote: string; relevance: string; fit?: 'result' | 'method'; differentGeneration?: boolean; excerptKind?: string; subjects: string[]; source: Evidence }[]
}
export interface Team {
  recommended?: Record<string, TeamFit>; candidateRank?: number | null
  assessment?: Record<string, IndicatorDecision['owners'][number]>
  tier?: VisitGroup; tierReason?: string
  publicLevel?: number; internalLevel?: number; publicStageEvidence?: Evidence[]
  stageSignature?: string; check?: { level: number; date: string } | null
  id: string; name: string; unit: string; scope: SubjectScope; level: number; stageEvidence: Evidence[];
  works: Work[]; matrix: Record<string, Cell[]>
}
export interface ContactUnit { id: string; name: string; url: string; reviewed: string }
export interface WorkAttribution {
  document?: string
  projectEvidence?: { title: string; quote: string; url: string; catalogue: string; location: string; marker: string }
  people: { id: string; name: string; url: string; author?: string; contact?: ContactUnit }[]
  roles: { name: string; role: string; quote: string; page?: number; url: string; via: string
    execution: boolean; affiliation?: string; affiliationUrl?: string; teamId?: string; personId?: string }[]
}
export interface IndicatorDecision {
  id: string; label: string; question: string; action: string
  conditions?: Record<string, string | number>
  owners: { id: string; name: string; state: string; label: string; basis: Cell[]; internal: string
    conflict: boolean; reports: Cell[] }[]
  contacts?: { id: string; name: string; unit: ContactUnit; source: Evidence; excerpt: string }[]
  offers: { id: string; name: string; hint: string; action: string; relation: string; partnerName?: string; limited: boolean
    attribution?: WorkAttribution
    excerpt?: string; basisKind?: string
    status: string; source: Evidence }[]
}
const reviewOrder = ['conflict', 'gap', 'missing', 'limited', 'reference', 'pass', 'strength']
export function decisionState(item: IndicatorDecision) {
  if (item.owners.some(o => o.conflict)) return { key: 'conflict', label: '依据有分歧' }
  for (const key of reviewOrder) {
    const owner = item.owners.find(o => o.state === key)
    if (owner) return { key, label: owner.label }
  }
  return { key: '', label: item.offers.length ? item.offers.length + ' 支可参考' : '待补材料' }
}

export function decisionFocus(data: Comparison, selected?: string) {
  const items = data.decisions ?? []
  const explicit = items.find(item => item.id === selected)
  if (explicit) return explicit
  if (!data.owners.length) return items.find(item => item.offers.length) ?? items[0]
  return reviewOrder.map(key => items.find(item => decisionState(item).key === key)).find(Boolean)
}

export function decisionOverview(items: IndicatorDecision[]) {
  const counts = new Map<string, number>()
  for (const item of items) {
    const label = decisionState(item).label
    counts.set(label, (counts.get(label) || 0) + 1)
  }
  return [...counts].map(([label, count]) => count + ' 项' + label).join('，')
}

export interface Comparison {
  defaultPeers?: string[]
  relatedMethods?: { id: string; name: string; title: string; url: string; terms: string[]; text: string; byline: boolean }[]
  matching?: { records: number; subjects: number; screened: number; embedding: boolean; reranked: number; recommended: number }
  task: { id: string; title: string; question: string; topic: string; relatedTopics: string[]; protocolScope?: string;
    criteria: { id: string; label: string }[]; metrics: { id: string; label: string }[] }
  config: { owners: string[]; topic: string; indicators: string[]; title?: string; goal?: string } | null
  analysis?: TaskAnalysis | null
  relatedTests?: { id: string; subject: string; source: Evidence; result: string; boundary: string }[]
  formalTopics: Record<string, string>
  indicators: { id: string; label: string }[]; stages: Record<number, string>; relations: Record<string, string>
  owners: Team[]; peers: Team[]; leads: { id: string; name: string; sources: Evidence[] }[]
  decisions?: IndicatorDecision[]
  audit?: { total: number; checked: number; agree: number; outdated: number; percent: number | null }
  reviewedOn: string; coverage: number
}
export interface Issue { text: string; origin: string; topic?: string; topicName?: string; progress?: string; taskId?: string; indicator?: string; url?: string; source?: Evidence; hint?: string; grade?: EvidenceGrade }
export interface Visit {
  studyFocus?: string
  paperId?: string
  purpose?: string
  group?: VisitGroup
  topicOnly?: boolean
  fromCard?: boolean
  advice?: VisitReason
  adviceSource?: Evidence
  adviceReason?: string
  regions?: string[]; organizationIds?: string[]
  id: string; name: string; unit: string; city: string; latest: string; unitType: string
  scope: SubjectScope; publicationUnit: string; matchedIndicators: string[]; limitedIndicators: string[]
  matchedWorks: { title: string; reason: string; role: string; sources: Evidence[]; materialId?: string; studyId?: string;
    attribution?: WorkAttribution
    matchedIndicators?: string[]; limitedIndicators?: string[];
    formalTopics?: string[]; benchmarks?: Benchmark[]; stage?: string; grade?: EvidenceGrade }[]
  reason: string; taskTitle?: string; taskFit?: string; sources: Evidence[]; issues: Issue[]; contact: Contact; people: { id: string; name: string }[]
  publicationPeople?: { id: string; name: string; url?: string }[]
}
export interface VisitReason {
  partial: boolean
  gap?: string
  focus: string; indicator: string; label: string; kind: 'project' | 'record'
  takeaway: string; limit: string; excerpt: string; facts: string[]; boundary: string; byline: boolean; summary?: boolean
}
interface VisitUsage {
  calls?: number; total_tokens?: number; prompt_tokens?: number; completion_tokens?: number; prompt_cache_hit_tokens?: number
}
export interface VisitAdvice {
  examples?: { name: string; title: string; url: string; excerpt: string; boundary: string; summary?: boolean; paperId?: string }[]
  rows: (Visit & { advice: VisitReason })[]
  origin?: { title: string; url: string }
  available: boolean; analyzed: boolean; cached: boolean; shared?: boolean; error: string; model: string
  created?: string; usage: VisitUsage; currentUsage: VisitUsage; uncovered?: string[]; checked?: number; submitted?: number; rechecked?: number
  retrieval: { papers: number; projects: number; people: number; teams: number; subjects: number
    embedding: boolean; reranked: number; reviewable: number }
}
export type VisitGroup = 'priority' | 'potential' | 'other'
export function visitReferenceOnly(row: Visit) {
  return !!row.taskTitle && !row.matchedIndicators.length && !row.limitedIndicators.length
}

export function visitStudies(rows: Visit[]) {
  const studies = new Map<string, { key: string; source: Evidence; subjects: Visit[] }>()
  for (const row of rows) {
    for (const source of row.sources) {
      const key = source.studyId || source.url.split('#')[0]
      const study = studies.get(key) ?? { key, source, subjects: [] as Visit[] }
      if (!study.subjects.some(r => r.id === row.id)) study.subjects.push(row)
      studies.set(key, study)
    }
  }
  return Array.from(studies.values()).sort((a,b) => (a.source.grade || '').localeCompare(b.source.grade || '')
    || (b.source.date || '').localeCompare(a.source.date || ''))
}

export function visitForStudy(row: Visit, source: Evidence): Visit {
  if (!source.studyId || !source.question) return row
  const selection = row.sources.find(item => item.studyId === source.studyId)
  if (!selection) return row
  const questions = row.issues.filter(issue => issue.url === source.url || issue.source?.url === source.url)
  if (!questions.some(issue => issue.text === source.question))
    questions.push({ text: source.question, url: source.url, grade: source.grade, origin: 'AI 合作论文' })
  if (questions.length < 2) questions.push({ text: '双方分别承担了哪些工作？哪些条件可以用于联合复测？',
    url: source.bylineUrl || source.url, grade: source.grade, origin: '合作分工' })
  const others = source.parties?.filter(p => p.id !== row.id).map(p => p.name)
  const keepAdvice = row.adviceSource?.url === source.url
  const matchedWorks = row.matchedWorks.filter(w => w.studyId === source.studyId || w.sources.some(s => s.url === source.url))
  const sameStudy = row.sources[0]?.studyId === source.studyId
  const retained = (value: string[] | undefined) => Array.from(new Set(value || []))
  const linked = questions.filter(q => q.taskId && q.indicator)
  const extra = questions.filter(q => !q.taskId || !q.indicator).slice(0, Math.max(1, 3 - linked.length))
  return { ...row, studyFocus: source.studyId, sources: [selection], issues: [...linked,...extra], matchedWorks,
    latest: source.date || '', taskFit: sameStudy ? row.taskFit : '',
    matchedIndicators: sameStudy ? row.matchedIndicators : retained(matchedWorks.flatMap(w => w.matchedIndicators || [])),
    limitedIndicators: sameStudy ? row.limitedIndicators : retained(matchedWorks.flatMap(w => w.limitedIndicators || [])),
    publicationPeople: row.publicationPeople?.filter(p => p.url
      ? matchedWorks.some(w => w.sources.some(s => s.url === p.url)) : sameStudy),
    ...(!keepAdvice ? { advice: undefined, adviceReason: undefined, adviceSource: undefined, paperId: undefined } : {}),
    reason: (others?.length ? '与' + others.join('、') : '') + (source.studyId.startsWith('arxiv:') ? '联合公开预印本。' : '联合发表论文。') + (source.aiUse || '') }
}
export const taskTiers = [
  { id: 'priority', name: '直接对照队伍', hint: '至少一项同口径结果已经核实' },
  { id: 'potential', name: '潜在承担队伍', hint: '已有相关研发成果，需补核测试条件' },
  { id: 'other', name: '技术互补队伍', hint: '可协助具体环节，承担能力待确认' },
] as const
export const visitShortlist = shallowReactive<Record<string, Visit>>(Object.create(null))
export interface SurveyResult {
  visitPlan?: import('./visit-book').AgendaPlan
  options: { topics: { id: string; name: string; emerging?: boolean }[]; regions: string[]; directionRoutes?: Record<string, string>;
    coverage?: { catalog: number; outside: number; parents: number; eligible: number; strongResults?: number }
    indicators?: { id: string; label: string }[]
    tasks: { id: string; title: string; indicators?: { id: string; label: string }[] }[]; taskGoal?: string; organization?: string; material?: string }
  groups: Partial<Record<VisitGroup, Visit[]>>; relax: string[]
  relaxCounts?: Record<string, number>; withSuggestions?: boolean
  emptyContext?: { reason: string; topic?: string; sourceCount?: number; task?: string; indicator?: string;
    alternatives?: { id: string; name: string; sources: number }[] } | null
  nearMiss?: string[]
  taskAnalysis?: { references: number } | null
  recommendations?: TopicRecommendation[]
}

export const evaluationLabels: Record<string, string> = { bottleneck: '瓶颈价值', breadth: '影响范围', enablement: '带动作用' }
export const unitTypes: Record<string, string> = { university: '高校', institute: '院所', company: '企业', platform: '平台' }
export const contactLabels: Record<Contact['status'], string> = { unknown: '状态未知', contacted: '已联系', uncontacted: '未联系' }

export function gradeLabel(grade?: EvidenceGrade) {
  return grade === 'internal' ? '内部材料' : grade && grade !== '待核定' ? grade + ' 级' : '依据待核定'
}

export async function judgment<T>(path: string, method = 'GET', body?: unknown, signal?: AbortSignal): Promise<T> {
  if (IS_STATIC) {
    const { publicJudgment } = await import('./api/public-judgment')
    return await publicJudgment(path, method, body) as T
  }
  const response = await fetch('/api/ic-judgment' + path, { method, signal, cache: 'no-store',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const issue = Array.isArray(data.detail) ? data.detail[0] : null
    throw new Error(typeof data.detail === 'string' ? data.detail : issue?.msg
      ? '请核对表单字段 ' + issue.loc.slice(1).join(' / ') + '（' + issue.msg.replace(/^Value error, /u, '') + '）'
      : '研判资料暂时无法读取，请重试。')
  }
  return data
}

export function markdown(value: string) {
  return value.replace(/[\r\n]+/gu, ' ').replace(/[\\\[\]<>|]/gu, '\\$&')
}

export function evidenceMarkdown(source: Evidence) {
  const label = markdown(source.title)
  const basis = source.projectRole ? '项目记录 · ' + markdown(source.projectRole) : gradeLabel(source.grade)
  try {
    const url = new URL(source.url)
    if (['http:', 'https:'].includes(url.protocol)) {
      const target = url.href.replace(/</gu, '%3C').replace(/>/gu, '%3E')
      return '[' + label + '](<' + target + '>)（' + basis + '）'
    }
  } catch { /* Leave incomplete source references as text. */ }
  return label + '（' + basis + '）'
}

const exportMarkdown = new MarkdownIt({ html: false, breaks: true })

export async function downloadJudgmentPdf(name: string, content: string,
  layout: 'standard' | 'capability' | 'visit-list' | 'meeting-brief' | 'planning-pack' | 'comparison' = 'standard') {
  if (IS_STATIC) {
    const popup = window.open('', '_blank')
    if (!popup) throw new Error('请允许打开打印窗口，再选择另存为 PDF。')
    popup.opener = null
    popup.document.title = name
    const style = popup.document.createElement('style')
    style.textContent = `body{font:12pt/1.6 "Times New Roman",SimSun,"宋体",serif;margin:2em;overflow-wrap:anywhere}
      h2,h3{break-after:avoid}table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:6px}
      tr{break-inside:avoid}a{color:#15564f}`
    popup.document.head.append(style)
    if (layout === 'planning-pack') style.textContent += 'h1:not(:first-of-type){break-before:page}'
    if (layout === 'meeting-brief') style.textContent += 'h2:not(:first-of-type){break-before:page}'
    popup.document.body.innerHTML = exportMarkdown.render(content)
    popup.print()
    return
  }
  const response = await fetch('/api/ic-judgment/export-pdf', {
    method: 'POST',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, html: exportMarkdown.render(content), layout }),
  })
  if (!response.ok || !response.headers.get('Content-Type')?.startsWith('application/pdf')) {
    throw new Error('PDF 暂时无法生成，请重试。')
  }
  const href = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = href
  link.download = name.replace(/[<>:"/\\|?*]/gu, '_') + '.pdf'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(href), 1000)
}
