import { readonly, shallowReadonly, shallowRef, type DeepReadonly } from 'vue'
import pilot from './data/research-subjects.json'
import { IS_STATIC } from './static-mode'
import { judgment } from './ic-judgment'

export type SubjectKind = 'person' | 'team' | 'institution'
export type SubjectScope = SubjectKind | 'parent' | 'unit'

export interface PublicCheck {
  campaignId?: string
  reviewedOffline?: boolean
  checked: string
  expires: string
  blocked: boolean
  reviewFailed?: boolean
  model: string
  warnings: string[]
  network: { requests: Record<string, number>; failed: Record<string, number>; openAlexUsd: number; limit: string[]; unpriced: number }
  usage: { calls: number; total_tokens?: number }
  stats: { pages: number; found: number; checked: number; matched: number; inserted: number; sites: number
    newSites: number; projects: number; papers: number; notices: number }
}

export function hasBatchAdditions(check?: PublicCheck) {
  if (!check?.campaignId || check.blocked) return false
  const { newSites, projects, papers, notices } = check.stats
  return !!(newSites || projects || papers || notices)
}

export interface PublicProject {
  title: string; role: string; source: string; sponsor: string; period: string; checkedOn: string
  awardKey?: string; grantId?: string; host?: string; principal?: string; approvedYear?: number
  side?: string; leadRole?: string; basis?: string; authority?: string; otherSources?: readonly string[]
}

export interface PublicProfile {
  sites: { title: string; kind: string; url: string; basis: string; via?: string; memberUrl?: string; checkedOn: string }[]
  projects: PublicProject[]
  papers: { title: string; url: string; checkedOn: string }[]
  notices: { title: string; source: string; label: string; checkedOn: string }[]
}

export function publicSummary(profile?: DeepReadonly<PublicProfile>) {
  if (!profile) return ''
  return [profile.sites.length && '主页 ' + profile.sites.length,
    profile.projects.length && '项目 ' + profile.projects.length,
    profile.papers.length && '论文 ' + profile.papers.length,
    profile.notices.length && '公告论文 ' + profile.notices.length].filter(Boolean).join(' · ')
}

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
  leadReview?: { name: string; kind: string; checkedOn: string; issue: string }
  indexedThrough?: string
  summary: string
  publicCheck?: PublicCheck
  publicProfile?: PublicProfile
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
export const formalTopicNames = shallowRef<Record<string, string>>({})
export const subjectsReviewedOn = pilot.reviewedOn
const subjects = shallowRef<ResearchSubject[]>(pilot.subjects.map(subject => ({
  ...subject,
  kind: subject.kind as SubjectKind,
})))
export const subjectCatalog = shallowReadonly(subjects)
const sources: Record<string, { title: string; url: string }> = pilot.sources
const endpoint = '/api/research-subjects'

export async function checkPublicSubject(id: string): Promise<{ report: PublicCheck; cached: boolean }> {
  const response = await fetch(endpoint + '/public-check', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ subject_id: id }),
  })
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail
    throw new Error(typeof detail === 'string' ? detail : '暂时无法核对公开资料')
  }
  return response.json()
}

export interface SubjectLead {
  id: string
  kind: 'person' | 'institution'
  name: string
  suggestedAlias: string
  status: 'pending' | 'verified' | 'linked'
  issue: string
  subjectId?: string
  review?: {
    checkedOn: string; note: string; checked: number; matched: number
    ror: string; candidates: string[]; related: string[]; locked: boolean
  }
  checks?: Record<string, {
    name: string; affiliations: string[]; orcid: string; listed?: boolean; issue: string; risk: string
  }>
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
  counts: Record<SubjectLead['status'] | 'all', number>
  issues: Record<string, number>
}

export function leadStatusLabel(lead: SubjectLead) {
  if (lead.status === 'linked') return '已关联卡片'
  if (lead.status === 'verified') return '已核署名'
  return lead.issue || '待核对'
}

let catalogVersion = 0
let pendingSubject = ''
function applySubjects(rows: ResearchSubject[]) {
  subjects.value = rows
  if (pendingSubject && findSubject(pendingSubject)) openSubject(pendingSubject)
}

