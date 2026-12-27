import type { LocationQuery } from 'vue-router'
import type { AgendaPlan } from './visit-book'
import type { Issue, SurveyResult, Visit, VisitAdvice, VisitGroup } from './ic-judgment'

export function screeningReason(row: Visit, plan?: AgendaPlan) {
  const lead = row.sources[0]
  // Only describe a result tied to the source shown next to this specific subject.
  if (!lead || !plan || row.topicOnly || row.studyFocus) return row.reason
  const urls = new Set([lead.url])
  // A DOI and the linked manuscript can be two sources of the same work.
  const works = row.matchedWorks.filter(w => (w.grade === 'A' || w.grade === 'B') &&
    w.sources.some(s => s.url === lead.url))
  if (works.length === 1) {
    for (const s of works[0].sources) if (s.grade !== 'internal') urls.add(s.url)
  }
  const offer = plan.entries.find(i => i.taskId === plan.taskId && i.subjectId === row.id && i.workSummary &&
    (urls.has(i.workUrl) || i.sources.some(s => urls.has(s.url))))
  return offer?.workSummary || row.reason
}

// The search tab and old bookmarks both return to the same filters.
export function visitSearchQuery(query: LocationQuery) {
  const { view, entry, followTask, person, all, add, ...filters } = query
  return filters
}

export const groupLabels: Record<VisitGroup, string> = {
  priority: '建议优先拜访', potential: '潜在队伍', other: '了解即可',
}

export const filterLabels = {
  direction: '研究方向', keyword: '研究关键词', regions: '所在地区', types: '单位类型',
  capability: '关注能力', scopes: '对象层级', task: '任务需求', indicator: '任务指标',
  subject: '指定对象', organization: '所属机构', material: '限定资料',
}

export const emptyFilters = () => ({
  task: '', indicator: '', direction: '', keyword: '', regions: [] as string[], types: [] as string[],
  scopes: [] as string[], capability: '', subject: '', organization: '', material: '',
})
export type Filters = ReturnType<typeof emptyFilters>
export type FilterKey = keyof Filters
export const filterKeys = Object.keys(filterLabels) as FilterKey[]

export function hasFocus(f: Filters) {
  return Boolean(f.task || f.direction || f.keyword.trim() || f.capability.trim() || f.material)
}
export function canScreen(f: Filters) {
  return hasFocus(f) || Boolean(f.subject || f.organization || f.regions.length || f.types.length || f.scopes.length)
}

export function withoutFilter(f: Filters, key: FilterKey): Filters {
  return { ...f, [key]: emptyFilters()[key], ...(key === 'task' ? { indicator: '' } : {}) }
}

function agenda(issues: Issue[]) {
  const seen = new Set<string>()
  const linked = issues.filter(i => i.taskId && i.indicator)
  const limit = Math.max(3, new Set(linked.map(i => JSON.stringify([i.taskId, i.indicator]))).size)
  return [...linked, ...issues.filter(i => !i.taskId || !i.indicator)].filter(i => {
    const key = i.taskId && i.indicator ? JSON.stringify([i.taskId, i.indicator]) :
      i.text.normalize('NFKC').replace(/[\s\p{P}]/gu, '').toLowerCase()
    if (!key || seen.has(key) || !(i.url || i.source?.url)) return false
    seen.add(key)
    return true
  }).slice(0, limit)
}

function compareLeads(a: Visit, b: Visit) {
  const weight = (row: Visit) => ['A', 'B', 'C', 'D'].indexOf(row.sources[0]?.grade ?? 'D')
  const grade = (row: Visit) => weight(row) < 0 ? 4 : weight(row)
  return Number(!!a.topicOnly) - Number(!!b.topicOnly) || grade(a) - grade(b) ||
    (b.sources[0]?.date || b.latest || '').localeCompare(a.sources[0]?.date || a.latest || '')
}

// Optional analysis can supply questions, never upgrade a collaboration
// grade, change the group/order or reuse a different subject's evidence.
export function attachAdvice(data: SurveyResult, extra?: VisitAdvice): SurveyResult {
  if (!extra?.rows.length) return data
  const byId = new Map(extra.rows.map(row => [row.id, row]))
  const groups: SurveyResult['groups'] = {}
  for (const key of Object.keys(groupLabels) as VisitGroup[]) {
    groups[key] = (data.groups[key] ?? []).map((row): Visit => {
      const detail = byId.get(row.id)
      if (!detail?.sources[0]) return row
      byId.delete(row.id)
      const tasks = row.issues.filter(i => i.taskId)
      return { ...row, advice: detail.advice, adviceReason: detail.reason, paperId: detail.paperId,
        adviceSource: detail.sources[0], issues: agenda([...tasks, ...detail.issues, ...row.issues]),
        matchedWorks: [...row.matchedWorks, ...detail.matchedWorks.filter(w =>
          !row.matchedWorks.some(m => m.sources.some(s => w.sources.some(t => s.url === t.url))))] }
    })
  }
  // The local question retriever may find an additional attributed paper
  // or project. It has checked the filters, not the AI partnership.
  for (const detail of byId.values()) {
    if (!detail.sources[0]) continue
    groups.other!.push({ ...detail, group: 'other', adviceSource: detail.sources[0], adviceReason: detail.reason,
      reason: '问题检索补充的材料，合作分工与科研条件仍待核实。', issues: agenda(detail.issues) })
  }
  if (byId.size) groups.other!.sort(compareLeads)
  return { ...data, groups }
}

export function namedPeople(row: Visit) {
  const listed = row.sources.slice(0, 1).flatMap(s => s.parties?.filter(p => p.id === row.id && p.author && p.author !== row.name)
    .map(p => ({ id: '', name: p.author, role: '论文署名' })) ?? [])
  const people = [...row.people.map(p => ({ ...p, role: '团队成员' })),
    ...(row.publicationPeople ?? []).map(p => ({ ...p, role: '论文署名' })), ...listed]
  return people.filter((p, i) => p.name !== row.name &&
    people.findIndex(o => p.id ? o.id === p.id : o.name === p.name) === i)
}
