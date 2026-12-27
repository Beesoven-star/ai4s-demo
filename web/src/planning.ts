import { decisionFocus, decisionOverview, decisionState, evidenceMarkdown, judgment, markdown, type Comparison } from './ic-judgment'
import { IS_STATIC } from './static-mode'
import { safeExternalUrl } from './api/discovery'

export const states = { verify: '优先验证', evidence: '先补充证据', watch: '持续观察', hold: '暂缓', linked: '已转任务' }
export type State = keyof typeof states
export interface Link { title: string; url: string; date?: string; source?: string; id?: string; use?: string }
interface Development { title: string; reports: Link[]; date: string; technical: boolean; business?: boolean; highlight?: boolean; boundary?: string; stage?: string; progress?: string }
interface Paper extends Link {
  technical: boolean; abstract: boolean; local: boolean
  subjects: { id: string; name: string; role: string }[]
}
export interface Review {
  version: number; demand: string; constraint: string; reference: string; hold: boolean; revisit: string | null
}
interface Period {
  from: string; to: string; reports: number; events: number; covered: number; unassigned: Link[]; excluded: number
  media: number; common: { media: number; events: number; covered: number }
}
interface Signals {
  events: number; media: number; days: number; broad: number; reports: number; technical: number
  sources: Record<string, number>; thirds?: number[]; common: number
  candidate?: { events: number; media: number; days: number; latest: string }
}
export interface Lead { id: string; name: string; title: string; question: string; boundary: string; news: Link[]; current: number; previous: number }
export interface Proposal {
  topic: string; name: string; focus: string; title: string; rationale: string; route: string; criteria: string[]; needs: string; stop: string
  current: Signals; previous: Signals; events: Development[]; earlier: Development[]; trend: string; delta: number | null
  commonTrend: string; commonDelta: number | null
  papers: Paper[]; technicalPapers: number; paperCount: number; references: Link[]; standard?: Link; gaps: string[]
  evaluation?: { through: string; stage: string; limits: string }
  status: State; signalStatus?: State; review?: Partial<Review> & { updated?: string }; version?: string
  leads: Lead[]; query: string
  tasks?: { id: string; title: string; assigned: boolean; origin: string; lead: string }[]
}
export interface Board {
  days: number; current: Period; previous: Period; rows: Proposal[]; totals: { news: number; papers: number; extra: number }
}
export interface Origin {
  criteria?: string[]
  days: number; topic: string; focus: string; status: string; from: string; date: string; rationale: string; stop: string
  events: number | null; previous: number | null; media: number | null; news: Link[]; papers: Link[]; resources: Link[]; gaps: string[]
  lead?: string; basis?: string; hypothesis?: string; baseline?: string; steps?: string[]; model?: string
  total?: number; priorTotal?: number; trend?: string; commonTrend?: string; boundary?: string
}

export async function loadBoard(days: number, signal: AbortSignal) {
  if (!IS_STATIC) return judgment<Board>('/planning?days=' + days, 'GET', undefined, signal)
  const { loadSnapshot } = await import('./api/static-data')
  const result = (await loadSnapshot(signal)).ic_planning?.[days]
  if (!result) throw new Error('本次静态快照尚未包含攻关建议，请重新导出展示数据。')
  return result
}

export function lead(row: Proposal) {
  return row.events.find(e => e.highlight) ?? row.events.find(e => e.technical) ?? row.events[0]
}

export function share(events: number, total: number) {
  return total ? (100 * events / total).toFixed(1) + '%' : '—'
}

export function change(row: Proposal) {
  if (row.delta == null) return row.trend
  return row.trend + '（' + (row.delta > 0 ? '+' : '') + row.delta.toFixed(1) + ' 个百分点）'
}

