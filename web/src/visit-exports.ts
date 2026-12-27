import { downloadJudgmentPdf, evidenceMarkdown, markdown, type Evidence } from './ic-judgment'
import { saveTable } from './experiment-review'
import { byPerson, people, visitDetails, type Saved } from './visit-book'

const plain = (value: string) => markdown(value).replace(/([*_~\x60#!])/gu, '\\$1')
const compact = (values: (string | undefined)[]) => Array.from(new Set(values.filter(Boolean))).join(' · ')
const summary = (items: Saved[]) => '> ' + byPerson(items).length + ' 个对象 · ' + items.length + ' 条记录'

export function visitSheet(items: Saved[]) {
  return ['# 拜访清单', '', summary(items), '',
    '| 调研对象 | 任务与指标 | 调研理由 | 具体问题 |',
    '| --- | --- | --- | --- |',
    ...items.map(item => {
      const who = people.value.get(item.subjectId)
      const { title, reason, questions } = visitDetails(item)
      return '| ' + [compact([item.name, who?.unit, who?.city]), compact([item.taskTitle, title]),
        reason, questions.join('　')].map(plain).join(' | ') + ' |'
    })]
}

// Prefer the original citation when another question points to the same work by URL.
function meetingSources(sources: Evidence[]) {
  const byUrl = new Map<string, Evidence>()
  for (const source of sources) {
    const prior = byUrl.get(source.url)
    if (!prior || (!prior.grade && source.grade) || prior.title === '相关成果') byUrl.set(source.url, source)
    else if (prior.grade && prior.grade === source.grade && !prior.title.split(' / ').includes(source.title)) {
      byUrl.set(source.url, { ...prior, title: prior.title + ' / ' + source.title })
    }
  }
  return Array.from(byUrl.values())
}

export function visitBrief(items: Saved[]) {
  return ['# 会见准备材料', '', summary(items), '',
    ...byPerson(items).flatMap(({id, name, items: rows}) => {
      const who = people.value.get(id)
      const location = compact([who?.unit !== name ? who?.unit : '', who?.city])
      const details = rows.map(visitDetails)
      const papers = meetingSources(details.flatMap(d => d.sources))
      return ['## ' + plain(name), '',
        ...(location ? ['> ' + plain(location), ''] : []),
        ...rows.flatMap((item, i) => {
          const { title, reason, limits, sources, questions, materials } = details[i]
          const refs = sources.map(s => String(papers.findIndex(p => p.url === s.url) + 1))
          return ['### ' + (i+1) + ' · ' + plain(compact([item.taskTitle, title])), '',
            '调研理由　' + plain(reason) + (refs.length ? '（来源 ' + refs.join('、') + '）' : ''), '',
            ...questions.flatMap((q, n) => ['具体问题' + (questions.length > 1 ? ' ' + (n+1) : '') + '　' + plain(q), '']),
            ...(item.conditions.length ? ['核对条件　' + plain(compact(item.conditions)), ''] : []),
            ...(materials.length ? ['所需材料　' + plain(materials.join('、')), ''] : []),
            ...(limits ? ['适用范围　' + plain(limits), ''] : [])]
        }),
        ...(papers.length ? ['### 成果来源', '', ...papers.map((p,i) => '- ' + (i+1) + '　' + evidenceMarkdown(p)), ''] : [])]
    })]
}

export function preparePdf(rows: Saved[], meeting: boolean) {
  const lines = meeting ? visitBrief(rows) : visitSheet(rows)
  return downloadJudgmentPdf(meeting ? '会见准备材料' : '拜访清单', lines.join('\n'), meeting ? 'meeting-brief' : 'visit-list')
}

export function visitTable(items: Saved[]) {
  return [['调研对象','单位','地区','任务','指标或方向','调研理由','具体问题','所需材料','核对条件','适用范围','成果来源'],
    ...items.map(item => {
      const who = people.value.get(item.subjectId)
      const { title, reason, limits, questions, materials, sources } = visitDetails(item)
      return [item.name, who?.unit || '', who?.city || '', item.taskTitle, title, reason,
        questions.join('\n'), materials.join('\n'), compact(item.conditions), limits,
        sources.map(s => s.title + ' ' + s.url).join('\n')]
    })]
}

export function saveVisitCsv(items: Saved[]) {
  saveTable('拜访清单', visitTable(items))
}
