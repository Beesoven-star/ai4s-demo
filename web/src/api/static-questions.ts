import type { AnalysisRun, FollowupMaterial, QuestionFollowupResponse, SavedResearchQuestion } from './analysis'
import { loadSnapshot } from './static-data'

function questionPrefix() {
  const site = new URL(import.meta.env.BASE_URL, location.href).pathname
  return `ai4s:${site}:research-questions:v1:`
}

export function hasSavedQuestion(runId: string): boolean {
  try { return localStorage.getItem(questionPrefix() + runId) !== null }
  catch { return false }
}

export function readQuestions(): SavedResearchQuestion[] {
  try {
    const prefix = questionPrefix()
    const questions: SavedResearchQuestion[] = []
    for (let index = 0; index < localStorage.length; index++) {
      const key = localStorage.key(index)
      if (!key?.startsWith(prefix)) continue
      const raw = localStorage.getItem(key)
      if (!raw) continue
      const question = JSON.parse(raw) as SavedResearchQuestion
      if (!question.question?.text || !Number.isFinite(Date.parse(question.saved_at))) throw new Error()
      questions.push(question)
    }
    return questions.sort((left, right) => right.saved_at.localeCompare(left.saved_at))
  } catch {
    throw new Error('暂时无法读取此浏览器保存的在研问题，请检查网站存储权限。')
  }
}

export function saveQuestion(run: AnalysisRun): SavedResearchQuestion {
  const report = run.report
  const candidate = report?.research_question
  if (run.status !== 'success' || !report || !candidate?.question?.text) {
    throw new Error('请从已完成的公开分析报告收录问题。')
  }
  const existing = readQuestions().find(question => question.run_id === run.id)
  if (existing) return existing
  const references = new Set([...candidate.question.source_ids, ...candidate.motivation.source_ids])
  const saved: SavedResearchQuestion = {
    ...candidate, run_id: run.id, report_title: report.title, saved_at: new Date().toISOString(),
    sources: (run.sources || []).filter(source => references.has(source.ref)).map(source => ({
      ref: source.ref, id: source.id, title: source.title, source: source.source, url: source.url || null,
      published_at: source.published_at || null, content_type: source.content_type,
      venue_type: source.venue_type, evidence_quality: source.evidence_quality,
    })),
    limitations: report.limitations,
  }
  try { localStorage.setItem(questionPrefix() + run.id, JSON.stringify(saved)) }
  catch { throw new Error('浏览器未能保存问题，请允许网站存储或释放存储空间后重试。') }
  return saved
}

export async function questionFollowup(): Promise<QuestionFollowupResponse> {
  const snapshot = await loadSnapshot()
  const index = snapshot.question_followup
  if (!index) throw new Error('当前展示版本未包含后续资料')
  const items = new Map(snapshot.items.map(item => [item.id, item]))
  const questions: QuestionFollowupResponse['questions'] = {}
  const limitByKind = (entries: FollowupMaterial[]) => (['paper', 'news'] as const)
    .flatMap(kind => entries.filter(entry => entry.content_type === kind).slice(0, index.per_type_limit))
  for (const question of readQuestions()) {
    const saved = Date.parse(question.saved_at)
    const cutoff = saved - index.lookback_days * 86_400_000
    const newer: FollowupMaterial[] = []
    const recent: FollowupMaterial[] = []
    for (const match of index.matches[question.run_id] || []) {
      const item = items.get(match.id)
      if (!item?.created_at) continue
      const time = Date.parse(item.created_at)
      if (!Number.isFinite(time) || time < cutoff) continue
      const row: FollowupMaterial = { id: item.id, title: item.title, source: item.source,
        content_type: item.content_type, url: item.url || null, published_at: item.published_at || null,
        created_at: item.created_at, reasons: match.reasons }
      const group = time > saved ? newer : recent
      group.push(row)
    }
    newer.sort((left, right) => Date.parse(right.created_at) - Date.parse(left.created_at))
    const linked = snapshot.reports.find(run => run.id === question.run_id)?.sources || question.sources
    const linkedIds = new Set(linked.map(source => source.id))
    const linkedUrls = new Set(linked.map(source => source.url).filter(Boolean))
    questions[question.run_id] = { new: limitByKind(newer), recent: limitByKind(recent),
      new_examined: snapshot.items.filter(item => Date.parse(item.created_at || '') > saved
        && !linkedIds.has(item.id) && !linkedUrls.has(item.url) && item.ic_ai?.scope !== 'excluded').length }
  }
  return { lookback_days: index.lookback_days, questions }
}
