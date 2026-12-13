import type { DiscoveryContentType, DiscoveryItem } from './discovery-types'
import { collectionDay, loadSnapshot } from './api/static-data'
import { IS_STATIC } from './static-mode'
import type { ResearchSubject } from './research-subjects'

export interface Organization {
  id: string
  name: string
  aliases: string[]
  subjectId?: string
  kind?: ResearchSubject['kind']
  followedAt?: number
  seenAt?: number
}

export type Relation = 'subscription' | 'source' | 'affiliation' | 'author' | 'mention'
type Material = Pick<DiscoveryItem, 'id' | 'title' | 'url' | 'source' | 'content_type' | 'published_at'
  | 'collected_at' | 'publication_year' | 'publication_month' | 'summary' | 'abstract_text' | 'affiliations' | 'authors'>
  & { subscribedOrganization?: string }
interface Materials {
  as_of: string
  items: Material[]
}
export interface WatchFilters {
  organization?: string
  contentType?: DiscoveryContentType
  relation?: Relation
  days: 7 | 30 | 90
}

export interface OrganizationSource {
  organization: string
  kind: DiscoveryContentType
  url: string
  checked_at: number | null
  succeeded_at: number | null
  next_check: number
  error: string | null
}

export interface SubscriptionEntry {
  id: number
  organization: string
  content_type: DiscoveryContentType
  title: string
  url: string
  source: string
  published_at: string | null
  collected_at: string
}

export interface OrganizationSubscriptions {
  sources: OrganizationSource[]
  entries: SubscriptionEntry[]
}

export const relationLabels: Record<Relation, string> = {
  subscription: '网址订阅',
  source: '发布来源',
  affiliation: '作者机构',
  author: '同名署名待核对',
  mention: '资料提及',
}

export const watchlistUpdated = 'ai4s-watchlist-updated'

export function normalizeWatchName(value: string) {
  return value.normalize('NFKC').replace(/\s+/gu, ' ').trim().toLowerCase()
}

const knownOrganizations = [
  ['台积电', '台積電', 'TSMC', 'Taiwan Semiconductor Manufacturing Company'],
  ['SK海力士', 'SK 海力士', 'SK hynix'],
  ['英伟达', '英偉達', 'NVIDIA'],
  ['新思科技', 'Synopsys'],
]

const knownAliasesByName = new Map(knownOrganizations.flatMap(names =>
  names.map(name => [normalizeWatchName(name), names] as const)))

export function matchingAliases(row: Organization) {
  const names = [row.name, ...row.aliases]
  const aliases = new Map<string, string>()
  const name = normalizeWatchName(row.name)
  for (const term of [...row.aliases, ...names.flatMap(value => knownAliasesByName.get(normalizeWatchName(value)) ?? [])]) {
    const key = normalizeWatchName(term)
    if (key && key !== name && !aliases.has(key)) aliases.set(key, term)
  }
  return Array.from(aliases.values())
}

function storageKey() {
  return 'ai4s:' + new URL(import.meta.env.BASE_URL, location.href).pathname + ':organization-watch:v1'
}

async function sourceRequest(path: string, method: 'GET' | 'PUT' | 'POST', options: { signal?: AbortSignal, urls?: Record<DiscoveryContentType, string> } = {}) {
  const key = storageKey() + ':source-profile'
  let profile = localStorage.getItem(key)
  if (!profile) {
    const clearing = method === 'PUT' && !options.urls?.news && !options.urls?.paper
    if (method === 'GET' || clearing) return
    profile = crypto.randomUUID()
    localStorage.setItem(key, profile)
  }
  const headers = new Headers({ 'X-Organization-Profile': profile })
  if (options.urls) headers.set('Content-Type', 'application/json')
  const response = await fetch('/api/discovery/organization-sources' + path, {
    method, signal: options.signal, cache: 'no-store', headers,
    body: options.urls && JSON.stringify(options.urls),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => undefined)
    throw new Error(typeof error?.detail === 'string' ? error.detail : '暂时无法操作网址订阅')
  }
  return response
}

export async function loadOrganizationSubscriptions(signal?: AbortSignal): Promise<OrganizationSubscriptions> {
  const response = await sourceRequest('', 'GET', { signal })
  return response ? response.json() : { sources: [], entries: [] }
}

export async function saveOrganizationSources(id: string, urls: Record<DiscoveryContentType, string>) {
  await sourceRequest('/' + encodeURIComponent(id), 'PUT', { urls })
}

export async function checkOrganizationSources(id: string) {
  await sourceRequest('/' + encodeURIComponent(id) + '/check', 'POST')
}

export function isWatchStorageEvent(event: StorageEvent) {
  return event.key === storageKey() || event.key === null
}

export function readWatchlist(): Organization[] {
  const rows: unknown = JSON.parse(localStorage.getItem(storageKey()) || '[]')
  if (!Array.isArray(rows) || !rows.every(row => row && typeof row.id === 'string'
    && typeof row.name === 'string' && row.name.trim() && Array.isArray(row.aliases)
    && row.aliases.every((value: unknown) => typeof value === 'string'))) {
    throw new Error('关注名单无法读取')
  }
  return rows as Organization[]
}

