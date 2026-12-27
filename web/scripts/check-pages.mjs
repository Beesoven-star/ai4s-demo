import { readFileSync } from 'node:fs'
const snapshot = JSON.parse(readFileSync(new URL('../public-pages/data/snapshot.json', import.meta.url), 'utf8'))
const publicJudgment = readFileSync(new URL('../public-pages/data/judgment.json', import.meta.url),'utf8')
const examples = JSON.parse(publicJudgment)
if (/"(?:contact|internal|check|stageSignature|audit|planning|visitProgress|visitScope|visitError|visitPlan)"\s*:|"grade"\s*:\s*"internal"|"taskId"\s*:\s*"local-/.test(publicJudgment) ||
    Object.values(examples.comparisons).some(c => c.owners.length || c.config)) throw new Error('Private fields in public task examples.')
if (examples.asOf && examples.asOf !== snapshot.facets.today) throw new Error('Rebuild public task examples from this snapshot.')
if (snapshot.schema_version !== 1 || !Array.isArray(snapshot.items) || !Array.isArray(snapshot.reports)) throw new Error('Run npm run export:pages before building Pages.')
if (snapshot.items.some(item => 'library' in item || 'source_records' in item)) throw new Error('Private fields must not be included in the display snapshot.')
if (!snapshot.ic_topics?.topics.length || !Object.keys(snapshot.ic_topics.details).length) throw new Error('Export the topic pages before building Pages.')
const standards = snapshot.standards
if (!['ucie','pcie','hbm','ddr','cxl','nvlink','lpddr','gddr'].every(id => standards?.families.some(f => f.id === id))
    || !standards.events.length || !Array.isArray(standards.updates)) throw new Error('Export the standards before building Pages.')
if (!snapshot.question_followup?.matches) throw new Error('Export public question matches before building Pages.')
for (const days of ['7', '30']) {
  const board = snapshot.ic_planning?.[days]
  if (!board?.rows.length || board.current.to !== snapshot.facets.today) throw new Error('Export current planning data before building Pages.')
  if (board.totals.extra || board.rows.some(row => row.review || row.tasks || row.papers.some(p => !p.local || p.subjects.length))) throw new Error('Private planning records in public snapshot.')
  if (!snapshot.ic_briefing?.[days] || !snapshot.ic_rankings?.[days]) throw new Error('Export the two ranking windows before building Pages.')
  if (snapshot.ic_rankings[days].window.date_to !== snapshot.facets.today) throw new Error(`Stale ${days}-day ranking in export.`)
}
if (snapshot.ic_rankings['30'].event_attention_order.length > 50) throw new Error('The 30-day hotspot ranking is limited to 50 entries.')