export async function refreshSubjectAffiliations() {
  if (IS_STATIC) return
  const version = catalogVersion
  const response = await fetch(endpoint + '/affiliations', { cache: 'no-store' })
  if (!response.ok) throw new Error('暂时无法读取论文署名机构')
  const labels: Record<string,string[]> = await response.json()
  if (version !== catalogVersion) return
  applySubjects(subjects.value.map(row => labels[row.id] ? { ...row, verifiedPublicationAffiliations: labels[row.id] } : row))
}

export async function refreshSubjects(basic = false) {
  const version = ++catalogVersion
  if (IS_STATIC) {
    const { publicData } = await import('./api/public-judgment')
    const data = await publicData()
    applySubjects(data.subjects)
    formalTopicNames.value = Object.values(data.comparisons)[0]?.formalTopics ?? {}
    return
  }
  const response = await fetch(endpoint + (basic ? '?basic=true' : ''), { cache: 'no-store' })
  if (!response.ok) throw new Error('暂时无法读取正式主体库')
  const rows = await response.json()
  if (catalogVersion === version) applySubjects(rows)
}

export async function searchSubjectLeads(query: string, signal: AbortSignal): Promise<SubjectLead[]> {
  const response = await fetch(`${endpoint}/leads?${new URLSearchParams({ q: query })}`, { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('读取待核对线索失败，请重试')
  return response.json()
}

export async function browseSubjectLeads(query: string, kind: string, page: number, signal: AbortSignal, filter = 'pending'): Promise<SubjectLeadPage> {
  const issue = filter.startsWith('issue:') ? filter.slice(6) : ''
  const params = new URLSearchParams({ q: query, kind, page: String(page), status: issue ? 'pending' : filter, issue })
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

export function subjectSources(ids: readonly string[], ownSources?: Record<string, { title: string; url: string }>) {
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

export function orderedProjects(records: readonly PublicProject[] = [], query = '') {
  const term = normalizeName(query)
  const matches = (p: PublicProject) => !!term && [p.title, p.grantId, p.sponsor, p.principal]
    .some(text => text && normalizeName(text).includes(term))
  const year = (p: PublicProject) => Number(p.period?.match(/(?:19|20)\d{2}/)?.[0] ?? 0)
  return records.map(project => ({ project, hit: matches(project) }))
    .sort((a, b) => Number(b.hit) - Number(a.hit) || year(b.project) - year(a.project))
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
  const directions = subject.topics.map(id => formalTopicNames.value[id] || subjectTopics.find(topic => topic.id === id)?.name).filter(Boolean)
  const years = subject.results.map(result => result.year).filter(Boolean)
  const span = years.length ? [...new Set([Math.min(...years), Math.max(...years)])].join('–') : ''
  const publicationInstitution = findSubject(subject.publicationInstitutionId ?? '')
  return [subject.affiliation || findSubject(subject.parentId ?? '')?.name ||
    (publicationInstitution ? '论文署名 ' + publicationInstitution.name : subject.city),
    directions.slice(0, 3).join('、'), subject.results[0]?.title, span].filter(Boolean).join(' · ')
}

interface SubjectNameOptions { confirm?: boolean; remember?: boolean; affiliations?: string[] }
const named = shallowRef<({ name: string; context: string; kind?: SubjectKind } & SubjectNameOptions) | null>(null)
export const namedSubject = shallowReadonly(named)

const selected = shallowRef<ResearchSubject | null>(null)
export const selectedSubject = readonly(selected)
const projectQuery = shallowRef<string | null>(null)
export const selectedProjectQuery = readonly(projectQuery)
const selectedLead = shallowRef<SubjectLead | null>(null)
export const subjectLeadForReview = shallowReadonly(selectedLead)

export function openSubject(id: string, projects: string | null = null) {
  named.value = null
  projectQuery.value = projects
  selectedLead.value = null
  selected.value = findSubject(id) ?? null
  pendingSubject = selected.value ? '' : id
}

export function closeSubject() {
  pendingSubject = ''
  projectQuery.value = null
  named.value = null
  selected.value = null
  selectedLead.value = null
}

export function openSubjectLead(lead: SubjectLead) {
  pendingSubject = ''
  projectQuery.value = null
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
