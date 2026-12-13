import { readonly, shallowReadonly, shallowRef } from 'vue'
import pilot from './data/research-subjects.json'
import { IS_STATIC } from './static-mode'
import { judgment } from './ic-judgment'

export type SubjectKind = 'person' | 'team' | 'institution'
export type SubjectScope = SubjectKind | 'parent' | 'unit'

export interface ResearchSubject {
  id: string
  kind: SubjectKind
  name: string
  aliases: string[]
  city: string
  parentId?: string
  affiliation?: string
  publicationInstitutionId?: string
  verifiedPublicationAffiliations?: string[]
  collaborationScope?: SubjectScope
  recordBasis?: 'bibliographic'
  indexedThrough?: string
  summary: string
  topics: string[]
  identitySources: string[]
  reviewedOn?: string
  sources?: Record<string, { title: string; url: string }>
  results: { title: string; year: number; stage?: string; role: string; sources: string[] }[]
}

export const subjectKindLabels: Record<SubjectKind, string> = {
  person: '人员',
  team: '团队',
  institution: '机构',
}
export const collaborationLabels: Record<SubjectScope, string> = {
  person: '个人', team: '课题组／团队', unit: '院系／实验室', institution: '独立机构', parent: '上级机构',
}
export const subjectTopics = pilot.topics
export const subjectsReviewedOn = pilot.reviewedOn
const subjects = shallowRef<ResearchSubject[]>(pilot.subjects.map(subject => ({
  ...subject,
  kind: subject.kind as SubjectKind,
})))
export const subjectCatalog = shallowReadonly(subjects)
const sources: Record<string, { title: string; url: string }> = pilot.sources
const endpoint = '/api/research-subjects'

export interface SubjectLead {
  id: string
  kind: 'person' | 'institution'
  name: string
  suggestedAlias: string
  conflict?: { note: string; url: string }
  evidence: {
    id: string; title: string; date: string; doi: string | null; venue: string; affiliations: string[]
  }[]
}

export interface SubjectLeadPage {
  items: SubjectLead[]
  total: number
  page: number
  pageSize: number
}

export async function refreshSubjects() {
  if (IS_STATIC) {
    const { publicData } = await import('./api/public-judgment')
    subjects.value = (await publicData()).subjects
    return
  }
  const response = await fetch(endpoint, { cache: 'no-store' })
  if (!response.ok) throw new Error('暂时无法读取正式主体库')
  subjects.value = await response.json()
}