export function comparison(board: Board, row: Proposal) {
  const a = board.current.common, b = board.previous.common
  if (!a?.media) return '两期没有共同媒体，无法在相同来源内对照。'
  const previous = share(row.previous.common, b.events)
  const current = share(row.current.common, a.events)
  const result = '只看两期都有报道的 ' + a.media + ' 家媒体，方向占比从 ' + previous + ' 变为 ' + current + '。'
  if (row.commonDelta == null) return result + '共同媒体或报道天数不足，暂不判断趋势。'
  if (row.commonTrend === '少量线索') return result + '两期合计不足三组，暂不判断趋势。'
  if (row.trend !== row.commonTrend) return result + '两种口径的判断不同，先核对新增来源。'
  if (row.trend === '占比下降' && row.current.events > row.previous.events)
    return result + '事件数增加，但两种口径的占比都下降。'
  return result
}

export function nextAction(row: Proposal) {
  if (row.status === 'hold') return '按本地研判暂缓，复查资源与反证后再决定是否启动。'
  if (row.status === 'linked') return '先对照已建任务的核对指标与最新证据，再决定是否调整路线。'
  if (row.status === 'watch') return '本期没有匹配该方向的合格报道。保留问题，等新进展出现后再评估。'
  if (row.status === 'evidence') return row.gaps[0] || '先核对原始证据。'
  return row.route
}

export function draft(row: Proposal, question?: Lead) {
  if (question) return {
    title: ('补证 · ' + question.name).slice(0, 160),
    goal: [question.question, '先核对近期进展“' + question.title + '”。', question.boundary].join('\n').slice(0, 1200),
    criteria: ['追溯进展至原始论文、公告或规范，核对发布日期和版本',
      '记录原始条件、对照与不确定项，分清计划、仿真和实测',
      '寻找独立材料或反证，逐项回答跟踪问题并提出下一步验证条件'].join('\n'),
  }
  const investigate = row.status === 'evidence'
  return {
    title: investigate ? '补证 · ' + row.focus : row.title,
    goal: investigate ? row.gaps.join('\n') + '\n核对后再决定是否开展“' + row.title + '”。'
      : row.route + '\n启动前确认' + row.needs + '。\n' + row.stop,
    criteria: (investigate ? ['追溯关键报道至原始发布或论文，记录日期、链接与转引关系',
      '对照“' + row.focus + '”提取测试条件、基线和无法比较的项目',
      '核查' + row.needs + '，交付证据清单及继续或暂缓的理由'] : row.criteria).join('\n'),
  }
}

function cite(link: Link) {
  const href = safeExternalUrl(link.url)
  const label = markdown(link.title)
  return (href ? '[' + label + '](<' + href + '>)' : label) + ' ' +
    [link.source, link.date, link.use].filter(Boolean).map(v => markdown(v!)).join(' · ')
}

function compact(link: Link, max = 80) {
  const title = link.title.length > max ? link.title.slice(0,max) + '…' : link.title
  return cite({title, url: link.url, date: link.date})
}

function periodLine(board: Board, r: Proposal) {
  const a = r.current, b = r.previous
  return '本期 ' + a.events + ' 组（' + share(a.events,board.current.events) + '），前期 ' + b.events +
    ' 组（' + share(b.events,board.previous.events) + '）。本期覆盖 ' + a.media + ' 家媒体，' + a.days + ' 个报道日。'
}

export function agenda(rows: Proposal[]) {
  const verify = rows.filter(r => r.status === 'verify')
  const existing = verify.find(r => r.tasks?.some(t => t.assigned))
  const choices: {label:string; row:Proposal; step:string}[] = []
  if (existing) choices.push({label:'复核在研范围',row:existing,step:'先对照同专题在研任务，核实是否可复用数据和验证流程，避免重复建项。'})
  const fresh = verify.find(r => r !== existing && !r.tasks?.length) || verify.find(r => r !== existing)
  if (fresh) choices.push({label:'小范围验证',row:fresh,step:fresh.route})
  const evidence = rows.filter(r => r.status === 'evidence')
  const missing = evidence.find(r => lead(r)?.technical && lead(r)?.boundary) || evidence.find(r => r.current.technical) || evidence[0]
  if (missing) choices.push({label:'先补原始依据',row:missing,step:nextAction(missing)})
  return choices
}

