<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import VisitBook from '../components/VisitBook.vue'
import { book, bookError, saving, reading, livePeople, onVisitChange, refreshBook, selectedFor, saveExploratory, selectRows, visitNote, setActive } from '../visit-book'
import '../visit-book.css'
import { useRoute, useRouter } from 'vue-router'
import VisitReviewQueue from '../components/VisitReviewQueue.vue'
import VisitRecommendations from '../components/VisitRecommendations.vue'
import VisitResults from '../components/VisitResults.vue'
import { attachAdvice, canScreen, emptyFilters, filterKeys, filterLabels, groupLabels, hasFocus, namedPeople, visitSearchQuery, withoutFilter,
  type Filters, type FilterKey } from '../visit-screening'
import { collaborationLabels, findSubject, openSubject } from '../research-subjects'
import { downloadJudgmentPdf, evidenceMarkdown, gradeLabel, judgment, markdown, unitTypes, visitShortlist,
  visitReferenceOnly, type SurveyResult, type Visit, type VisitAdvice } from '../ic-judgment'

const route = useRoute()
const router = useRouter()
const filters = reactive(emptyFilters())
const pane = computed(() => !IS_STATIC && (route.query.view === 'book' || route.hash === '#visit-list') ? 'book' : 'search')
const pinError = ref('')
const pinNotice = ref('')
const returnFilters = computed(() => visitSearchQuery(route.query))
onMounted(() => { if (!IS_STATIC) void refreshBook() })
watch(pane, () => { if (!IS_STATIC) void refreshBook() })
onVisitChange(refreshBook)
const tracks: Record<string, string> = { 'ai-for-ic': '用 AI 做芯片研究', 'ic-for-ai': '为 AI 做芯片' }

// Form edits remain a draft until submitted. Back/forward restores the exact search.
const applied = computed(() => {
  const one = (key: string) => {
    const value = route.query[key]
    return typeof value === 'string' ? value.trim() : ''
  }
  const many = (key: string) => [route.query[key]].flat().filter((v): v is string => typeof v === 'string' && !!v)
  const task = one('task')
  return {
    task, indicator: task ? one('indicator') : '', direction: one('topic'), keyword: one('keyword'),
    capability: one('capability'), regions: many('regions'), types: many('types'), scopes: many('scopes'),
    subject: one('subject'), organization: one('organization'), material: one('material'),
  }
})
const options = ref<SurveyResult['options']>()
const screening = ref<SurveyResult>()
const results = computed(() => screening.value && attachAdvice(screening.value, advice.value))
const hasRows = computed(() => Object.values(results.value?.groups ?? {}).some(rows => rows.length))
const relaxKeys = computed(() => {
  const data = screening.value
  return filterKeys.filter(key => data?.relax?.includes(key))
    .sort((a, b) => (data?.relaxCounts?.[b] || 0) - (data?.relaxCounts?.[a] || 0))
})
const selectedKeys = computed(() => filterKeys.filter(k => applied.value[k].length))
const error = ref('')
const exporting = ref(false)
const exportError = ref('')
const pending = ref(false)
const selected = visitShortlist
const advice = ref<VisitAdvice>()
const adviceError = ref('')
const advicePending = ref(false)
const analyzing = ref(false)
let adviceRequest: AbortController | undefined
const useSuggestions = ref(false)
const showAdvice = ref(false)
const queryVersion = ref(0)
const requested = computed(() => canScreen(applied.value))
const canAnalyze = computed(() => hasFocus(applied.value))
// A question passed from a topic explains the intent. It is not evidence about a team.
const topicQuestion = computed(() => (applied.value.direction || applied.value.keyword || applied.value.task) && typeof route.query.question === 'string'
  ? route.query.question.trim().slice(0, 400) : '')
const questionDraft = ref('')
const sameFocus = computed(() => filters.task === applied.value.task && filters.indicator === applied.value.indicator &&
  filters.direction === applied.value.direction && filters.keyword === applied.value.keyword)
const expandedFilters = ref(false)
const placeSearch = ref('')
const places = computed(() => (options.value?.regions ?? []).filter(name =>
  filters.regions.includes(name) || name.includes(placeSearch.value.trim())))
