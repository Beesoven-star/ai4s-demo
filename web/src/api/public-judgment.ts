import type { Capability, Comparison, SurveyResult, VisitGroup } from '../ic-judgment'
import type { ResearchSubject } from '../research-subjects'

interface Snapshot {
  subjects: ResearchSubject[]
  cards: Record<string, Capability>
  comparisons: Record<string, Comparison>
  surveys: Record<string, SurveyResult>
}
let pending: Promise<Snapshot> | undefined
export function publicData() {
  return pending ??= fetch(import.meta.env.BASE_URL + 'data/judgment.json').then(response => {
    if (!response.ok) throw new Error('公开研判资料加载失败，请刷新重试。')
    return response.json()
  }).catch(error => { pending = undefined; throw error })
}

function storageKey(id: string) {
  return 'ai4s:' + location.pathname + ':owners:' + id
}
function comparison(data: Snapshot, id: string) {
  if (!Object.hasOwn(data.comparisons, id)) throw new Error('公开版仅提供 RTL 和 HBM 示例。')
  const base = data.comparisons[id]
  const saved = JSON.parse(localStorage.getItem(storageKey(id)) || '[]')
  const owners = base.peers.filter(row => Array.isArray(saved) && saved.includes(row.id))
  const peers = base.peers.filter(row => !owners.includes(row))
  return { ...base, owners, peers, config: { owners: owners.map(row => row.id),
    topic: base.task.topic, indicators: base.indicators.map(row => row.id) } }
}

interface Filters {
  task: string; types: string[]; scopes: string[]; regions: string[]; keyword: string
  capability: string; direction: string; subject: string; organization: string; material: string
}
function survey(data: Snapshot, f: Filters): SurveyResult {
  const groupSet = data.surveys[f.task === 'rtl' || f.task === 'hbm' ? f.task : 'all']
  const groups: SurveyResult['groups'] = {}
  if (Object.values(f).some(value => value.length)) {
    for (const key of Object.keys(groupSet.groups) as VisitGroup[]) {
      groups[key] = groupSet.groups[key]!.filter(row => {
        const text = [row.name, row.unit, row.reason, ...row.matchedIndicators,
          ...row.matchedWorks.flatMap(w => [w.title, w.reason, w.role])].join(' ').toLowerCase()
        return (!f.subject || f.subject === row.id)
          && (!f.organization || data.subjects.find(s => s.id === row.id)?.parentId === f.organization)
          && (!f.material || row.matchedWorks.some(w => w.materialId === f.material))
          && (!f.types.length || f.types.includes(row.unitType))
          && (!f.regions.length || f.regions.includes(row.city))
          && (!f.scopes.length || f.scopes.includes(row.scope))
          && (!f.direction || row.matchedWorks.some(w => w.formalTopics?.includes(f.direction)))
          && [f.keyword, f.capability].every(s => text.includes(s.trim().toLowerCase()))
      }).map(row => ({ ...row, contact: { status: 'unknown', date: '', contact: '' } }))
    }
  }
  const regions = Array.from(new Set(Object.values(groupSet.groups).flat().map(row => row.city).filter(Boolean))).sort()
  return { ...groupSet, options: { ...groupSet.options, regions }, groups }
}

export async function publicJudgment(path: string, method: string, body: unknown) {
  const data = await publicData()
  const entries = Object.values(data.comparisons)
  if (path === '/tasks') return { tasks: entries.map(c => c.task), topics: entries[0].formalTopics }
  if (path === '/survey') return survey(data, body as Filters)
  if (path === '/in-progress') return { tasks: entries.map(c => comparison(data, c.task.id))
    .filter(c => c.owners.length).map(c => ({ ...c.task, goal: c.task.question, topicName: c.formalTopics[c.task.topic],
      indicators: c.indicators, owners: c.owners.map(o => ({ id: o.id, name: o.name, stage: c.stages[o.level],
        workCount: o.works.length, indicatorCount: c.indicators.filter(i => o.matrix[i.id]?.length).length,
        latestWorkDate: o.works.map(w => w.date).sort().pop() })) })) }
  const match = /^\/comparison\/(rtl|hbm)(?:\?.*)?$/.exec(path)
  if (match) {
    const id = match[1]
    if (method === 'PUT') {
      const ids = (body as { owners: string[] }).owners
      localStorage.setItem(storageKey(id), JSON.stringify(ids))
    }
    return comparison(data, id)
  }
  throw new Error('此操作需要本地完整版。')
}
