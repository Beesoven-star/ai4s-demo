import { safeExternalUrl } from './api/discovery'
import { saveTable } from './experiment-review'

export interface PublicMaterial {
  url: string; kind: string; format: string; sha: string; state: string; size: number
  source?: string; package?: string; files?: number; dataFiles?: number; conclusion?: string; publicationUrl?: string
  entries?: {name: string; size: number; sheets?: number; range?: string}[]
  sheets?: number; range?: string
  excerpts?: {quote: string; page?: number; kind: string}[]; characters?: number
  excerpt?: string; title?: string; roleCount?: number; full?: boolean; via: string
}
export interface Declaration {
  name: string; role: string; quote: string; page?: number; url: string; via: string
}
export interface RelatedPaper {
  title: string; doi: string; source: string; landing: string; catalogue: string; document: string; reviewedOn: string
  articleUrl: string; marker: string; total: number; pages?: number[]
  archives: {url: string; page: number; doi: string; files: {name: string; state: string; size: number; sha?: string}[]}[]
}
export interface ContributionNote {
  url: string; title: string; doi: string; reviewedOn: string; project: boolean
  people: { name: string; roles: string[] }[]
}
export interface CollectedWork {
  projectPapers?: RelatedPaper[]; contributionIndex?: ContributionNote[]
  identifiers: string[]; leads: number; grade: string
  key: string; name: string; title: string; url: string; checked: number; next: number
  document: string; reason: string; origin: string; coverage: string; articleUrl: string; state: string
  files: number; roles: number; acceptance: number; resources: number; retained?: number; attemptCount: number
}
export interface CollectionDetail extends CollectedWork {
  assets: PublicMaterial[]; credits: Declaration[]
  method?: string; citations?: {url: string; title: string; reviewedOn: string}[]
  attempts: {url: string; host: string; via: string; state: string; label: string; checked?: number}[]
}
export interface CollectionPage {
  total: number; offset: number; results: CollectedWork[]; state: string; updated?: number
  remaining: number; automatic: boolean
  stats: { total: number; teams: number; full: number; linked: number; acquired: number; alias: number;
    projectWorks?: number; projectTexts?: number; previewWorks?: number
    missing: number; missingWithId: number; leads: number; withLeads: number; files: number; distinctFiles: number; roles: number; acceptance: number; resources: number }
}

export const category: Record<string, string> = {
  editorial: '同行评议文件（不计作实验材料）', code: '代码仓库', supplement: '实验与补充材料', acceptance: '验收材料', roles: '分工声明',
  candidate: '候选论文', structured: '结构化原文', other: '相关文件', reproduction: '复现说明',
}
export const labels: Record<string, string> = {
  landing: '已找到入口', lead: '关联待核', verified: '文件已核验',
}
export const areas = [
  ['domestic', '国内队伍成果'], ['all', '全部队伍成果'], ['profiles', '待核队伍线索'],
]
export const modes = [
  ['', '全部'], ['added', '新增关联'], ['missing', '未关联正文'], ['full', '全文可读'],
  ['numbered', '缺正文 · 已核编号'], ['unresolved', '缺正文 · 编号待核'],
  ['project', '有项目引用论文'], ['preview', '有出版页分工线索'],
  ['files', '有补充文件'], ['acceptance', '有验收文件'], ['roles', '有个人分工'], ['resources', '有复现或代码入口'],
]
export function checkedAt(seconds?: number) {
  return seconds ? new Date(seconds * 1000).toLocaleDateString('zh-CN') : '待核'
}
export function sizeLabel(size: number) {
  return size >= 1e6 ? (size / 1e6).toFixed(1) + ' MB' : Math.ceil(size / 1e3) + ' KB'
}
export function groupDeclarations(rows: Declaration[]) {
  const people = new Map<string, { name: string; roles: string[]; entries: Declaration[] }>()
  for (const r of rows) {
    const person = people.get(r.name) ?? { name: r.name, roles: [] as string[], entries: [] as Declaration[] }
    if (!person.roles.includes(r.role)) person.roles.push(r.role)
    if (!person.entries.some(v => v.quote === r.quote && v.url === r.url)) person.entries.push(r)
    people.set(r.name, person)
  }
  return [...people.values()]
}

export function mainStatus(row: CollectedWork) {
  if (row.projectPapers?.length && !row.document && !['hold','conflict','retry'].includes(row.state)) {
    return '登记项目缺原件，另有引用论文'
  }
  if (row.projectPapers?.length && !row.document && row.state === 'retry') {
    return '登记项目原件待查，引用论文另列'
  }
  return row.reason
}
export const additionalColumns = ['项目引用论文与版本', '项目引用论文的实验归档', '出版页分工线索（单列，未经自动验证）']
export function additionalData(row?: CollectedWork | null) {
  return [
    row?.projectPapers?.map(p => [p.title, p.doi, safeExternalUrl(p.articleUrl || p.landing)].join(' ')).join(' ｜ ') ?? '',
    row?.projectPapers?.flatMap(p => p.archives.map(a => [a.doi, safeExternalUrl(a.url),
      ...a.files.map(f => f.name + (f.state === 'checked' ? ' 已核完整性' : ' 仅目录'))].join(' '))).join(' ｜ ') ?? '',
    row?.contributionIndex?.map(p => [p.doi, safeExternalUrl(p.url),
      ...p.people.map(v => v.name + ' ' + v.roles.join('、'))].join(' ｜ ')).join(' ｜ ') ?? '',
  ]
}
export function exportCollection(rows: CollectedWork[]) {
  if (rows.length && rows.every(row => row.grade === 'profile')) {
    saveTable('待核队伍线索', [
      ['队伍', '登记来源', '候选论文数', '核对情况', '核对日期'],
      ...rows.map(v => [v.name, safeExternalUrl(v.url) || '', String(v.leads), v.reason, checkedAt(v.checked)]),
    ])
    return
  }
  saveTable('队伍成果材料核对', [
    ['队伍', '成果', '登记来源', '已核 DOI', '正文状态', '正文入口', '补充文件数', '验收文件数', '有分工声明的人数',
      '代码或复现入口数', '核对日期', '复核提示', ...additionalColumns],
    ...rows.map(v => [v.name, v.title, safeExternalUrl(v.url) || '', v.identifiers.join('、'), mainStatus(v), safeExternalUrl(v.articleUrl) || '',
      String(v.files), String(v.acceptance), String(v.roles), String(v.resources), checkedAt(v.checked),
      '只列明已找到的材料。分工与署名需分别核对，下载到文件不代表指标达标。', ...additionalData(v)]),
  ])
}