const showForm = ref(true)
const canSearch = computed(() => canScreen(filters))
const taskOptions = computed(() => options.value?.tasks || [])
const indicators = computed(() => taskOptions.value.find(t => t.id === filters.task)?.indicators || [])
const scopeOptions = Object.entries(collaborationLabels).filter(([id]) => id !== 'parent')
const moreFilters = (f: Filters) => [
  ...f.regions, ...f.types.map(k => unitTypes[k]), ...f.scopes.map(k => collaborationLabels[k as keyof typeof collaborationLabels]),
].filter(Boolean)
const purpose = computed(() => {
  const f = applied.value
  const task = taskOptions.value.find(t => t.id === f.task)
  const indicator = task?.indicators?.find(i => i.id === f.indicator)
  const resolved = options.value?.directionRoutes?.[f.direction] || f.direction
  const direction = tracks[resolved] || options.value?.topics.find(t => t.id === resolved)?.name
  return [
    f.task && (task?.title || '所选任务'), f.indicator && (indicator?.label || '所选指标已失效'),
    f.direction && (direction ? direction + (resolved !== f.direction ? '（按现行专题）' : '') : '所选方向已失效'), f.keyword,
    f.capability && '能力「' + f.capability + '」', f.material && (options.value?.material || '所选资料'),
  ].filter(Boolean).join(' · ')
})
const limits = computed(() => {
  const f = applied.value
  return [f.subject && findSubject(f.subject)?.name, f.organization && (options.value?.organization || findSubject(f.organization)?.name),
    ...moreFilters(f)].filter(Boolean).join('、')
})
const selectionPurpose = computed(() => [purpose.value || limits.value, topicQuestion.value].filter(Boolean).join(' · '))
const hasFilters = computed(() => Object.values(filters).some(value => value.length))
const shortlist = computed(() => Object.values(selected))
const currentShortlist = computed(() => route.hash === '#visit-list' ||
  shortlist.value.some(row => row.purpose === selectionPurpose.value))
const showReviews = ref(false)

function editFilters() {
  placeSearch.value = ''
  const f = applied.value
  questionDraft.value = topicQuestion.value
  Object.assign(filters, f, { regions: [...f.regions], types: [...f.types], scopes: [...f.scopes] })
  filters.direction = options.value?.directionRoutes?.[f.direction] || f.direction
  expandedFilters.value = Boolean(f.capability || moreFilters(f).length)
  showForm.value = true
}

watch(applied, () => {
  editFilters()
  showForm.value = !requested.value
  showReviews.value = false
  useSuggestions.value = false
  showAdvice.value = false
}, { immediate: true })

function refreshReview(studyId: string) {
  for (const row of Object.values(selected)) {
    if (row.sources.some(s => s.studyId === studyId)) delete selected[row.id]
  }
  queryVersion.value++
}

async function loadAdvice(analyze: boolean) {
  if (IS_STATIC || !canAnalyze.value) return
  showAdvice.value = true
  adviceRequest?.abort()
  const request = new AbortController()
  adviceRequest = request
  analyzing.value = analyze
  advicePending.value = true
  adviceError.value = ''
  try {
    const body = { ...applied.value, question: topicQuestion.value, analyze }
    const result = await judgment<VisitAdvice>('/survey/advice', 'POST', body, request.signal)
    if (request.signal.aborted) return
    advice.value = result
    for (const row of result.rows) {
      // Auto-refresh only the selection for this exact query.
      if (selected[row.id]?.purpose !== selectionPurpose.value) continue
      const updated = Object.values(results.value?.groups ?? {}).flat().find(entry => entry.id === row.id)
      if (updated) selected[row.id] = { ...updated, purpose: selectionPurpose.value }
    }
  } catch (cause) {
    if (!request.signal.aborted) adviceError.value = (cause as Error).message
  } finally {
    if (!request.signal.aborted) advicePending.value = analyzing.value = false
  }
}
onBeforeUnmount(() => adviceRequest?.abort())