export function saveWatchlist(rows: Organization[]) {
  localStorage.setItem(storageKey(), JSON.stringify(rows))
  window.dispatchEvent(new Event(watchlistUpdated))
}

export function followResearchSubject(subject: ResearchSubject) {
  const rows = readWatchlist()
  const existing = rows.find(row => row.subjectId === subject.id ||
    (!row.subjectId && normalizeWatchName(row.name) === normalizeWatchName(subject.name)))
  if (existing?.subjectId) return existing
  const followedAt = Date.now()
  const row = { name: subject.name, aliases: subject.aliases, subjectId: subject.id, kind: subject.kind,
    id: existing?.id ?? subject.id, followedAt, seenAt: followedAt }
  saveWatchlist(existing ? rows.map(saved => saved.id === existing.id ? row : saved) : [...rows, row])
  return row
}

export function organizationInput(name: string, aliases: string) {
  const label = name.trim()
  const normalized = normalizeWatchName(label)
  const seen = new Set([normalized])
  const terms = []
  for (const alias of aliases.split(/[,，、;；\n]+/u).map(value => value.trim())) {
    const key = normalizeWatchName(alias)
    if (!key || seen.has(key)) continue
    seen.add(key)
    terms.push(alias)
  }
  if (!normalized || terms.some(term => !/[\p{L}\p{N}]/u.test(term))
    || !/[\p{L}\p{N}]/u.test(label)) throw new Error('请输入机构或团队名称，别名需包含文字或数字。')
  return { name: label, aliases: terms }
}

function pattern(term: string) {
  const normalized = normalizeWatchName(term)
  const escaped = normalized.replace(/[.*+?^$(){}|[\]\\]/g, '\\$&')
  const head = /^[a-z0-9]/.test(normalized) ? '(?<![a-z0-9])' : ''
  const tail = /[a-z0-9]$/.test(normalized) ? '(?![a-z0-9])' : ''
  return new RegExp(head + escaped + tail, 'u')
}

function organizationMatcher(row: Organization) {
  const patterns = [row.name, ...matchingAliases(row)].map(pattern)
  const matches = (value: string) => {
    const text = normalizeWatchName(value)
    return patterns.some(regex => regex.test(text))
  }
  return (item: Material): Relation | undefined => {
    if (item.subscribedOrganization) return item.subscribedOrganization === row.id ? 'subscription' : undefined
    if (item.content_type === 'news' && matches(item.source)) return 'source'
    if (item.content_type === 'paper' && row.kind === 'person') {
      const names = new Set([row.name, ...row.aliases].map(normalizeWatchName))
      return item.authors?.some(author => names.has(normalizeWatchName(author))) ? 'author' : undefined
    }
    if (item.content_type === 'paper' && item.affiliations?.some(matches)) return 'affiliation'
    if ([item.title, item.summary, item.abstract_text].some(value => value && matches(value))) return 'mention'
    return undefined
  }
}

export async function loadWatchMaterials(signal?: AbortSignal): Promise<Materials> {
  if (IS_STATIC) {
    const snapshot = await loadSnapshot(signal)
    return { as_of: snapshot.facets.today || collectionDay(snapshot.exported_at),
      items: snapshot.items.filter(item => item.ic_ai?.scope !== 'excluded') }
  }
  const response = await fetch('/api/ic-judgment/watch-materials', { signal, cache: 'no-store' })
  if (!response.ok) throw new Error('机构动态读取失败（' + response.status + '）')
  return response.json() as Promise<Materials>
}

export function organizationActivity(data: Materials, organizations: Organization[], filters: WatchFilters, entries: SubscriptionEntry[] = []) {
  const start = new Date(data.as_of + 'T00:00:00Z')
  start.setUTCDate(start.getUTCDate() - filters.days + 1)
  const firstDay = start.toISOString().slice(0, 10)
  const matchers = organizations
    .filter(row => !filters.organization || row.id === filters.organization)
    .map(row => ({ row, match: organizationMatcher(row) }))
  const subscriptions = entries.map((entry): Material => ({
    ...entry, id: 'subscription-' + entry.id, source: new URL(entry.source).hostname, summary: '',
    subscribedOrganization: entry.organization,
  }))
  return [...data.items, ...subscriptions].flatMap(item => {
    const day = collectionDay(item.collected_at)
    if (day < firstDay || day > data.as_of || (filters.contentType && item.content_type !== filters.contentType)) return []
    const matches = matchers.flatMap(({ row, match }) => {
      const relation = match(item)
      return relation && (!filters.relation || relation === filters.relation)
        ? [{ id: row.id, label: row.name, relation, unread: !!row.seenAt && Date.parse(item.collected_at) > row.seenAt }] : []
    })
    return matches.length ? [{ item, matches, day }] : []
  }).sort((a, b) => b.day.localeCompare(a.day)
    || Date.parse(b.item.collected_at) - Date.parse(a.item.collected_at)
    || a.item.id.localeCompare(b.item.id))
}
