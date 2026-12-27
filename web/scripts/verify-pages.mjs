// Exercise the actual Pages data layer in fresh JS contexts, with file-backed
// Web Storage standing in for the browser. This does not replace visual QA.
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync, existsSync, mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'

if (!process.env.PAGES_TEST_STORE) {
  const folder = mkdtempSync(join(tmpdir(), 'ai4s-pages-'))
  const file = fileURLToPath(import.meta.url)
  for (const phase of ['save', 'reopen']) {
    const result = spawnSync(process.execPath, [file], {
      cwd: fileURLToPath(new URL('../', import.meta.url)), stdio: 'inherit',
      env: { ...process.env, PAGES_TEST_STORE: join(folder, 'storage.json'), PAGES_TEST_PHASE: phase },
    })
    assert.equal(result.status, 0, `${phase} phase failed`)
  }
  console.log('Pages data/storage verification passed in two independent processes.')
} else {
  const storePath = process.env.PAGES_TEST_STORE
  let failWrites = false
  globalThis.location = new URL('https://example.github.io/workbench/#/discover')
  const readStore = () => JSON.parse(existsSync(storePath) ? readFileSync(storePath, 'utf8') : '{}')
  globalThis.localStorage = {
    get length() { return Object.keys(readStore()).length },
    key(index) { return Object.keys(readStore())[index] ?? null },
    getItem(key) { return readStore()[key] ?? null },
    setItem(key, value) {
      if (failWrites) throw new DOMException('Storage full', 'QuotaExceededError')
      const records = readStore()
      records[key] = value
      writeFileSync(storePath, JSON.stringify(records))
    },
  }
  const snapshot = JSON.parse(readFileSync(new URL('../public-pages/data/snapshot.json', import.meta.url), 'utf8'))
  const judgment = JSON.parse(readFileSync(new URL('../public-pages/data/judgment.json', import.meta.url), 'utf8'))
  assert(snapshot.items.length > 0)
  assert(snapshot.items.every(item => !('library' in item) && !('source_records' in item)))
  assert(snapshot.reports.every(run => !('service_url' in run) && !('error' in run)))
  globalThis.fetch = async url => {
    assert(['./data/snapshot.json', './data/judgment.json'].includes(url), 'Pages must never call a backend')
    return { ok: true, json: async () => structuredClone(url === './data/judgment.json' ? judgment : snapshot) }
  }
  // Vite normalizes relative base to '/' in its dev server; match the built
  // Pages bundle's './' explicitly for these module-level checks.
  const config = { mode: 'pages', define: { 'import.meta.env.BASE_URL': JSON.stringify('./') }, server: { middlewareMode: true, hmr: false }, appType: 'custom' }
  const server = await createServer(config)
  try {
    const api = await server.ssrLoadModule('/src/api/discovery.ts')
    const { publicJudgment } = await server.ssrLoadModule('/src/api/public-judgment.ts')
    const { visitStudies, visitForStudy } = await server.ssrLoadModule('/src/ic-judgment.ts')
    const visitQuery = { task: '', indicator: '', direction: '', subject: '', organization: '', material: '',
      keyword: '', capability: '', regions: [], types: [], scopes: [] }
    const initial = await publicJudgment('/survey', 'POST', visitQuery)
    assert.deepEqual(initial.groups, {}, 'A blank form does not rank subjects')
    const pilot = Object.values(judgment.surveys.all.groups).flat().find(r => r.regions?.length && r.unitType)
    assert(pilot)
    for (const facet of [{ regions: pilot.regions.slice(0,1) }, { types: [pilot.unitType] },
      { regions: pilot.regions.slice(0,1), types: [pilot.unitType] }]) {
      const filtered = await publicJudgment('/survey', 'POST', { ...visitQuery, ...facet })
      const entries = Object.values(filtered.groups).flat()
      assert(entries.some(t => t.id === pilot.id))
      assert(entries.every(t => (!facet.regions || t.regions.includes(facet.regions[0])) &&
        (!facet.types || facet.types.includes(t.unitType)) && !t.contact.contact))
    }
    assert(initial.options.tasks.every(task => task.indicators?.length))
    const coverage = initial.options.coverage
    assert.equal(coverage.catalog, judgment.subjects.length)
    assert.equal(coverage.eligible + coverage.parents + coverage.outside, coverage.catalog)
    const scoped = await Promise.all(['ai-for-ic', 'ic-for-ai'].map(direction =>
      publicJudgment('/survey', 'POST', { ...visitQuery, direction })))
    const studies = visitStudies(scoped.flatMap(data => data.groups.priority))
    assert.deepEqual(new Set(studies.map(s => s.key)),
      new Set(visitStudies(judgment.surveys.all.groups.priority).map(s => s.key)))
    assert(studies.length > 0 && new Set(studies.map(s => s.key)).size === studies.length)
    for (const study of studies) {
      assert(study.subjects.every(s => s.contact.status === 'unknown' && !s.contact.contact))
      if (!study.source.studyId) continue
      assert(study.source.parties?.every(p => judgment.subjects.some(s => s.id === p.id)))
      const selected = visitForStudy(study.subjects[0], study.source)
      assert.equal(selected.sources.length, 1)
      assert.equal(selected.sources[0].studyId, study.key)
      assert(selected.issues.some(issue => issue.text === study.source.question))
      assert(selected.matchedWorks.every(work => work.studyId === study.key))
    }
    const focusSource = studies.find(s => s.source.studyId)
    assert(focusSource)
    const oneStudy = await publicJudgment('/survey', 'POST', { ...visitQuery, keyword:focusSource.source.title })
    assert.deepEqual(visitStudies(oneStudy.groups.priority).map(study => study.key), [focusSource.key])
    assert(!JSON.stringify(judgment).includes('"contact":'))
    assert(!('collaborations' in judgment))
    const rtl = await publicJudgment('/comparison/rtl', 'GET')
    const owner = rtl.owners[0] || rtl.peers.find(row => row.scope !== 'person')
    assert(owner && rtl.decisions.length === rtl.indicators.length)
    if (process.env.PAGES_TEST_PHASE === 'save') {
      assert(!rtl.owners.length, 'No local owner assignments in the public export')
      await publicJudgment('/comparison/rtl', 'PUT', { owners: [owner.id] })
    }
    const configured = await publicJudgment('/comparison/rtl', 'GET')
    assert.deepEqual(configured.owners.map(row => row.id), [owner.id])
    const { taskDiscussion } = await server.ssrLoadModule('/src/planning.ts')
    const example = structuredClone(configured)
    for (const d of example.decisions) {
      for (const o of d.owners) {
        o.reports.push({value:'内部备注测试', evidence:{title:'内部材料', grade:'internal', url:'http://internal.invalid'}})
      }
    }
    const discussion = taskDiscussion(example).join(' ')
    assert(discussion.includes('建议问') && !discussion.includes('内部') && !discussion.includes('internal.invalid'))
    assert.deepEqual(taskDiscussion(judgment.comparisons.rtl), [])
    const focus = configured.decisions.find(d => d.offers.length)
    assert(focus && focus.offers.every(o => o.id !== owner.id))
    const visits = await publicJudgment('/survey', 'POST', {
      task: 'rtl', indicator: focus.id, types: [], scopes: [], regions: [], keyword: '', capability: '',
      subject: '', organization: '', direction: '', material: '',
    })
    const rows = Object.values(visits.groups).flat()
    assert(rows.length && rows.every(row => row.contact.status === 'unknown' && !row.contact.contact &&
      focus.offers.some(offer => offer.id === row.id) && row.issues[0]?.indicator === focus.id &&
      [...row.matchedIndicators, ...row.limitedIndicators].join('') === focus.label))
    await assert.rejects(publicJudgment('/contacts/' + owner.id, 'PUT', {}), /本地完整版/)
    const analysis = await server.ssrLoadModule('/src/api/analysis.ts')
    const id = snapshot.items.find(item => item.content_type === 'paper' && item.ic_ai.scope === 'main').id
    const note = '静态展示持久化核验：中文备注与 <script>纯文本</script>'
    if (process.env.PAGES_TEST_PHASE === 'save') {
      const { requestStandards } = await server.ssrLoadModule('/src/api/standards.ts')
      const standards = await requestStandards()
      assert.deepEqual(standards.families.map(family => family.id), ['ucie', 'pcie', 'hbm', 'ddr', 'cxl', 'nvlink', 'lpddr', 'gddr'])
      assert(standards.families.every(family => family.released?.url))
      assert(standards.updates.every(item => item.url.startsWith('https://') && item.title && item.date))
      assert(standards.feeds.every(feed => !('error' in feed)))
      const briefing = await server.ssrLoadModule('/src/api/briefing.ts')
      for (const days of [7,30]) {
        const edition = await briefing.getICBriefing(days)
        assert.equal(edition.window.days, days)
        assert.equal(edition.window.date_to, snapshot.facets.today, 'The rankings must reflect the export date')
        assert.equal(edition.technologies.length, 6)
        assert(Object.keys(edition.sources).every(id => snapshot.items.some(item => item.id===id)), 'All briefing evidence must resolve to exported details')
        assert(edition.technologies.every(t => t.review_status==='provisional'))
      }
      assert((await briefing.getICBriefing(30)).event_attention_order.length <= 50)
      const editor = await server.ssrLoadModule('/src/api/ic-editor.ts')
      const topicIndex = await editor.getTechnologyTopics()
      const topicEntry = topicIndex.topics.find(topic => topic.evaluation_status)
      assert(topicEntry, 'Exported topics must include the published evaluations')
      const topic = await editor.getTechnologyTopic(topicEntry.id)
      assert(topic.events.length && topic.evaluation?.finding.references.length, 'The topic page must contain its evidence')
      assert((await briefing.getICObservations()).report, 'Daily view defaults to the latest exported report')
      assert((await editor.getPublishedWeekly()).report, 'Weekly archive has a published report')
      const invalidWeek = await editor.getPublishedWeekly('2026-99-99')
      assert.equal(invalidWeek.selected_day, (await editor.getPublishedWeekly()).selected_day)
      const options = await analysis.analysisRequest('/options')
      const filters = { date_from: snapshot.facets.publication_audit.recent_start, date_to: options.today,
        date_basis: 'published', include_papers: true, include_news: true, literature_scope: 'main',
        news_scope: 'main', research_track: '', topic: '', keyword: '' }
      const preview = await analysis.analysisRequest('/preview', filters)
      assert(preview.total > 0, 'Static analysis must return selectable materials')
      // As in the Python Counter response, absent categories have no key.
      // Compare each kind with the actual rows, including one-kind and empty results.
      function verifyCounts(result) {
        const papers = result.sources.filter(row => row.content_type === 'paper').length
        const news = result.sources.filter(row => row.content_type === 'news').length
        assert.equal(result.counts.paper ?? 0, papers)
        assert.equal(result.counts.news ?? 0, news)
        assert.equal(papers + news, result.total)
        assert.equal(result.sources.length, result.total)
      }
      verifyCounts(preview)
      for (const kind of ['paper', 'news']) {
        const day = kind === 'paper' ? snapshot.facets.latest_paper_dates?.main : undefined
        const single = await analysis.analysisRequest('/preview', { ...filters,
          date_from: day || filters.date_from, include_papers: kind === 'paper', include_news: kind === 'news' })
        verifyCounts(single)
        assert(single.sources.every(row => row.content_type === kind))
        if (day || preview.counts[kind]) assert(single.total > 0)
      }
      const empty = await analysis.analysisRequest('/preview', { ...filters, keyword: '__no_matching_public_material_for_test__' })
      verifyCounts(empty)
      assert.equal(empty.total, 0)
      assert(preview.sources.every(source => source.published_at >= filters.date_from && source.published_at <= filters.date_to))
      const collectedPreview = await analysis.analysisRequest('/preview', { ...filters, date_basis: 'collected', literature_scope: 'all' })
      const { collectionDay } = await server.ssrLoadModule('/src/api/static-data.ts')
      const observedDays = collectedPreview.sources.map(source => collectionDay(source.collected_at))
      assert(observedDays.every(day => day >= filters.date_from && day <= filters.date_to))
      assert.deepEqual(observedDays, [...observedDays].sort().reverse())
      const archiveRuns = await analysis.analysisRequest('/runs')
      assert.equal(archiveRuns.length, snapshot.reports.length)
      if (archiveRuns.length) assert.equal((await analysis.analysisRequest('/runs/' + archiveRuns[0].id)).report.title, snapshot.reports[0].report.title)
      const candidate = archiveRuns.find(run => snapshot.question_followup.matches[run.id]?.length)
      assert(candidate, 'At least one public candidate must have follow-up matches')
      const path = `/runs/${candidate.id}`
      assert.deepEqual(await analysis.analysisRequest('/questions'), [])
      const saved = await analysis.analysisRequest(`${path}/question`, undefined, 'POST')
      assert.deepEqual(saved.question, candidate.report.research_question.question)
      assert(saved.sources.length > 0)
      assert.deepEqual(await analysis.analysisRequest(`${path}/question`, undefined, 'POST'), saved)
      assert.equal((await analysis.analysisRequest(path)).question_saved, true)
      await assert.rejects(analysis.analysisRequest('/preview', { ...filters, include_papers: false, include_news: false }), /至少选择/)
      await assert.rejects(analysis.analysisRequest('/preview', { ...filters, date_from: '2026-02-30' }), /日期范围/)
      await assert.rejects(analysis.analysisRequest('/preview', { ...filters, research_track: 'ic_for_ai', topic: 'A1' }), /不一致/)
      await assert.rejects(analysis.analysisRequest('/runs', { filters, item_ids: [] }), /生成新报告请使用本地完整版/)
      // Optional local baseline, produced using the existing Python selector.
      const baselinePath = new URL('../../.runtime/pages-analysis-baseline.json', import.meta.url)
      if (existsSync(baselinePath)) {
        const baseline = JSON.parse(readFileSync(baselinePath, 'utf8'))
        if (baseline.exported_at === snapshot.exported_at) {
          for (const entry of baseline.cases) {
            const actual = await analysis.analysisRequest('/preview', entry.filters)
            assert.deepEqual(actual.sources.map(source => source.id), entry.ids, entry.name)
            assert.deepEqual(actual.counts, entry.counts, entry.name)
            assert.deepEqual(actual.excluded, entry.excluded, entry.name)
            assert.deepEqual(actual.sources.map(source => [source.evidence_quality, source.excerpt, source.tracks, source.topics]), entry.evidence, entry.name)
          }
          console.log(`Analysis filtering matches the Python backend for ${baseline.cases.length} cases, including news classification and missing dates.`)
        }
      }
      assert.equal((await api.listPersonalLibrary({})).total, 0, 'Visitors must not inherit the owner library')
      const main = await api.listDiscoveryItems({ content_type: 'paper' })
      assert.equal(main.total, snapshot.facets.main_papers)
      const archive = await api.listDiscoveryItems({ content_type: 'paper', literature_scope: 'archive' })
      assert.equal(archive.total, snapshot.facets.archive_papers)
      const candidates = await api.listDiscoveryItems({ content_type: 'paper', literature_scope: 'all' })
      assert.equal(candidates.total, snapshot.facets.papers - snapshot.facets.excluded_papers)
      const collectedDay = snapshot.facets.latest_paper_collected_dates?.all
      if (collectedDay) {
        const collected = await api.listDiscoveryItems({ content_type: 'paper', literature_scope: 'all',
          date_basis: 'collected', date_from: collectedDay, date_to: collectedDay })
        const dayFormat = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
        const expected = snapshot.items.filter(item => item.content_type === 'paper' && item.ic_ai.scope !== 'excluded'
          && item.collected_at && dayFormat.format(new Date(item.collected_at)) === collectedDay)
        assert.equal(collected.total, expected.length)
        assert(collected.items.every(item => dayFormat.format(new Date(item.collected_at)) === collectedDay))
      }
      const news = await api.listDiscoveryItems({ content_type: 'news' })
      assert.equal(news.total, snapshot.facets.news)
      const unknown = await api.listDiscoveryItems({ content_type: 'paper', literature_scope: 'all', publication_period: 'month_only' })
      assert.equal(unknown.total, snapshot.facets.publication_audit.counts.month_only || 0)
      const dates = await api.listDiscoveryItems({ content_type: 'paper', literature_scope: 'all', date_from: '2026-10-01', date_to: '2026-11-14', limit: 100 })
      assert(dates.items.every(item => item.published_at && item.published_at.slice(0,10) >= '2026-10-01' && item.published_at.slice(0,10) <= '2026-11-14'))
      await api.updatePersonalRecord(id, { is_favorite: true, notes: note, reading_status: 'reading', personal_tags: ['精读'] })
      assert.equal((await api.listPersonalLibrary({ q: '中文备注' })).total, 1)
      failWrites = true
      await assert.rejects(api.updatePersonalRecord(id, { notes: '不应保存成功' }), /浏览器未能保存/)
      failWrites = false
      assert.equal((await api.getDiscoveryItem(id)).library.notes, note)
      const controller = new AbortController(); controller.abort()
      await assert.rejects(api.getDiscoveryItem(id, controller.signal), { name: 'AbortError' })
    } else {
      const [question] = await analysis.analysisRequest('/questions')
      assert(question?.question?.text, 'The saved question survives reopening')
      const [match] = snapshot.question_followup.matches[question.run_id]
      assert(match.reasons.length && snapshot.items.some(item => item.id === match.id))
      // Simulate a subsequent public snapshot containing a newly collected matching item.
      snapshot.items.find(item => item.id === match.id).created_at = new Date(Date.parse(question.saved_at) + 1000).toISOString()
      const followup = await analysis.analysisRequest('/questions/follow-up')
      assert(followup.questions[question.run_id].new.some(item => item.id === match.id && item.reasons.length))
      const restored = (await api.getDiscoveryItem(id)).library
      assert.equal(restored.is_favorite, true)
      assert.equal(restored.notes, note)
      assert.equal(restored.reading_status, 'reading')
      assert.deepEqual(restored.personal_tags, ['精读'])
      await api.updatePersonalRecord(id, { is_favorite: false })
      assert.equal((await api.listPersonalLibrary({})).total, 0)
      assert.equal((await api.getDiscoveryItem(id)).library.notes, note)
      await api.updatePersonalRecord(id, { is_favorite: true })
      assert.equal((await api.getDiscoveryItem(id)).library.saved_at, restored.saved_at)
      // A different repository on the same github.io origin gets its own library.
      await server.close()
      globalThis.location = new URL('https://example.github.io/another-project/#/library')
      const isolated = await createServer(config)
      try {
        const other = await isolated.ssrLoadModule('/src/api/discovery.ts')
        assert.equal((await other.getDiscoveryItem(id)).library.is_favorite, false)
      } finally { await isolated.close() }
      console.log('Verified reopen persistence, notes, status, tags, cancellation, failed writes, filters and site isolation.')
    }
  } finally { await server.close() }
}