watch([applied, queryVersion, useSuggestions], async ([query, , includeSuggestions], _, cleanup) => {
  const request = new AbortController()
  cleanup(() => request.abort())
  adviceRequest?.abort()
  advicePending.value = analyzing.value = false
  advice.value = undefined
  adviceError.value = ''
  screening.value = undefined
  pinError.value = pinNotice.value = ''
  if (pane.value !== 'search') { pending.value = false; return }
  showAdvice.value = false
  pending.value = true
  error.value = ''
  try {
    if (IS_STATIC || canScreen(query)) {
      const path = !IS_STATIC && query.task && includeSuggestions ? '/survey?include_suggestions=true' : '/survey'
      const result = await judgment<SurveyResult>(path, 'POST', query, request.signal)
      if (request.signal.aborted) return
      screening.value = result
      options.value = result.options
    } else {
      const { organization, material } = query
      const choices = await judgment<SurveyResult['options']>('/survey/options', 'POST', { organization, material }, request.signal)
      if (!request.signal.aborted) options.value = choices
    }
  } catch (cause) {
    if (!request.signal.aborted) { error.value = (cause as Error).message; showForm.value = true }
  } finally {
    if (!request.signal.aborted) pending.value = false
  }
}, { immediate: true })

function submit() {
  if (!canSearch.value || pending.value) return
  const { direction, ...rest } = filters
  const query: Record<string, string | string[]> = {}
  for (const [key, value] of Object.entries({ topic: direction, ...rest })) {
    const normalized = typeof value === 'string' ? value.trim() : [...value]
    if (normalized.length) query[key] = normalized
  }
  if (sameFocus.value && questionDraft.value.trim()) query.question = questionDraft.value.trim()
  const destination = { name: 'visit-screening', query }
  const nextPath = router.resolve(destination).fullPath
  if (nextPath === route.fullPath) {
    showForm.value = false
    queryVersion.value++
  } else void router.push(destination)
}

function relax(key: FilterKey) {
  Object.assign(filters, withoutFilter(applied.value, key))
  if (canScreen(filters)) submit()
  else resetFilters()
}

function broaden(direction: string) {
  Object.assign(filters, applied.value, { direction })
  submit()
}

function resetFilters() {
  placeSearch.value = ''
  questionDraft.value = ''
  Object.assign(filters, emptyFilters())
  expandedFilters.value = false
  showForm.value = true
  if (Object.keys(route.query).length) void router.push({ name: 'visit-screening' })
}

function selection(row: Visit) {
  const choice = selectedFor(row,selectionPurpose.value,applied.value.task,results.value?.visitPlan)
  const note = visitNote(row,selectionPurpose.value,topicQuestion.value,true)
  const supplement = !!(topicQuestion.value || row.studyFocus || row.advice || applied.value.keyword || applied.value.material)
  const needsNote = supplement && choice.pairs.length > 0 && choice.matching.some(r =>
    !r.notes.some(n => n.purpose === note.purpose && n.question === note.question && n.wanted === note.wanted))
  return { ...choice, note:supplement ? note : undefined, checked: choice.checked && !needsNote }
}
function checked(row: Visit) {
  return IS_STATIC ? !!selected[row.id] : selection(row).checked
}
async function toggle(row: Visit) {
  if (IS_STATIC) {
    if (selected[row.id]) delete selected[row.id]
    else if (requested.value && !showForm.value) selected[row.id] = { ...row, purpose: selectionPurpose.value }
    return
  }
  if (saving.value) return
  const s = selection(row)
  pinError.value = pinNotice.value = ''
  try {
    if (s.checked) {
      if (!window.confirm('从拜访清单移出本次选择的 ' + s.matching.length + ' 条记录？')) return
      await setActive(s.matching,false)
      pinNotice.value = '已从拜访清单移出。'
    } else if (s.pairs.length) {
      await selectRows(s.pairs, s.note)
      pinNotice.value = row.name + ' 已加入拜访清单。'
    } else {
      const task = book.value?.tasks.find(t => t.id === applied.value.task)
      if (applied.value.task && !task) throw Error('请刷新清单后再核对任务。')
      await saveExploratory(row, selectionPurpose.value, topicQuestion.value, task)
      pinNotice.value = row.name + ' 已加入拜访清单。'
    }
  } catch (e) { pinError.value = (e as Error).message }
}

