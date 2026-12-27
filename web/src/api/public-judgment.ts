import { visitForStudy, type Capability, type Comparison, type SurveyResult, type Visit, type VisitGroup } from '../ic-judgment'
import type { ResearchSubject } from '../research-subjects'
import type { TechnologyEvent } from './ic-editor'
import { canScreen, emptyFilters, filterKeys, withoutFilter, type Filters } from '../visit-screening'

interface Snapshot {
  subjects: ResearchSubject[]
  cards: Record<string, Capability>
  comparisons: Record<string, Comparison>
  surveys: Record<string, SurveyResult>
  progress?: Record<string, TechnologyEvent[]>
}
let pending: Promise<Snapshot> | undefined
export function publicData(): Promise<Snapshot> {
  return pending ??= fetch(import.meta.env.BASE_URL + 'data/judgment.json').then(response => {
    if (!response.ok) throw new Error('公开研判资料加载失败，请刷新重试。')
    return response.json()
  }).catch(error => { pending = undefined; throw error })
}

function storageKey(id: string) {
  return 'ai4s:' + location.pathname + ':owners:' + id
}
function comparison(data: Snapshot, id: string) {
  if (!Object.prototype.hasOwnProperty.call(data.comparisons, id)) throw new Error('公开版仅提供 RTL 和 HBM 示例。')
  const base = data.comparisons[id]
  const saved = JSON.parse(localStorage.getItem(storageKey(id)) || '[]')
  const owners = base.peers.filter(row => row.scope !== 'person' && Array.isArray(saved) && saved.includes(row.id))
  const peers = base.peers.filter(row => !owners.includes(row))
  const decisions = base.decisions?.map(item => {
    const views = owners.flatMap(owner => owner.assessment?.[item.id] ?? []).map(o => ({...o, reports: [], internal:''}))
    const offers = item.offers.filter(offer => peers.some(t => t.id === offer.id))
    let action = offers.length ? '先核对候选队伍的成果' : '补充材料后再确定承担队伍'
    if (views.some(o => o.conflict)) action = '先核对相互矛盾的记录'
    else if (views.some(o => o.state === 'gap')) action = '先补齐这项缺口'
    else if (views.some(o => o.state === 'missing')) action = '请承担队伍补充材料'
    else if (views.some(o => o.state === 'limited')) action = '请双方统一测试条件'
    else if (views.length) action = views.every(o => ['pass', 'strength'].includes(o.state))
      ? '留存达标依据，复核适用范围' : '核实成果能否用于本任务'
    return {...item, owners: views, offers, action}
  })
  return { ...base, owners, peers, decisions, config: { owners: owners.map(row => row.id),
    topic: base.task.topic, indicators: base.indicators.map(row => row.id) } }
}

function includesTerm(text: string, value: string) {
  const term = value.trim().toLowerCase()
  if (term === '大模型推理') return /大模型推理|大模型解码|大语言模型推理|llm[ -](inference|decoding|serving)|large language model inference/i.test(text)
  return text.toLowerCase().includes(term)
}

// The same institution can have several studies. Extra filters must be
// satisfied by one study, even when their intersection is computed offline.
function refineStudy(row: Visit, f: Filters, scoped?: SurveyResult): Visit[] {
  if (!row.sources.some(s => s.studyId) || !(f.keyword || f.capability || f.material || (f.task && f.direction))) return [row]
  const scopedSources = scoped?.groups.priority?.find(r => r.id === row.id)?.sources || []
  const sources = row.sources.filter(source => {
    if (scoped && !scopedSources.some(s => s.url === source.url)) return false
    return row.matchedWorks.some(work => {
      if (work.studyId !== source.studyId || (f.material && work.materialId !== f.material)) return false
      const text = [source.title, source.aiUse, work.title, work.reason, work.role, work.stage].join(' ')
      if (!includesTerm(text, f.keyword)) return false
      if (/^(流片验证|样片实测|硅后实测|板级实测|板级测试)$/.test(f.capability))
        return ['A','B'].includes(work.grade || '') && !/预计|计划|待核|尚未|未见/.test(work.stage || '')
          && (work.stage || '').includes(f.capability)
      return includesTerm(text, f.capability)
    })
  })
  if (!sources.length) return []
  const lead = sources[0] === row.sources[0] ? row : visitForStudy(row, sources[0])
  return [{ ...lead, sources, matchedWorks: row.matchedWorks.filter(w => sources.some(s => s.studyId === w.studyId)) }]
}