export function taskDiscussion(data: Comparison) {
  const items = data.decisions || []
  const focus = decisionFocus(data)
  if (!data.owners.length || !focus) return []
  const state = decisionState(focus)
  const source = focus.owners.find(o => o.state === state.key)?.basis[0]?.evidence
  const support = focus.offers[0]
  const lines = ['## 在研任务先核实什么', '',
    markdown(data.task.title) + (data.owners.length === 1 ? '　·　' + decisionOverview(items) : '') + '。', '',
    markdown(focus.label) + '　·　' + markdown(focus.action) + '。' +
      (state.key === 'missing' ? '未见公开材料，暂不能判断是否达标。' : ''), '',
    '建议问　' + markdown(focus.question), '']
  if (source && (source.grade === 'A' || source.grade === 'B')) lines.push('公开依据　' + evidenceMarkdown(source), '')
  if (support) lines.push((support.limited ? '方法参考　' : '可向其核实　') + markdown(support.name) + '　' +
    markdown(support.hint) + '　' + evidenceMarkdown(support.source), '')
  return lines
}

export function brief(board: Board, single?: Proposal, assigned?: Comparison) {
  const {current:a,previous:b,rows} = board
  const lines = ['# ' + (single ? single.focus : '集成电路任务部署简报'), '',
    '> ' + a.from + ' 至 ' + a.to + '　｜　对照期 ' + b.from + ' 至 ' + b.to + '　｜　讨论稿', '',
    '全库热点事件由前期 ' + b.events + ' 组变为本期 ' + a.events + ' 组，有合格报道的天数分别为 ' + b.covered + ' 天和 ' + a.covered +
      ' 天。下列占比以各期全库事件为分母，受来源覆盖影响。', '']
  if (!single) {
    const counts = (Object.keys(states) as State[]).map(k => ({label:states[k], n:rows.filter(r=>r.status===k).length}))
    lines.push(counts.filter(c=>c.n).map(c=>c.label+' '+c.n+' 项').join('　｜　'), '')
    for (const {label,row:r,step} of agenda(rows)) {
      const event = lead(r)!
      lines.push('## ' + label + '　·　' + r.focus, '', periodLine(board,r), '',
        comparison(board,r), '',
        (event.technical ? '进展　' : '背景　') + compact({title:event.title, url:event.reports[0]!.url,date:event.date},56), '',
        '限制　' + markdown(event.boundary || r.rationale), '',
        '建议　' + step, '',
        r.status==='evidence' ? '需核查　' + r.needs + '。' : '首轮交付　' + r.criteria[0] + '。' + r.stop, '')
    }
    if (!agenda(rows).length) lines.push('当前没有符合新验证或补证条件的方向。先回看已建任务、暂缓原因和新线索。', '')
    lines.push('## 复查安排', '', '建议首周确认需求、责任角色与基线。第 2 至 4 周复核运行记录、失败样例和资源约束，决定继续、调整或暂缓。', '',
      '> 每类至多一项。优先验证须排除融资等标题后仍有两日、两家媒体、两组事件及近七天报道，并匹配技术报道和论文题名。不同媒体可能同源，须回到原文核实。')
  } else {
    const r = single, event = lead(r)
    lines.push('## ' + states[r.status] + '　·　' + r.title, '', periodLine(board,r) + change(r) + '。', '')
    lines.push(comparison(board,r),'')
    if (event) lines.push((event.technical ? '进展　' : '背景　') + compact({title:event.title,url:event.reports[0]!.url,date:event.date}), '',
      ...(event.boundary ? [markdown(event.boundary), ''] : []))
    lines.push(r.rationale,'','## 建议安排','',nextAction(r),'')
    if (['verify','evidence'].includes(r.status)) lines.push(...draft(r).criteria.split('\n').map(c => '- '+c), '')
    lines.push('所需条件　' + r.needs + '。', '', '暂停条件　' + r.stop, '')
    if (assigned && r.tasks?.some(t => t.id === assigned.task.id && t.assigned)) lines.push(...taskDiscussion(assigned))
    lines.push('## 依据与核查入口', '')
    for (const p of r.papers.slice(0,2)) lines.push('- 论文线索　' + compact(p,95))
    for (const ref of r.references) lines.push('- ' + compact(ref) + '　' + ref.use)
    if (r.standard) lines.push('- 已发布标准　' + compact(r.standard))
    lines.push('', '> 题名匹配用于选择核查入口。所列验证方案和分工供讨论，尚需核对原始条件及团队资源。')
  }
  return lines.join('\n')
}