function visitList() {
  return ['# 拜访清单', '', '> 内部使用 · ' + shortlist.value.length + ' 个对象', '',
    '| 调研对象 | 任务与指标 | 调研理由 | 具体问题 |',
    '| --- | --- | --- | --- |',
    ...shortlist.value.map(row => {
      const organization = row.unit && row.unit !== row.name ? row.unit : ''
      const purpose = [row.purpose, ...row.matchedIndicators, ...row.limitedIndicators].filter(Boolean).join(' · ')
      return '| ' + [[row.name, organization, row.city].filter(Boolean).join(' · '), purpose,
        row.reason, row.issues.map(issue => issue.text).join('　')].map(value => markdown(value || '—')).join(' | ') + ' |'
    })]
}

function meetingBrief() {
  return ['# 会见准备材料', '', '> 内部使用 · ' + shortlist.value.length + ' 个对象', '', ...shortlist.value.flatMap(row => {
    const workUrls = new Set(row.matchedWorks.flatMap(work => work.sources.map(source => source.url)))
    const otherSources = row.sources.filter(source => !workUrls.has(source.url))
    return [
      '## ' + markdown(row.name), '',
      '> ' + [row.unit !== row.name ? row.unit : '', collaborationLabels[row.scope], row.city].filter(Boolean).map(markdown).join(' · '),
      ...(!row.sources[0]?.studyId && row.publicationUnit && row.publicationUnit !== row.unit ? ['论文署名机构　' + markdown(row.publicationUnit)] : []),
      ...(row.purpose ? ['调研方向　' + markdown(row.purpose)] : []),
      ...(namedPeople(row).length ? ['关联人员　' + namedPeople(row).map(p => markdown(p.name + '（' + p.role + '）')).join('、')] : []),
      '', '调研理由　' + (row.group ? groupLabels[row.group] + '　' : '') + markdown(row.reason) + ' ' + gradeLabel(row.sources[0]?.grade),
      ...(row.advice ? [
        '提问依据　' + markdown(row.adviceReason || row.advice.focus) + (row.adviceSource ? ' ' + evidenceMarkdown(row.adviceSource) : ''),
        ...(row.advice.partial ? ['仅供方法参考，需先核实适用条件。'] : []),
        '想解决的问题　' + markdown(row.advice.label || row.advice.focus),
        '希望带回　' + markdown(row.advice.takeaway),
        '待核实　' + markdown(row.advice.limit),
        ...(row.advice.gap ? ['适用限制　' + markdown(row.advice.gap)] : []),
        '所引片段　' + markdown(row.advice.excerpt),
      ] : []),
      ...(row.taskFit ? ['任务匹配情况　' + markdown(row.taskFit)] : []),
      ...(visitReferenceOnly(row) ? ['同方向参考，暂无当前任务指标的直接依据。'] : []),
      ...(row.latest ? ['最近公开进展　' + markdown(row.latest)] : []),
      ...(row.matchedIndicators.length ? ['关联任务指标　' + row.matchedIndicators.map(markdown).join('、')] : []),
      ...(row.limitedIndicators.length ? ['仅作参考，需核对条件　' + row.limitedIndicators.map(markdown).join('、')] : []),
      '', '### 具体问题', '',
      ...(row.issues.length ? row.issues.map(issue => '- ' + markdown(issue.text) + '（' + markdown([issue.topicName, issue.origin].filter(Boolean).join(' · ')) + '）' +
        (issue.hint ? ' ' + markdown(issue.hint) : '') +
        (issue.url && issue.source?.url !== issue.url ? ' ' + evidenceMarkdown({ title: '议题依据', url: issue.url, grade: issue.grade }) : '') +
        (issue.source ? ' ' + evidenceMarkdown(issue.source) : '')) : ['暂无已整理的建议议题。']),
      '', '### 对接依据与验证条件', '',
      ...row.sources.filter(s => s.studyId).flatMap((source, i) => [
        evidenceMarkdown(source) + '　' + (source.studyId?.startsWith('arxiv:') ? '预印本' : '已发表论文') + ' · ' + markdown(source.date || ''),
        ...(i === 0 ? (source.parties || []).map(p => '- ' + markdown((p.name === p.author ? p.name : p.name + ' · ' + p.author) +
          '（' + p.affiliation + '）')) : [markdown(source.aiUse || '')]),
        ...(i === 0 && source.bylineUrl ? [evidenceMarkdown({ title: '核对作者和单位', url: source.bylineUrl, grade: source.grade }),
          '　此等级只确认共同研究，具体分工和技术指标需另行核实。'] : []),
        '',
      ]),
      ...row.matchedWorks.filter(w => !w.studyId || w.benchmarks?.length).flatMap(work => [
        markdown(work.title), markdown(work.reason),
        ...(work.role && work.role !== work.reason ? [markdown(work.role)] : []),
        '', ...work.sources.map(source => '- ' + evidenceMarkdown(source)), '',
        ...(work.benchmarks ?? []).flatMap(benchmark => [
          '> ' + markdown(benchmark.title),
          ...Object.entries(benchmark.conditions).map(([label, value]) => '> ' + markdown(label + '：' + value)),
          '> 公开结果：' + markdown(benchmark.result),
          '> 适用范围：' + markdown(benchmark.boundary),
          '> ' + evidenceMarkdown(benchmark.source), '',
        ]),
      ]),
      ...otherSources.filter(s => !s.studyId).map(source => '- ' + evidenceMarkdown(source)),
      ...(!row.matchedWorks.length && !otherSources.length ? ['暂无已关联的公开依据。'] : []),
      '',
    ]
  })]
}