function survey(data: Snapshot, f: Filters, explain = true): SurveyResult {
  const routes = data.surveys.all.options?.directionRoutes
  if (routes && Object.prototype.hasOwnProperty.call(routes, f.direction)) f = { ...f, direction: routes[f.direction] }
  const task = Object.prototype.hasOwnProperty.call(data.comparisons, f.task) ? comparison(data, f.task) : undefined
  const focus = task?.decisions?.find(item => item.id === f.indicator)
  const scoped = f.direction ? data.surveys['topic/' + f.direction] : undefined
  const scopeIds = scoped && new Set(Object.values(scoped.groups).flat().map(t => t.id))
  const focused = focus && data.surveys['indicator/' + f.task + '/' + focus.id]
  const groupSet = focused || (task ? data.surveys[f.task] : scoped || data.surveys.all)
  const base = groupSet.options || data.surveys.all.options
  const options = { ...base, taskGoal: task?.task.question, tasks: base.tasks.map(t => ({ ...t, indicators: t.indicators ?? data.comparisons[t.id]?.indicators })) }
  const groups: SurveyResult['groups'] = {}
  if (f.task && !task) return { ...groupSet, options, groups, relax: ['task'] }
  if (f.indicator && !focused) return { ...groupSet, options: { ...options, indicators: task?.indicators }, groups, relax: ['indicator'] }
  if (canScreen(f)) {
    const subjects = new Map(data.subjects.map(s => [s.id, s]))
    for (const key of Object.keys(groupSet.groups) as VisitGroup[]) {
      groups[key] = groupSet.groups[key]!.filter(row => {
        const subject = subjects.get(row.id)
        return (!f.subject || f.subject === row.id)
          && (!f.indicator || focus?.offers.some(offer => offer.id === row.id))
          && (!f.organization || row.organizationIds?.includes(f.organization) || subject?.parentId === f.organization)
          && (!f.material || row.matchedWorks.some(w => w.materialId === f.material))
          && (!f.types.length || f.types.includes(row.unitType))
          && (!f.regions.length || f.regions.some(r => row.regions?.includes(r) || r === row.city))
          && (!f.scopes.length || f.scopes.includes(row.scope))
          && (!f.direction || (scopeIds ? scopeIds.has(row.id) : row.matchedWorks.some(w => w.formalTopics?.includes(f.direction))))
          && (key === 'priority' && row.sources.some(s => s.studyId)
            || !(f.keyword || f.capability || f.material) || row.matchedWorks.some(work => {
              if (f.material && work.materialId !== f.material) return false
              if (f.direction && f.task && !work.formalTopics?.includes(f.direction)
                && !Object.values(scoped?.groups || {}).flat().some(peer => peer.id === row.id &&
                  peer.matchedWorks.some(other => work.sources.some(a => other.sources.some(b => b.url === a.url))))) return false
              const text = [work.title, work.reason, work.role, work.stage].join(' ')
              if (!includesTerm(text, f.keyword)) return false
              if (/^(流片验证|样片实测|硅后实测|板级实测|板级测试)$/.test(f.capability)) {
                return ['A','B'].includes(work.grade || work.sources[0]?.grade || '') && !/预计|计划|待核|尚未|未见/.test(work.stage || '')
                  && (work.stage || '').includes(f.capability)
              }
              return includesTerm(text, f.capability)
            }))
      }).flatMap(row => key === 'priority' ? refineStudy(row, f, scoped) : [row])
        .map(row => ({ ...row, group: key, contact: { status: 'unknown' as const, date: '', contact: '' } }))
    }
  }
  const relaxCounts: Record<string, number> = {}
  if (explain && canScreen(f) && !Object.values(groups).some(rows => rows.length)) {
    for (const key of filterKeys.filter(k => f[k].length)) {
      const alternate = withoutFilter(f, key)
      if (!canScreen(alternate)) continue
      const count = Object.values(survey(data, alternate, false).groups).flat().length
      if (count) relaxCounts[key] = count
    }
  }
  return { ...groupSet, options: { ...options, indicators:task?.indicators }, groups, relax: Object.keys(relaxCounts), relaxCounts }
}

export async function publicJudgment(path: string, method: string, body: unknown) {
  const data = await publicData()
  const entries = Object.values(data.comparisons)
  if (path === '/tasks') return { tasks: entries.map(c => c.task), topics: entries[0].formalTopics }
  if (path === '/survey') return survey(data, { ...emptyFilters(), ...body as Partial<Filters> })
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
