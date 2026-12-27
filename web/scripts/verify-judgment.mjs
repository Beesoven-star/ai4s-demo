// Exercise the actual functions used by the list and survey links without
// requiring a browser, a local database or a model connection.
import assert from 'node:assert/strict'
import { createServer } from 'vite'

globalThis.location = new URL('http://127.0.0.1/planning')
const server = await createServer({ server: { middlewareMode: true, hmr: false }, appType: 'custom' })
try {
  const { citedPassage, recurringIssues, reviewQuestion } = await server.ssrLoadModule('/src/planning-insights.ts')
  const { attachAdvice, canScreen, emptyFilters, withoutFilter } = await server.ssrLoadModule('/src/visit-screening.ts')
  assert(!canScreen(emptyFilters()))
  const facets = [{ direction: 'example' }, { regions: ['某地'] }, { types: ['university'] }, { capability: '样片实测' }]
  for (let mask = 1; mask < 16; mask++) {
    assert(canScreen(Object.assign(emptyFilters(), ...facets.filter((_, i) => mask & (1 << i)))))
  }
  const filters = { ...emptyFilters(), task: 'example', indicator: 'one', regions: ['上海'] }
  assert.deepEqual(withoutFilter(filters, 'task'), { ...emptyFilters(), regions: ['上海'] })
  assert.equal(filters.indicator, 'one')
  const { unseenProgress } = await server.ssrLoadModule('/src/composables/useSubjectFollow.ts')
  const firstEvent = { key: 'x', level: 2 }
  assert.deepEqual(unseenProgress([firstEvent]), [])
  assert.equal(unseenProgress([firstEvent], []).length, 1)
  assert.deepEqual(unseenProgress([{ ...firstEvent, title: '改标题' }], ['x', 'x:1', 'x:2']), [])
  assert.equal(unseenProgress([{ key:'x', level:3 }], ['x', 'x:1', 'x:2']).length, 1)
  assert.equal(unseenProgress([{ key:'y', level:1 }], ['x', 'x:1', 'x:2']).length, 1)
  const draft = { id: 'id', issues:[{ text:'核对A', url:'https://example.test/one' }], matchedWorks: [],
    sources:[{ url:'https://example.test/one', grade:'B' }], group:'potential' }
  const merged = attachAdvice({groups:{potential:[draft]}}, { rows:[
    { ...draft, group:'priority', advice:{}, issues:[...draft.issues, {text:'核对B', url:'https://example.test/two'}] },
    {...draft, id:'extra', group:'priority', advice:{} },
  ] })
  assert.equal(merged.groups.priority.length, 0)
  assert.equal(merged.groups.potential[0].group, 'potential')
  assert.equal(merged.groups.potential[0].issues.length, 2)
  assert.equal(merged.groups.other[0].group, 'other')
  assert.equal(draft.issues.length, 1)
  const span = { quote: 'observations under load', context: 'Verified observations under load in a' }
  assert.equal(citedPassage(span), 'Verified observations under load in…')
  assert.equal(citedPassage({ quote: '完整的句子。' }), '完整的句子。')
  assert.equal(citedPassage({ quote: 'observations under load' }), 'observations under load…')
  assert.equal(span.context, 'Verified observations under load in a')
  const rows = ['a', 'b', 'c', 'd', 'e', 'f'].map(id => ({ id, topic: 'area-' + id }))
  const check = (key, state = 'unknown', warning = '') =>
    ({ key, label: key, hint: '复查依据', state, warning, ask: '能提供测量记录吗？', note: 'PRIVATE' })
  const open = check('decision', 'unknown', '缺少明确判据')
  const unknown = check('platform')
  const limited = check('inputs', 'blocked')
  const board = {
    version: 'v1', stale: false, holds: ['area-e'], linked: { f: { id: 'task' } },
    feasibility: {
      a: { checks: [open, unknown, check('division'), limited] },
      b: { checks: [open, unknown, limited] },
      c: { checks: [check('decision', 'confirmed', '旧提示'), check('platform', 'blocked')] },
      d: { checks: [check('decision', 'confirmed')] },
      e: { checks: [open, limited] },
      f: { checks: [open, limited] },
    },
  }
  const list = recurringIssues(board, [...rows, rows[0]])
  assert.deepEqual(list.map(i => [i.key, ...i.ids]), [
    ['blocked-inputs', 'a', 'b'], ['decision', 'a', 'b'], ['pending', 'a', 'b'],
  ])
  assert(!JSON.stringify(list).includes('PRIVATE'))
  assert.deepEqual(recurringIssues({ ...board, stale: true }, rows), [])
  assert.deepEqual(recurringIssues({ ...board, version: '' }, rows), [])
  board.feasibility.a.checks = [check('decision', 'confirmed')]
  assert.deepEqual(recurringIssues(board, rows), [])

  const target = { id: 'criterion-1', label: '涂层均匀度', ask: '可以提供每个测点的记录吗？' }
  const task = { id: 'parent', indicators: [{ id: 'criterion-1', label: '另一个指标' }, { ...target, id: 'correct' }] }
  const query = (tasks, item) => reviewQuestion({ profile: { tasks }, question: '如何核实差异？' }, item).query
  for (const indicators of [task.indicators, [...task.indicators].reverse()]) {
    const q = query([{ ...task, indicators }], target)
    assert.equal(q.task, 'parent')
    assert.equal(q.indicator, 'correct')
    assert(q.question.includes(target.label))
  }
  for (const tasks of [[], [{ ...task, indicators: task.indicators.slice(0, 1) }], [task, { ...task, id: 'other' }]]) {
    const q = query(tasks, target)
    assert(!q.indicator && !q.task && q.keyword && q.question.includes(target.label))
  }
  const survey = query([task], open)
  assert.equal(survey.task, 'parent')
  assert(!survey.indicator && !JSON.stringify(survey).includes('PRIVATE'))
  console.log('Verified recurring issues, stale reports, evidence states, survey identity and note isolation.')
} finally {
  await server.close()
}
