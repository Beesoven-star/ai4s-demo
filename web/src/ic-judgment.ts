import { IS_STATIC } from './static-mode'
import { shallowReactive } from 'vue'
import MarkdownIt from 'markdown-it'
import type { SubjectScope } from './research-subjects'

export type EvidenceGrade = 'A' | 'B' | 'C' | 'D' | 'internal' | '待核定'
export interface Evidence { title: string; url: string; grade?: EvidenceGrade; date?: string }
export interface Benchmark {
  title: string; conditions: Record<string, string>; result: string; boundary: string; source: Evidence
}
export interface Work {
  id?: string; title: string; year: number; date: string; stage?: string; reason: string; role?: string
  topic?: string; grade: EvidenceGrade; route?: string; relation?: string; boundary?: string; url?: string
  progress?: string; evaluation: Record<string, string>; sources?: Evidence[]; sourceLabel?: string
  evidenceOnly?: boolean
  benchmarks?: Benchmark[]
  formalTopics?: string[]; materialId?: string
  materialLinks?: { id: string; title: string; kind: 'paper' | 'news' }[]
}
export interface TopicRecommendation { id: string; name: string; terms: string[]; scope: string; materials: number }
export interface Capability {
  results: Work[]
  partners: { id: string; name: string; form: string; sources: Evidence[]; topic: string }[]
  formalTopics?: Record<string, string>
}
export interface Contact {
  status: 'unknown' | 'contacted' | 'uncontacted'; date: string; contact: string; updated?: string
}
export interface Cell { value: string; status: string; evidence: Evidence; quote?: string }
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
  tier?: VisitGroup; tierReason?: string
  id: string; name: string; unit: string; scope: SubjectScope; level: number; stageEvidence: Evidence[];
  works: Work[]; matrix: Record<string, Cell[]>
}
export interface Comparison {
  task: { id: string; title: string; question: string; topic: string; relatedTopics: string[];
    criteria: { id: string; label: string }[]; metrics: { id: string; label: string }[] }
  config: { owners: string[]; topic: string; indicators: string[]; title?: string; goal?: string } | null
  analysis?: TaskAnalysis | null
  relatedTests?: { id: string; subject: string; source: Evidence; result: string; boundary: string }[]
  formalTopics: Record<string, string>
  indicators: { id: string; label: string }[]; stages: Record<number, string>; relations: Record<string, string>
  owners: Team[]; peers: Team[]; leads: { id: string; name: string; sources: Evidence[] }[]
  reviewedOn: string; coverage: number
}
export interface Issue { text: string; origin: string; topic?: string; taskId?: string; url?: string }
export interface Visit {
  id: string; name: string; unit: string; city: string; latest: string; unitType: string
  scope: SubjectScope; publicationUnit: string; matchedIndicators: string[]; limitedIndicators: string[]
  matchedWorks: { title: string; reason: string; role: string; sources: Evidence[]; materialId?: string;
    formalTopics?: string[]; benchmarks?: Benchmark[] }[]
  reason: string; sources: Evidence[]; issues: Issue[]; contact: Contact; people: { id: string; name: string }[]
  publicationPeople?: { id: string; name: string }[]
}
export type VisitGroup = 'priority' | 'potential' | 'other'
export const taskTiers = [
  { id: 'priority', name: '直接对照队伍', hint: '至少一项同口径结果已经核实' },
  { id: 'potential', name: '潜在承担队伍', hint: '已有相关研发成果，需补核测试条件' },
  { id: 'other', name: '技术互补队伍', hint: '可协助具体环节，承担能力待确认' },
] as const
export const visitShortlist = shallowReactive<Record<string, Visit>>({})
export interface SurveyResult {
  options: { topics: { id: string; name: string }[]; regions: string[];
    tasks: { id: string; title: string }[]; organization?: string; material?: string }
  groups: Partial<Record<VisitGroup, Visit[]>>; relax: string[]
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
  try {
    const url = new URL(source.url)
    if (['http:', 'https:'].includes(url.protocol)) {
      const target = url.href.replace(/</gu, '%3C').replace(/>/gu, '%3E')
      return '[' + label + '](<' + target + '>)（' + gradeLabel(source.grade) + '）'
    }
  } catch { /* Leave incomplete source references as text. */ }
  return label + '（' + gradeLabel(source.grade) + '）'
}

const exportMarkdown = new MarkdownIt({ html: false, breaks: true })

export async function downloadJudgmentPdf(name: string, content: string,
  layout: 'standard' | 'capability' | 'visit-list' | 'meeting-brief' = 'standard') {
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
