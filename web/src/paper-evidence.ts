import { saveTable } from './experiment-review'
import { category, type Declaration, type PublicMaterial } from './work-evidence'

export interface PaperStats {
  documents: number
  editions: number
  coverage: Record<string, number>
  fields: Record<string, number>
  state: string
}
export interface Span {
  location?: string
  page: number
  quote: string
}
export interface PaperClaim extends Span {
  id: string
  kind: string
  mode: string
  url: string
  heading: string
  comparative: boolean
  scopeOnly?: boolean
  conditions: string[]
  values: { text: string; kind: string; qualifier?: string; observed?: boolean }[]
  simulationContext?: Span
}
export interface PaperLimit extends Span {
  url: string
  label: string
}
export interface PaperHit extends Span {
  limitations?: PaperLimit[]
  document: string
  fact: string
  title: string
  direct: boolean
  publicationOnly?: boolean
  reviewNote?: string
  scope?: Span & { url: string; fact: string }
  url: string
  mode: string
  name: string
  ownerLabel: string
  roleCount: number
  values: PaperClaim['values']
  settings: string[]
}
export interface PaperSummary {
  id: string
  title: string
  url: string
  edition: string
  coverage: string
  origin: string
  total: number | null
  pages: number
  readable: number
  institutionCount: number
  roleCount: number
  counts: Record<string, number>
}
export interface PaperDetail extends PaperSummary {
  declarations?: Declaration[]
  materials?: PublicMaterial[]
  limitations?: PaperLimit[]
  credit: {
    people: { name: string; page: number; line: string; link: string; affiliation: string; affiliationLine: string }[]
    affiliations: string[]
    roles: (Span & { name: string; role: string })[]
  }
  facts: PaperClaim[]
  digest: string
}
export interface PaperResults {
  total: number
  offset: number
  results: PaperSummary[]
  labels: Record<string, string>
}
export const origin: Record<string, string> = {
  html: '出版方网页正文', xml: '结构化全文', public: '已有公开链接', archive: '本地逐页归档', local: '本地 PDF', fragment: '仅有截页',
}
export const coverage: Record<string, string> = { full: '逐页可读', partial: '部分可读', fragment: '仅核署名' }
export const affiliations: Record<string, string> = {
  marker: '署名标号', adjacent: '相邻署名块，待核', metadata: '署名与书目交叉核对', byline: '仅核到姓名',
}

export const locator = (item: {location?: string; page: number}) => item.location || ('第 ' + item.page + ' 页')
export const isSectioned = (item: PaperSummary) => ['html', 'xml'].includes(item.origin)

export function amounts(values: PaperClaim['values']) {
  return values.map(v => [v.qualifier, v.text].filter(Boolean).join(' ') + (v.observed ? '（原文明示测量）' : '')).join('、')
}
export function exportArticle(paper: PaperDetail) {
  const { url, title, edition, credit, facts } = paper
  const cols = ['论文', '版本', '覆盖', '类型', '作者', '机构或职责', '原句 / 署名', '原文数字', '条件线索', '原文位置', '原文链接', '口径提醒']
  const common = [title, edition, isSectioned(paper) ? '按章节可读' : coverage[paper.coverage]]
  const rows: string[][] = [
    cols,
    ...credit.people.map(p => [...common, '署名', p.name, p.affiliation, [p.line, p.affiliationLine].filter(Boolean).join(' / '),
      '', '', String(p.page), url + '#page=' + p.page, affiliations[p.link] + '，不自动认定分工']),
    ...credit.roles.map(r => [...common, '作者分工', r.name, r.role, r.quote, '', '', String(r.page), url + '#page=' + r.page, '不推定机构承担全部实验']),
    ...(paper.declarations ?? []).map(r => [...common, '出版方分工声明', r.name, r.role, r.quote, '', '', '', r.url, '出版方单列的分工，仅按声明核对']),
    ...(paper.materials ?? []).map(r => [...common, category[r.kind], '', r.package ?? r.format, r.conclusion || r.sha, '', '', '', r.url, '核对材料类型和适用范围']),
    ...(paper.limitations || []).map(r => [...common, r.label, '', '', r.quote, '', '', locator(r), r.url,
      '同篇论文的限制或反例，需要核对适用范围，不用于证明达标']),
    ...facts.map(r => [...common, r.scopeOnly ? '对象或设置，仅供定位' : r.mode, '', '', r.quote, amounts(r.values), r.conditions.join('、'), locator(r), r.url,
      [r.comparative ? '含相对值或对比项' : '', r.simulationContext ? '另有仿真描述，' + locator(r.simulationContext) : '',
        '需回查原文及条件'].filter(Boolean).join('。')]),
  ]
  saveTable('论文证据-' + title, rows)
}
