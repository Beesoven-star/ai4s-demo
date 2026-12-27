import { judgment, markdown, downloadJudgmentPdf } from './ic-judgment'
import { safeExternalUrl } from './api/discovery'
import type { Link } from './planning'

type WindowStats = { from: string; to: string; reports: number; events: number; covered: number }
export interface Metrics {
  current: WindowStats; previous: WindowStats; tracked: number; news: number; unassigned: number
  papers: number; abstracts: number; tasks: number; active: number; docs: number
  seeds: number; bundles: number; paperOnly: number
}
export interface ResearchLink {
  id: string; title: string; assigned: boolean; matches: string[]; sameTopic: boolean
  owners?: string[]; registered?: number; focus?: string
  indicators?: { id: string; label: string; status: string; basis: string; source: Partial<Link> }[]
}
export type Lane = 'task' | 'research' | 'frontier'
export const reviewStates = { unknown: '待核对', confirmed: '已确认', blocked: '受限' } as const
export interface Check {
  key: string; label: string; state: keyof typeof reviewStates; ask: string; warning: string
  hint: string; proposal: string; note: string
}
export interface TestTarget {
  id: string; label: string; type: string; method: string; record: string; rule: string
  warning: string; proposed: boolean; ask: string
}
export interface Feasibility {
  targets?: TestTarget[]
  scopeChanged?: boolean
  draft?: { title: string; goal: string; criteria: string[] }
  signature: string; revision: number; updated: string
  stage: 'check' | 'blocked' | 'revise' | 'ready'; label: string; focus: string
  next: string; confirmed: number; checks: Check[]
}
export const lanes = [
  { id: 'task', name: '在研任务攻关', summary: '解决已分派任务中的具体问题', empty: '暂时没有能直接推进在研指标的新材料。' },
  { id: 'research', name: '科研基础延伸', summary: '看看已有方法还能用在哪里', empty: '暂未找到与以往研究或登记成果相符的验证方案。' },
  { id: 'frontier', name: '前沿方向探索', summary: '从近期新闻和论文中寻找新问题', empty: '暂未找到有两份材料共同支持的新问题。' },
] as const
export interface Insight {
  lane?: Lane
  id: string; status: 'test' | 'check'; topic: string; question: string; value: string; why: string
  fit: string; hypothesis: string; baseline: string; steps: string[]; criteria: string[]; stop: string; caveat: string
  citations: (Link & { kind: 'paper' | 'news'; quote: string; context?: string; supports: string })[]
  resources?: Link[]
  current: number | null; previous: number | null; terms: string[]; trackers: string[]
  profile: { tasks: ResearchLink[]; documents: { name: string; line: string; terms: string[]; kind: string }[] }
}
export interface Report {
  version: string; created: string; model: string; metrics: Metrics; rows: Insight[]; omitted: number
  laneDates?: Partial<Record<Lane, string>>
  exclusions?: Record<string, number>
}
export interface Insights {
  days: number; model: string; configured: boolean; version: string; running: boolean; stale: boolean
  metrics: Metrics; report: Report | null; topics: Record<string, string>; holds: string[]
  linked: Record<string, { id: string; title: string }>
  feasibility: Record<string, Feasibility>
}

export const endpoint = '/planning/insights'
export interface UpdateStatus {
  enabled: boolean; pending: boolean; running: boolean; checked: number; saved: string; outcome: string
}
export const savedInsights = (days: number, signal: AbortSignal) =>
  judgment<Insights | null>(endpoint + '/saved?days=' + days, 'GET', undefined, signal)
export const insightStatus = (days: number, signal: AbortSignal) =>
  judgment<UpdateStatus>(endpoint + '/status?days=' + days, 'GET', undefined, signal)
export const loadInsights = (days: number, signal: AbortSignal) =>
  judgment<Insights>(endpoint + '?days=' + days, 'GET', undefined, signal)
export const generateInsights = (data: Insights) =>
  judgment<Insights>(endpoint, 'POST', { days: data.days, version: data.version })

export function stage(row: Insight, data: Insights) {
  if (data.linked[row.id]) return '已建任务'
  if (data.holds.includes(row.topic)) return '暂缓'
  if (!data.version) return '正在核对'
  if (data.stale) return '上次研判'
  return data.feasibility?.[row.id]?.label || '先核实条件'
}

// Count suggestions once per issue. An unchecked resource is neither a
// design error nor evidence that the resource is unavailable.
export function recurringIssues(data: Insights | undefined, rows: Insight[]) {
  if (!data?.version || data.stale) return []
  const entries = new Map<string, { key: string; label: string; hint: string; ids: Set<string>; order: number }>()
  function add(id: string, key: string, label: string, hint: string, order: number) {
    if (!entries.has(key)) entries.set(key, { key, label, hint, ids: new Set(), order })
    entries.get(key)!.ids.add(id)
  }
  for (const { id, topic } of rows) {
    if (data.linked[id] || data.holds.includes(topic)) continue
    for (const c of data.feasibility?.[id]?.checks ?? []) {
      if (c.state === 'confirmed') continue
      if (c.state === 'blocked') add(id, 'blocked-' + c.key, c.label + '受限', c.hint, 0)
      else if (c.warning) add(id, c.key, c.label + '待完善', c.hint, 1)
      else add(id, 'pending', '有条件待核实', '尚未核实的条件不代表已受限。请逐项核对来源、设备、操作和分工。', 2)
    }
  }
  return [...entries.values()].filter(item => item.ids.size > 1)
    .sort((a, b) => a.order - b.order || b.ids.size - a.ids.size)
}

