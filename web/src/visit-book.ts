/** Local shortlist. Each selection belongs to a subject, task revision and question. */
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { IS_STATIC } from './static-mode'
import { judgment, type Evidence, type Visit } from './ic-judgment'
import { namedPeople } from './visit-screening'
import { safeExternalUrl } from './api/discovery'

export interface Slot {
  indicator: string; label: string; conditions: string[]; wanted: string; evidenceAsk?: string
}
export interface AgendaSlot extends Slot {
  taskId: string; taskTitle: string; scope: string; question: string
}
export interface AgendaRow extends AgendaSlot {
  key: string; subjectId: string; name: string; kind: 'match' | 'manual' | 'general'
  limited: boolean; reason: string; workSummary?: string; boundary: string; workUrl: string; sources: Evidence[]
  token?: string; purpose?: string; origin?: string
}
export interface AgendaPlan {
  taskId: string; title: string; scope: string; indicators: AgendaSlot[]; entries: AgendaRow[]
}
export interface Note { question: string; wanted: string; purpose: string; sources: Evidence[] }
export interface Saved extends AgendaRow {
  version: number; active: boolean; stale?: boolean; notes: Note[]
}
export interface BookSubject {
  id: string; name: string; unit: string; city: string
}
export interface BookTask { id: string; title: string; scope: string }
export interface Board { items: Saved[]; subjects: BookSubject[]; tasks: BookTask[] }
export interface Result { keys: string[]; changed: number }

export const book = shallowRef<Board>()
export const reading = ref(false)
export const saving = ref(false)
export const bookError = ref('')
export const savedMap = computed(() => new Map((book.value?.items || []).map(e => [e.key, e])))
export const liveRows = computed(() => (book.value?.items || []).filter(e => e.active && !e.stale))
export const livePeople = computed(() => new Set(liveRows.value.map(e => e.subjectId)))
export const people = computed(() => new Map((book.value?.subjects || []).map(e => [e.id, e])))
export const refOf = (e: Saved) => ({ key: e.key, version: e.version })
export const topicOf = (e: AgendaRow) => e.label || e.purpose || '自由调研'
// Keep the source label untouched for search and CSV. Remove a repeated list number
// or an exact restatement of this label in an already titled agenda only.
export const agendaTitle = (e: AgendaRow) => e.label
  ? e.label.replace(/^\s*\d{1,2}(?:[.．]\s+|[、)）]\s*)/u, '') || e.label : topicOf(e)
export function agendaQuestion(e: AgendaRow) {
  if (e.kind !== 'match') return e.question
  const title = agendaTitle(e).replace(/[。；;]\s*$/u, '')
  const lead = '针对「' + title + '」，'
  const question = e.question.replace(lead, '')
  const end = '能否提供' + e.wanted + '，用于独立复核？'
  return question.replace(end, '') || question || e.question
}

function uniqueLines(parts: (string | undefined)[]) {
  return [...new Set(parts.flatMap(p => p?.split(/\r?\n/) ?? []).map(t => t.trim()).filter(Boolean))]
}

// Keep the questions, qualifications and public sources consistent across screen, PDF and CSV.
export function visitDetails(item: Saved) {
  const evidence = new Map<string, Evidence>()
  for (const source of [...item.sources, ...item.notes.flatMap(n => n.sources)]) {
    if (source.grade === 'internal' || !safeExternalUrl(source.url)) continue
    const prior = evidence.get(source.url)
    if (!prior || (!prior.grade && source.grade)) evidence.set(source.url, source)
  }
  if (safeExternalUrl(item.workUrl) && !evidence.has(item.workUrl)) {
    evidence.set(item.workUrl, { title:'相关成果', url:item.workUrl })
  }
  const sources = [...evidence.values()]
  const summary = item.workSummary?.trim()
  const reason = summary
    ? summary + (item.limited && item.boundary ? '（' + item.boundary + '）' : '')
    : item.reason.trim() || (sources.length ? '可向该对象核实所列成果的实际分工。' : '尚无可核实的公开依据。')
  const limits = summary && summary !== item.reason.trim() ? item.reason : item.boundary
  const questions = uniqueLines([agendaQuestion(item), ...item.notes.map(n => n.question)])
  if (!questions.length) questions.push(item.evidenceAsk || '哪些工作由贵方完成？能否提供对应的实验记录？')
  const title = agendaTitle(item)
  return {
    title: title === item.taskTitle ? '' : title,
    reason, questions, sources, limits,
    materials: uniqueLines([item.wanted, ...item.notes.map(n => n.wanted)]),
  }
}