export async function searchSubjectLeads(query: string, signal: AbortSignal): Promise<SubjectLead[]> {
  const response = await fetch(`${endpoint}/leads?${new URLSearchParams({ q: query })}`, { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('读取待核对线索失败，请重试')
  return response.json()
}

export async function browseSubjectLeads(query: string, kind: string, page: number, signal: AbortSignal): Promise<SubjectLeadPage> {
  const params = new URLSearchParams({ q: query, kind, page: String(page) })
  const response = await fetch(`${endpoint}/leads/browse?${params}`, { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('暂时无法读取待核对线索')
  return response.json()
}

export async function saveSubjectLead(leadId: string, work: SubjectLead['evidence'][number], name: string, alias: string) {
  const response = await fetch(`${endpoint}/confirm`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ lead_id: leadId, work, name, alias }),
  })
  if (response.status === 409) {
    const body = await response.json()
    throw new Error(body.detail || '论文线索需要重新核对')
  }
  if (!response.ok) throw new Error('入库失败，请检查所选线索后重试')
  const subject: ResearchSubject = await response.json()
  subjects.value = [...subjects.value.filter(row => row.id !== subject.id), subject]
  return subject
}

export function findSubject(id: string) {
  return subjects.value.find(subject => subject.id === id)
}

export function subjectSources(ids: string[], ownSources?: Record<string, { title: string; url: string }>) {
  return ids.flatMap(id => {
    const source = ownSources?.[id] ?? sources[id]
    return source ? [{ id, ...source }] : []
  })
}

export function subjectsForTopic(id: string) {
  return subjects.value.filter(subject => subject.topics.includes(id))
}

function normalizeName(value: string) {
  return value.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')
}

function personNameInGivenOrder(value: string) {
  const commaOrder = value.normalize('NFKC').match(/^([\p{L}\p{M}' -]+),\s*([\p{L}\p{M}' .-]+)$/u)
  return commaOrder ? normalizeName(commaOrder[2] + commaOrder[1]) : ''
}

interface SubjectSearchMatch {
  subject: ResearchSubject
  exact: boolean
  qualified: boolean
  publicationAffiliation?: string
}

export function searchSubjects(query: string) {
  const name = normalizeName(query)
  if (!name) return []
  const input = query.trim().normalize('NFKC')
  const reordered = personNameInGivenOrder(query)
  const qualifiers = Array.from(input.matchAll(/[\s()[\],/·、]+/gu), separator => {
    const start = separator.index ?? 0
    const head = input.slice(0, start)
    return { name: normalizeName(head), reordered: personNameInGivenOrder(head),
      unit: normalizeName(input.slice(start + separator[0].length)) }
  }).filter(part => part.name.length >= 2 && part.unit.length >= 2)
  const catalog = new Map(subjects.value.map(subject => [subject.id, subject]))
  const matches = subjects.value.flatMap<SubjectSearchMatch>(subject => {
    const names = new Set([subject.name, ...subject.aliases].flatMap(value => subject.kind === 'person'
      ? [normalizeName(value), personNameInGivenOrder(value)].filter(Boolean) : [normalizeName(value)]))
    if (names.has(name) || (subject.kind === 'person' && names.has(reordered))) {
      return [{ subject, exact: true, qualified: false }]
    }
    const organizations = [subject.parentId, subject.publicationInstitutionId].flatMap(id => {
      const row = id ? catalog.get(id) : undefined
      return row ? [row.name, ...row.aliases] : []
    })
    const units = [subject.affiliation ?? '', subject.city, ...organizations].filter(Boolean).map(normalizeName)
    const qualified = qualifiers.filter(part => names.has(part.name) || (subject.kind === 'person' && names.has(part.reordered)))
    const publicationAffiliation = subject.verifiedPublicationAffiliations?.find(label =>
      qualified.some(part => normalizeName(label).includes(part.unit)))
    if (publicationAffiliation || qualified.some(part => units.some(unit => unit.includes(part.unit)))) {
      return [{ subject, exact: false, qualified: true, publicationAffiliation }]
    }
    return [...names].some(candidate => candidate.includes(name)) ? [{ subject, exact: false, qualified: false }] : []
  })
  return matches.sort((left, right) => Number(right.exact) - Number(left.exact) ||
    Number(right.qualified) - Number(left.qualified))
}

export function subjectDescriptor(subject: ResearchSubject) {
  const directions = subject.topics.map(id => subjectTopics.find(topic => topic.id === id)?.name || id)
  const years = subject.results.map(result => result.year)
  const publicationInstitution = findSubject(subject.publicationInstitutionId ?? '')
  return [subject.affiliation || findSubject(subject.parentId ?? '')?.name ||
    (publicationInstitution ? '论文署名 ' + publicationInstitution.name : subject.city),
    directions.join('、'), subject.results[0]?.title, years.length ? String(Math.max(...years)) : ''].filter(Boolean).join(' · ')
}

interface SubjectNameOptions { confirm?: boolean; remember?: boolean; affiliations?: string[] }
const named = shallowRef<({ name: string; context: string; kind?: SubjectKind } & SubjectNameOptions) | null>(null)
export const namedSubject = shallowReadonly(named)

const selected = shallowRef<ResearchSubject | null>(null)
export const selectedSubject = readonly(selected)
const selectedLead = shallowRef<SubjectLead | null>(null)
export const subjectLeadForReview = shallowReadonly(selectedLead)

export function openSubject(id: string) {
  named.value = null
  selectedLead.value = null
  selected.value = findSubject(id) ?? null
}

export function closeSubject() {
  named.value = null
  selected.value = null
  selectedLead.value = null
}

export function openSubjectLead(lead: SubjectLead) {
  named.value = null
  selected.value = null
  selectedLead.value = lead
}

export function namedCandidates(name: string, kind?: SubjectKind) {
  return searchSubjects(name).filter(hit => hit.exact && (!kind || hit.subject.kind === kind))
}

export async function openSubjectName(name: string, context: string, kind?: SubjectKind, options: SubjectNameOptions = {}) {
  const candidates = namedCandidates(name, kind)
  if (candidates.length === 1 && !options.confirm) {
    openSubject(candidates[0].subject.id)
    return
  }
  const lookup = { name, context, kind, ...options }
  closeSubject()
  named.value = lookup
  if (!IS_STATIC && options.remember !== false && (candidates.length > 1 || options.confirm && candidates.length)) {
    try {
      const params = new URLSearchParams({ name, context })
      const result = await judgment<{ id: string | null }>('/name-choice?' + params.toString())
      if (named.value === lookup && result.id && candidates.some(row => row.subject.id === result.id)) openSubject(result.id)
    } catch { /* Keep the candidates available for manual selection. */ }
  }
}