export function reviewQuestion(row: Insight, check: Check | TestTarget) {
  // A proposed criterion may not exist in any linked task yet. Position in a
  // list carries no identity. Bind a task metric only on a unique exact match.
  const tasks = row.profile.tasks
  const target = 'id' in check ? check : undefined
  const matches = target ? tasks.flatMap(t => (t.indicators ?? [])
    .filter(i => i.label === target.label).map(i => ({ task: t.id, indicator: i.id }))) : []
  const match = matches.length === 1 ? matches[0] : undefined
  const task = match?.task ?? (!target && tasks.length === 1 ? tasks[0].id : undefined)
  return { name: 'visit-screening', query: {
    task, indicator: match?.indicator,
    keyword: task ? undefined : row.question,
    question: [task && row.question, target && '需核实「' + target.label + '」。', check.ask].filter(Boolean).join(' '),
  } }
}

export function relationship(row: Insight) {
  const task = row.profile.tasks[0]
  if (task?.assigned) return '在研任务攻关 · ' + task.title
  if (task) return '关联待分派任务 · ' + task.title
  const doc = row.profile.documents[0]
  return doc ? '科研基础延伸' : '前沿方向探索'
}

export function citedPassage(ref: Insight['citations'][number]) {
  const text = (ref.context || ref.quote).trim()
  if (!text || /[。！？.!?…]["’”）)]?$/u.test(text)) return text
  // Older reports may end inside a word. Keep the saved quote untouched.
  const boundary = text.replace(/\s+[a-z]$/u, '').trimEnd()
  return (boundary.includes(ref.quote) ? boundary : text) + '…'
}

function citation(ref: Insight['citations'][number]) {
  const url = safeExternalUrl(ref.url)
  const name = markdown(ref.title)
  return (ref.kind === 'paper' ? '论文' : '新闻') + '　' +
    (url ? '[' + name + '](<' + url.replace(/[<>]/gu, encodeURIComponent) + '>)' : name) +
    '　' + markdown(ref.date || '') + '\n' + markdown(ref.supports) + '\n> ' + markdown(citedPassage(ref))
}

export function exportInsight(data: Insights, row: Insight) {
  const report = data.report!
  const review = data.feasibility?.[row.id]
  const period = report.metrics.current
  const created = (row.lane && report.laneDates?.[row.lane]) || report.created
  const content = [
    '# ' + markdown(row.question),
    [stage(row, data), relationship(row), period.from + ' 至 ' + period.to].map(markdown).join('　·　'),
    ...(review ? [
      '## 实验可行性',
      markdown((data.stale ? '上次研判 · ' : '') + review.label + '　已确认 ' + review.confirmed + '/' + review.checks.length +
        (review.updated ? '　核对时间 ' + review.updated.slice(0, 16).replace('T', ' ') : '')),
      '下一步　' + markdown(review.next),
      review.checks.map(c => '- ' + markdown([c.label, reviewStates[c.state],
        c.key !== 'division' && c.proposal, c.state !== 'confirmed' && (c.warning || c.hint)].filter(Boolean).join('　'))).join('\n'),
      '核对状态来自本地记录，未附内部备注。可开展验证不代表已达到指标。',
    ] : []),
    '## 为什么值得做', markdown(row.value), markdown(row.why),
    '## 研究基础与限制', markdown(row.fit), markdown(row.caveat),
    ...row.profile.tasks.map(t => markdown((t.assigned ? '在研' : '待分派') + ' · ' + t.title) +
      (t.indicators?.map(i => '\n- ' + markdown(i.label + '　' + i.status)).join('') || '')),
    '## 怎么验证', '**假设**　' + markdown(row.hypothesis), '**对照**　' + markdown(row.baseline),
    row.steps.map((s, i) => (i + 1) + '. ' + markdown(s)).join('\n'),
    '### 逐项验证办法',
    ...(review?.targets?.length ? review.targets.map((t, i) => [
      '**' + (i + 1) + '. ' + markdown(t.label) + '**　' + (t.proposed ? '拟议方案' : '本地核对建议'),
      markdown(t.method), '复核材料　' + markdown(t.record),
      ...(t.rule !== t.label ? ['判据　' + markdown(t.rule)] : []),
      ...(t.warning ? ['待明确　' + markdown(t.warning)] : []),
    ].join('\n')) : [row.criteria.map(s => '- ' + markdown(s)).join('\n')]),
    '**暂停条件**　' + markdown(row.stop), '## 资料依据', ...row.citations.map(citation),
    ...(row.resources || []).map(source => '补充阅读　' + markdown(source.title) + '　' + (safeExternalUrl(source.url) || '')),
    '由 ' + markdown(report.model) + ' 于 ' + created.slice(0, 16).replace('T', ' ') +
      ' 辅助研判。引文已与收录材料比对，研究假设与可行性仍须人工确认。' + (data.stale ? '资料已更新，本页为上次研判。' : ''),
  ].join('\n\n')
  return downloadJudgmentPdf('攻关建议-' + period.to + '-' + row.id.slice(0, 4), content)
}