async function exportVisit(prepare: boolean) {
  if (exporting.value) return
  const lines = prepare ? meetingBrief() : visitList()
  exporting.value = true
  exportError.value = ''
  try {
    await downloadJudgmentPdf(prepare ? '会见准备材料' : '拜访清单', lines.join('\n'), prepare ? 'meeting-brief' : 'visit-list')
  } catch {
    exportError.value = 'PDF 下载失败，请重试。'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div class="mx-auto max-w-4xl space-y-6">
    <header class="flex flex-wrap items-start justify-between gap-3">
      <div>
        <h2 class="font-serif text-3xl font-bold">{{ pane === 'book' ? '拜访清单' : '调研对象筛选' }}</h2>
        <p v-if="showForm && pane==='search'" class="mt-2 text-sm leading-6 text-stone-600 dark:text-stone-400">方向、地区、单位类型、关注能力，任填一项即可筛选。也可以直接选择任务或输入问题。</p>
      </div>
      <button v-if="!IS_STATIC && pane==='search' && showForm" type="button" class="py-1 text-sm text-accent hover:underline" :aria-expanded="showReviews"
        @click="showReviews = !showReviews">{{ showReviews ? '收起合作核对' : '核对合作线索' }}</button>
    </header>
    <div v-if="!IS_STATIC" class="visits space-y-4">
      <nav aria-label="调研流程" class="v-tabs">
        <RouterLink :to="{name:'visit-screening',query:returnFilters}" :aria-current="pane==='search' ? 'page' : 'false'">筛选对象</RouterLink>
        <RouterLink :to="{name:'visit-screening',query:{...returnFilters,view:'book'}}" :aria-current="pane==='book' ? 'page' : 'false'">拜访清单 <span v-if="livePeople.size">· {{ livePeople.size }}</span></RouterLink>
      </nav>
      <p v-if="bookError" role="alert" class="v-alert">清单暂时未能刷新。{{ bookError }}
        <button type="button" class="underline" @click="refreshBook">重试</button></p>
      <p v-if="reading && !book" role="status">正在读取拜访清单…</p>
      <VisitBook v-if="book && pane === 'book'" />
    </div>
    <template v-if="pane==='search'">
    <VisitReviewQueue v-if="!IS_STATIC && showForm && showReviews" @changed="refreshReview" />

    <form v-if="showForm" class="space-y-4 rounded-lg border border-stone-200 bg-white p-4 text-sm dark:border-stone-700 dark:bg-stone-900 sm:p-5"
      aria-label="调研条件" @submit.prevent="submit()">
      <div v-if="filters.subject || filters.organization || filters.material" class="space-y-1">
        <p v-if="filters.subject"><strong>指定对象</strong>　{{ findSubject(filters.subject)?.name || '所选对象' }}
          <button type="button" class="ml-2 text-accent hover:underline" @click="filters.subject = ''">取消指定</button></p>
        <p v-if="filters.organization"><strong>所属机构</strong>　{{ findSubject(filters.organization)?.name || '所选机构' }}
          <button type="button" class="ml-2 text-accent hover:underline" @click="filters.organization = ''">取消机构限制</button></p>
        <p v-if="filters.material"><strong>限定资料</strong>　{{ options?.material || '当前资料' }}
          <button type="button" class="ml-2 text-accent hover:underline" @click="filters.material = ''">取消资料限制</button></p>
      </div>
      <label class="block min-w-0"><span class="block font-medium">{{ IS_STATIC ? '研究关键词' : '想了解什么' }}</span>
        <input v-model="filters.keyword" type="search" maxlength="160" class="judgment-field block w-full"
          :placeholder="IS_STATIC ? '例如 RISC-V' : '例如，如何减少 RTL 仿真中日志打印带来的额外开销？'">
      </label>
      <div class="grid gap-4 md:grid-cols-2">
        <label class="min-w-0"><span class="block font-medium">研究方向</span>
          <select v-model="filters.direction" class="judgment-field block w-full">
            <option value="">选择专题或研究主线</option>
            <optgroup label="研究主线">
              <option v-for="(name, id) in tracks" :key="id" :value="id">{{ name }}</option>
            </optgroup>
            <optgroup :label="'技术专题（' + (options?.topics.filter(t => !t.emerging).length || 0) + '）'">
              <option v-for="topic in options?.topics.filter(t => !t.emerging)" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
            </optgroup>
            <optgroup v-if="options?.topics.some(t => t.emerging)" :label="'正在跟踪的热点（' + options.topics.filter(t => t.emerging).length + '）'">
              <option v-for="topic in options.topics.filter(t => t.emerging)" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
            </optgroup>
          </select>
        </label>
        <label class="min-w-0"><span class="block font-medium">任务需求</span>
          <select v-model="filters.task" class="judgment-field block w-full" @change="filters.indicator = ''">
            <option value="">选择已有任务</option>
            <option v-for="task in taskOptions" :key="task.id" :value="task.id">{{ task.title }}</option>
          </select>
        </label>
      </div>
      <label v-if="filters.task && indicators.length" class="block min-w-0">
        <span class="block font-medium">想核实哪项任务指标？</span>
        <select v-model="filters.indicator" class="judgment-field block w-full">
          <option value="">全部任务指标</option>
          <option v-for="item in indicators" :key="item.id" :value="item.id">{{ item.label }}</option>
        </select>
      </label>
      <label v-if="!IS_STATIC && topicQuestion && sameFocus" class="block min-w-0">
        <span class="block font-medium">本次要核实的问题</span>
        <textarea v-model="questionDraft" class="judgment-field block w-full" rows="3" maxlength="400" />
        <span class="text-xs text-stone-600 dark:text-stone-400">可改写或清空。切换任务、指标、关键词或方向时会移除原问题。</span>
      </label>
      <div class="grid gap-4 border-t border-stone-200 pt-4 dark:border-stone-700 sm:grid-cols-2">
        <label class="min-w-0">关注能力<input v-model="filters.capability" maxlength="160" class="judgment-field block w-full" placeholder="例如流片验证、先进封装"></label>
        <fieldset>
          <legend>单位类型</legend>
          <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <label v-for="(label, id) in unitTypes" :key="id"><input v-model="filters.types" type="checkbox" :value="id"> {{ label }}</label>
          </div>
        </fieldset>
        <fieldset class="min-w-0 sm:col-span-2">
          <legend>所在地区 <span class="text-xs text-stone-500">省市可多选，同一条件任选其一，不同条件同时满足</span></legend>
          <div class="mt-2 flex flex-wrap items-center gap-3">
            <input v-model="placeSearch" type="search" class="judgment-field min-w-0 max-w-full" placeholder="查找省份或城市" aria-label="查找省份或城市" @keydown.enter.prevent>
            <span v-if="filters.regions.length" class="text-xs">{{ filters.regions.join('、') }}
              <button type="button" class="ml-2 text-accent underline" @click="filters.regions = []">清空地区</button>
            </span>
          </div>
          <div class="mt-2 flex max-h-28 flex-wrap gap-x-4 gap-y-2 overflow-y-auto py-1">
            <label v-for="region in places" :key="region" class="cursor-pointer whitespace-nowrap">
              <input v-model="filters.regions" type="checkbox" :value="region"
                :disabled="filters.regions.length >= 30 && !filters.regions.includes(region)"> {{ region }}</label>
            <p v-if="!places.length && !pending" class="text-sm">当前主体库未列出该地区。</p>
          </div>
          <p v-if="filters.regions.length >= 30" class="mt-1 text-xs">一次最多可选 30 个地区。</p>
        </fieldset>
        <fieldset v-show="expandedFilters" class="sm:col-span-2" id="more-visit-filters">
          <legend>对象层级</legend>
          <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <label v-for="[id, label] in scopeOptions" :key="id"><input v-model="filters.scopes" type="checkbox" :value="id"> {{ label }}</label>
          </div>
        </fieldset>
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <button type="button" class="text-accent hover:underline" :aria-expanded="expandedFilters" aria-controls="more-visit-filters" @click="expandedFilters = !expandedFilters">
          {{ expandedFilters ? '收起对象层级 ▴' : '限定对象层级 ▾' }}
        </button>
        <span v-if="!expandedFilters && filters.scopes.length" class="text-xs">{{ filters.scopes.map(k => collaborationLabels[k as keyof typeof collaborationLabels]).join('、') }}</span>
        <div class="ml-auto flex items-center gap-4">
          <button v-if="hasFilters || requested" type="button" class="hover:underline" @click="resetFilters">清空条件</button>
          <button type="submit" class="judgment-button" :disabled="!canSearch || pending">筛选对象</button>
        </div>
      </div>
      <p v-if="options?.coverage" class="text-xs leading-5 text-stone-600 dark:text-stone-400">
        覆盖 {{ options.coverage.eligible }} 个境内对象，含团队、具体单位和个人。仅有上级机构、属地待核实或境外对象不参与筛选。
        <template v-if="!IS_STATIC">本地筛选不调用付费模型。</template>
      </p>
    </form>

    <section v-else-if="requested && options && !pending" class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-700 dark:bg-stone-900" aria-label="本次调研">
      <div class="min-w-0 flex-1 basis-80">
        <p class="text-xs text-stone-600 dark:text-stone-400">本次调研</p>
        <h3 class="mt-1 break-words text-lg font-semibold">{{ purpose || limits }}</h3>
        <p v-if="topicQuestion" class="mt-1 break-words text-sm leading-6">关注的问题　{{ topicQuestion }}</p>
        <p v-if="purpose && limits" class="mt-1 text-sm">{{ limits }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <RouterLink v-if="applied.task && applied.indicator" :to="{name:'task-matching', params:{taskId:applied.task},query:{indicator:applied.indicator},hash:'#peer-comparison'}" class="text-accent hover:underline">返回任务对照</RouterLink>
        <button type="button" class="judgment-button" @click="editFilters">调整条件</button>
        <button type="button" class="text-accent hover:underline" @click="resetFilters">清空条件</button>
      </div>
    </section>

    <p v-if="pending" role="status" class="text-sm">{{ requested ? (useSuggestions ? '正在用最新公开材料复核已有分工…' : '正在筛选公开成果并核对分组依据…') : '正在读取研究方向和任务…' }}</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}
      <button type="button" class="underline" @click="queryVersion++">重试</button>
    </p>
    <section v-if="!IS_STATIC && !showForm && !pending && results && canAnalyze"
      class="space-y-3 rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700" aria-label="补充分析">
      <div class="flex flex-wrap items-center gap-x-5 gap-y-2">
        <button type="button" class="text-accent hover:underline" :aria-expanded="showAdvice"
          @click="showAdvice ? showAdvice = false : advice ? showAdvice = true : loadAdvice(false)">
          {{ showAdvice ? '收起分析详情' : '查看已有分析与补充提问' }}
        </button>
        <label v-if="applied.task"><input type="checkbox" v-model="useSuggestions"> 同时核对已有分工建议（耗时较长）</label>
        <span class="text-xs text-stone-600 dark:text-stone-400">仅主动生成补充问题时可能产生模型费用。</span>
      </div>
      <VisitRecommendations v-if="showAdvice" :result="advice" :pending="advicePending" :analyzing="analyzing" :error="adviceError"
        @run="loadAdvice(true)" />
    </section>

    <details v-if="IS_STATIC && shortlist.length" id="visit-list" :open="currentShortlist" class="scroll-mt-3 rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700" aria-label="拜访清单">
      <summary class="cursor-pointer font-semibold">我的拜访清单（{{ shortlist.length }}）</summary>
      <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="row in shortlist" :key="row.id" class="flex items-baseline gap-3 py-2">
          <div class="min-w-0 flex-1 break-words">
            <button type="button" class="text-left font-medium hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
            <span class="ml-2 text-xs text-stone-600 dark:text-stone-400">{{ [row.group && groupLabels[row.group], row.purpose].filter(Boolean).join('　') }}</span>
            <p class="mt-1"><strong>调研理由　</strong>{{ row.reason }}</p>
            <p class="mt-1 font-semibold">具体问题</p>
            <ol class="mt-1 list-decimal pl-5 leading-6"><li v-for="issue in row.issues" :key="JSON.stringify([issue.taskId,issue.indicator,issue.text])">{{ issue.text }}</li></ol>
          </div>
          <button type="button" :aria-label="'移除' + row.name" class="text-accent hover:underline" @click="toggle(row)">移除</button>
        </li>
      </ul>
      <div class="mt-3 flex flex-wrap gap-3">
        <button type="button" class="judgment-button" :disabled="exporting" @click="exportVisit(false)">导出拜访清单 PDF</button>
        <button type="button" class="judgment-button" :disabled="exporting" @click="exportVisit(true)">导出会见准备材料 PDF</button>
        <span v-if="exporting" role="status">正在生成 PDF…</span>
        <p v-if="exportError" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ exportError }}</p>
      </div>
    </details>

    <template v-if="!showForm && requested && !pending && results">
      <div v-if="!IS_STATIC && (pinNotice || pinError || saving)" class="visits space-y-2">
        <p v-if="pinError" class="v-error" role="alert">{{ pinError }}</p>
        <p v-else-if="pinNotice || saving" class="v-ok" role="status">{{ saving ? '正在核对并保存…' : pinNotice }}
          <RouterLink v-if="!saving" class="underline" :to="{name:'visit-screening',query:{...returnFilters,view:'book'}}">查看清单 →</RouterLink>
        </p>
      </div>
      <VisitResults v-if="hasRows" :key="route.fullPath" :data="results" :checked="checked" :saving="saving" @toggle="toggle" />
      <section v-else class="space-y-3 rounded-lg border border-stone-200 p-5 dark:border-stone-700" role="status">
        <h3 class="font-semibold">没有找到同时满足这些条件的对象</h3>
        <div v-if="results.emptyContext" class="space-y-2 text-sm leading-6">
          <p>{{ results.emptyContext.reason }}
            <RouterLink v-if="results.emptyContext.topic" class="text-accent hover:underline"
              :to="{name:'ic-technology-topic',params:{topicId:results.emptyContext.topic}}">核对热点来源（{{ results.emptyContext.sourceCount }} 条）</RouterLink>
            <RouterLink v-if="results.emptyContext.task && !IS_STATIC" class="text-accent hover:underline"
              :to="{name:'task-matching',params:{taskId:results.emptyContext.task},query:{indicator:results.emptyContext.indicator,evidence:'1'}}">查看该指标的本地证据</RouterLink>
          </p>
          <template v-if="results.emptyContext.alternatives?.length">
            <p>可改查这些来源涉及的技术专题，其他条件保持不变。改查后的结果仅供扩大调研范围。</p>
            <div class="flex flex-wrap gap-2">
              <button v-for="alt in results.emptyContext.alternatives" :key="alt.id" type="button" class="judgment-button" @click="broaden(alt.id)">
                改查{{ alt.name }}（{{ alt.sources }} 条相关来源）
              </button>
            </div>
          </template>
        </div>
        <p v-if="!results.emptyContext || relaxKeys.length" class="text-sm leading-6">{{ relaxKeys.length ? '可以先放宽下列条件，其余筛选保持不变。' :
          '当前资料不足，建议更换检索词或逐项检查所选条件。' }}</p>
        <div class="flex flex-wrap gap-2">
          <button v-for="key in relaxKeys.length ? relaxKeys : selectedKeys" :key="key" type="button"
            class="judgment-button" @click="relax(key)">
            {{ selectedKeys.length === 1 ? '重新选择' : '取消' }}{{ filterLabels[key] }}
            <template v-if="selectedKeys.length > 1 && results.relaxCounts?.[key]">（可查 {{ results.relaxCounts[key] }} 个）</template>
          </button>
        </div>
      </section>
    </template>
    </template>
  </div>
</template>