export function report(board: Board, rows: Proposal[]) {
  const { current: now, previous: past } = board
  const lines = ['# 任务部署与攻关', '', '本期 ' + now.from + ' 至 ' + now.to + '，前期 ' + past.from + ' 至 ' + past.to + '。',
    '两期全库热点事件分别为 ' + now.events + '、' + past.events + ' 组，有报道的天数分别为 ' + now.covered + '、' + past.covered + ' 天。', '',
    '按报道发布日期分组，同一事件可跨专题。占比以各期全部热点事件为分母。题名命中只提供核查线索，不能据此确认技术成熟度或团队能力。', '',
    '融资、涨价等标题计入关注度，筛选任务时剔除。优先验证要求余下至少两组事件、两家媒体、两个报道日，近七天有报道，且技术报道与论文题名均有匹配。建议供讨论，未作任务指派。', '']
  for (const row of rows) {
    const signal = lead(row)
    const action = draft(row)
    lines.push('## ' + row.focus + ' · ' + states[row.status], '',
      '本期 ' + row.current.events + ' 组（' + share(row.current.events, now.events) + '），前期 ' + row.previous.events +
      ' 组（' + share(row.previous.events, past.events) + '）。本期覆盖 ' + row.current.media + ' 家媒体。' + change(row) + '。', '')
    lines.push(comparison(board,row), '')
    const relevant = row.current.candidate
    if (relevant && relevant.events !== row.current.events)
      lines.push('剔除融资、订单等标题后，余下 ' + relevant.events + ' 组，覆盖 ' + relevant.media + ' 家媒体和 ' + relevant.days + ' 个报道日。','')
    if (signal) lines.push((signal.technical ? '代表进展 · ' : '背景线索 · ') + markdown(signal.title), ...(signal.boundary ? [markdown(signal.boundary)] : []), '')
    lines.push('**建议**　' + nextAction(row), '', '待验证问题 · ' + row.title, row.rationale, '')
    if (row.status === 'verify' || row.status === 'evidence') {
      lines.push('### ' + (row.status === 'evidence' ? '补证交付' : '验证交付'), '',
        ...action.criteria.split('\n').map(c => '- ' + c), '', '所需条件 · ' + row.needs + '。', row.stop, '')
    }
    if (row.gaps.length) lines.push('尚缺依据', ...row.gaps.map(g => '- ' + g), '')
    if (row.evaluation) lines.push('专题评价边界（截至 ' + row.evaluation.through + '）', markdown(row.evaluation.limits), '')
    if (row.leads.length) lines.push('### 同专题跟踪问题', '', ...row.leads.slice(0, 2).map(q =>
      '- ' + markdown(q.question) + '　' + cite(q.news[0]!)), '')
    const articles = [...new Set([signal, ...row.events].filter(Boolean))].slice(0, 3)
    lines.push('### 核查入口', '', ...articles.map(e => '- 报道 · ' + cite(e.reports[0]!)),
      ...row.papers.slice(0, 3).map(p => '- 论文 · ' + cite(p)),
      ...row.references.map(r => '- 参考 · ' + cite(r)), ...(row.standard ? ['- 已发布标准 · ' + cite(row.standard)] : []), '')
  }
  return lines.join('\n')
}