const visitChange = 'ai4s-visit-change'
function signalChange() {
  if (typeof window === 'undefined') return
  try { window.localStorage.setItem(visitChange, String(Date.now())) } catch { /* storage can be disabled */ }
}
export function onVisitChange(refresh: () => void) {
  if (IS_STATIC) return
  const changed = (event: StorageEvent) => { if (event.key === visitChange) refresh() }
  const restored = (event: PageTransitionEvent) => { if (event.persisted) refresh() }
  onMounted(() => {
    window.addEventListener('storage',changed)
    window.addEventListener('pageshow',restored)
  })
  onUnmounted(() => {
    window.removeEventListener('storage',changed)
    window.removeEventListener('pageshow',restored)
  })
}

let fetchId = 0
export async function refreshBook() {
  if (IS_STATIC) return
  const serial = ++fetchId
  reading.value = true
  try {
    const data = await judgment<Board>('/visits/board')
    if (serial === fetchId) { book.value = data; bookError.value = '' }
  } catch (error) {
    if (serial === fetchId) bookError.value = (error as Error).message
  } finally {
    if (serial === fetchId) reading.value = false
  }
}
async function changeBook(action: 'select' | 'manual' | 'activity', body: unknown) {
  if (IS_STATIC || saving.value) throw Error('请等本次保存完成。')
  saving.value = true
  try {
    const result = await judgment<Result>('/visits/' + action, 'POST', body)
    if (result.changed) signalChange()
    await refreshBook()
    return result
  } finally { saving.value = false }
}
export const setActive = (rows: Saved[], active: boolean) =>
  changeBook('activity', { targets: rows.map(refOf), active })
export function selectRows(rows: AgendaRow[], note?: Note) {
  const selections = rows.map(({ taskId, token }) => ({taskId, token}))
  return changeBook('select', { selections, note })
}

export function byPerson<T extends AgendaRow>(rows: T[]) {
  const groups = new Map<string, T[]>()
  for (const item of rows) {
    const list = groups.get(item.subjectId) ?? []
    list.push(item)
    groups.set(item.subjectId, list)
  }
  return Array.from(groups, ([id, items]) => ({ id, name: items[0].name, items }))
}

function sourceLinks(row: Visit) {
  const sources = [row.adviceSource, ...row.sources, ...row.issues.map(i => i.source),
    ...row.matchedWorks.flatMap(w => w.sources)]
  const seen = new Set<string>()
  return sources.flatMap(s => {
    if (!s || s.grade === 'internal' || !safeExternalUrl(s.url) || seen.has(s.url) || s.url.length > 2400 || /\s/.test(s.url)) return []
    try {
      const { username, password } = new URL(s.url)
      if (username || password) return []
    } catch { return [] }
    seen.add(s.url)
    return [{title: (s.title || '公开线索').slice(0, 500), url: s.url}]
  }).slice(0, 32)
}

export function visitNote(row: Visit, purpose: string, question = '', extra = false): Note {
  const texts = [question, ...row.issues.filter(i => !extra || !i.indicator).map(i => i.text)]
  const ask = [...new Set(texts.filter(Boolean))].join('\n')
  return {
    purpose: purpose || '自选对象', question: ask || '哪些工作由贵方完成？可否提供试验配置、原始记录和分工依据？',
    wanted: [row.advice?.takeaway, row.advice?.limit, row.advice?.gap].filter(Boolean).join(' · ') ||
      (extra ? '' : '可复核的成果、实验条件和人员分工'),
    sources: sourceLinks(row),
  }
}

export function saveExploratory(row: Visit, purpose: string, question = '', task?: BookTask) {
  const identity = namedPeople(row).map(p => p.name + '（' + p.role + '）').join('、')
  const basis = [row.reason, row.adviceReason, row.taskFit, identity && '关联人员　' + identity].filter(Boolean)
  return changeBook('manual', { ...visitNote(row, purpose, question), subjectId: row.id, origin: row.studyFocus || '',
    taskId: task?.id || '', scope: task?.scope || '', reason: basis.join('\n').slice(0, 1600) })
}
export function selectedFor(row: Visit, purpose: string, taskId: string, plan?: AgendaPlan) {
  // A study-specific visit can retain only questions for the same work or cited evidence.
  const pairs = plan?.entries.filter(e => e.subjectId === row.id && e.taskId === taskId &&
    (!row.studyFocus || row.sources.some(s => s.url === e.workUrl || e.sources.some(x => x.url === s.url)))) || []
  const matching = pairs.length ? pairs.flatMap(e => {
    const r = savedMap.value.get(e.key)
    return r?.active && !r.stale && r.token === e.token ? [r] : []
  }) : liveRows.value.filter(r => r.subjectId === row.id && !r.indicator && r.purpose === purpose &&
    r.taskId === taskId && r.origin === (row.studyFocus || ''))
  const checked = pairs.length ? matching.length === pairs.length : !!matching.length
  return { pairs, matching, checked }
}
