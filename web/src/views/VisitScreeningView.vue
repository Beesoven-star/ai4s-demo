<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, defineAsyncComponent, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import VisitReviewQueue from '../components/VisitReviewQueue.vue'
import VisitRecommendations from '../components/VisitRecommendations.vue'
import VisitContact from '../components/VisitContact.vue'
import { collaborationLabels, findSubject, openSubject } from '../research-subjects'
import { contactLabels, downloadJudgmentPdf, evidenceMarkdown, gradeLabel, judgment, markdown, unitTypes, visitShortlist,
  visitReferenceOnly, type Contact, type SurveyResult, type Visit, type VisitAdvice } from '../ic-judgment'

const PublicVisitResults = IS_STATIC ? defineAsyncComponent(() => import('../components/PublicVisitResults.vue')) : null

const route = useRoute()
const router = useRouter()
const emptyFilters = () => ({ task: '', indicator: '', direction: '', keyword: '', regions: [] as string[], types: [] as string[],
  scopes: [] as string[], capability: '', subject: '', organization: '', material: '' })
type Filters = ReturnType<typeof emptyFilters>
const filters = reactive(emptyFilters())
const tracks: Record<string, string> = { 'ai-for-ic': '用 AI 做芯片研究', 'ic-for-ai': '为 AI 做芯片' }

function hasPurpose(f: Filters) {
  return Boolean(f.task || f.direction || f.keyword.trim() || f.capability.trim() || f.material)
}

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
const publicResults = ref<SurveyResult>()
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
let submittedPath = ''
const queryVersion = ref(0)
const requested = computed(() => hasPurpose(applied.value))
// A question passed from a topic explains the intent. It is not evidence about a team.
const topicQuestion = computed(() => (applied.value.direction || applied.value.keyword) && !applied.value.task && typeof route.query.question === 'string'
  ? route.query.question.trim().slice(0, 400) : '')
const expandedFilters = ref(false)
const showForm = ref(true)
const canSearch = computed(() => hasPurpose(filters))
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
  const direction = tracks[f.direction] || options.value?.topics.find(t => t.id === f.direction)?.name
  return [
    f.task && (task?.title || '所选任务'), f.indicator && (indicator?.label || '所选指标已失效'),
    f.direction && (direction || '所选方向已失效'), f.keyword,
    f.capability && '能力「' + f.capability + '」', f.material && (options.value?.material || '所选资料'),
  ].filter(Boolean).join(' · ')
})
const limits = computed(() => {
  const f = applied.value
  return [f.subject && findSubject(f.subject)?.name, f.organization && (options.value?.organization || findSubject(f.organization)?.name),
    ...moreFilters(f)].filter(Boolean).join('、')
})
const selectionPurpose = computed(() => [purpose.value, topicQuestion.value].filter(Boolean).join(' · '))
const hasFilters = computed(() => Object.values(filters).some(value => value.length))
const shortlist = computed(() => Object.values(selected))
const currentShortlist = computed(() => !showForm.value && !pending.value &&
  shortlist.value.some(row => row.purpose === selectionPurpose.value))
const showReviews = ref(false)

function editFilters() {
  const f = applied.value
  Object.assign(filters, f, { regions: [...f.regions], types: [...f.types], scopes: [...f.scopes] })
  expandedFilters.value = Boolean(f.capability || moreFilters(f).length)
  showForm.value = true
}

watch(applied, () => {
  editFilters()
  showForm.value = !requested.value
  showReviews.value = false
}, { immediate: true })

function refreshReview(studyId: string) {
  for (const row of Object.values(selected)) {
    if (row.sources.some(s => s.studyId === studyId)) delete selected[row.id]
  }
  queryVersion.value++
}

function syncContact(id: string, saved: Contact) {
  for (const row of advice.value?.rows ?? []) {
    if (row.id === id) row.contact = saved
  }
  if (selected[id]) selected[id] = { ...selected[id], contact: saved }
}

async function loadAdvice(analyze: boolean) {
  if (IS_STATIC || !requested.value) return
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
    for (const row of result.rows) if (selected[row.id]) syncContact(row.id, row.contact)
  } catch (cause) {
    if (!request.signal.aborted) adviceError.value = (cause as Error).message
  } finally {
    if (!request.signal.aborted) advicePending.value = analyzing.value = false
  }
}
onBeforeUnmount(() => adviceRequest?.abort())

watch([applied, queryVersion], async ([query], _, cleanup) => {
  const request = new AbortController()
  cleanup(() => request.abort())
  adviceRequest?.abort()
  advicePending.value = analyzing.value = false
  advice.value = undefined
  adviceError.value = ''
  // A bookmark, refresh or back navigation never authorizes a new paid request.
  const analyze = submittedPath === route.fullPath
  submittedPath = ''
  if (hasPurpose(query)) void loadAdvice(analyze)
  pending.value = true
  error.value = ''
  try {
    if (IS_STATIC) {
      const result = await judgment<SurveyResult>('/survey', 'POST', hasPurpose(query) ? query : emptyFilters(), request.signal)
      if (request.signal.aborted) return
      publicResults.value = result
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
  if (!filters.task && direction === applied.value.direction && filters.keyword === applied.value.keyword && topicQuestion.value) query.question = topicQuestion.value
  const destination = { name: 'visit-screening', query }
  const nextPath = router.resolve(destination).fullPath
  submittedPath = nextPath
  if (nextPath === route.fullPath) {
    showForm.value = false
    queryVersion.value++
  } else void router.push(destination)
}

function resetFilters() {
  Object.assign(filters, emptyFilters())
  expandedFilters.value = false
  showForm.value = true
  if (Object.keys(route.query).length) void router.push({ name: 'visit-screening' })
}

function toggle(row: Visit) {
  if (selected[row.id]) delete selected[row.id]
  else if (requested.value && !showForm.value) selected[row.id] = { ...row, purpose: selectionPurpose.value }
}

function visitList() {
  return ['# 拜访清单', '', '> 内部使用 · ' + shortlist.value.length + ' 个对象', '',
    '| 拜访对象与归属 | 调研方向与拟核实的问题 | 地区 | 署名作者或关联人员 | 联系与经办 |',
    '| --- | --- | --- | --- | --- |',
    ...shortlist.value.map(row => {
      const organization = row.unit && row.unit !== row.name ? row.unit : ''
      const authors = row.sources.flatMap(s => s.parties?.filter(p => p.id === row.id).map(p => p.author) || [])
      const people = [...new Set(authors.length ? authors : [...row.people, ...(row.publicationPeople || [])].map(person => person.name))].join('、')
      const contactInfo = [row.contact.date, contactLabels[row.contact.status],
        row.contact.contact && '经办 ' + row.contact.contact].filter(Boolean).join(' · ')
      const purpose = [row.advice?.partial && '方法参考', row.purpose, row.issues[0]?.text, row.advice?.takeaway].filter(Boolean).join(' · ')
      return '| ' + [[row.name, organization].filter(Boolean).join(' · '), purpose, row.city, people, contactInfo]
        .map(value => markdown(value || '未登记')).join(' | ') + ' |'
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
      '', '入选依据　' + markdown(row.reason) + (row.advice ? '' : ' ' + gradeLabel(row.sources[0]?.grade)),
      ...(row.advice ? [
        ...(row.advice.partial ? ['仅供方法参考，需先核实适用条件。'] : []),
        '想解决的问题　' + markdown(row.advice.label || row.advice.focus),
        '希望带回　' + markdown(row.advice.takeaway),
        '待核实　' + markdown(row.advice.limit),
      ] : []),
      ...(row.taskFit ? ['任务匹配情况　' + markdown(row.taskFit)] : []),
      ...(visitReferenceOnly(row) ? ['同方向参考，暂无当前任务指标的直接依据。'] : []),
      ...(row.latest ? ['最近公开进展　' + markdown(row.latest)] : []),
      ...(row.matchedIndicators.length ? ['关联任务指标　' + row.matchedIndicators.map(markdown).join('、')] : []),
      ...(row.limitedIndicators.length ? ['仅作参考，需核对条件　' + row.limitedIndicators.map(markdown).join('、')] : []),
      '', '### 建议议题', '',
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
      '', '### 会后记录', '',
      '拟共享的资料　_______________________________________________', '',
      '负责人及下一步　_____________________________________________', '',
      '复核时间与验收方式　_________________________________________', '',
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
        <h2 class="font-serif text-3xl font-bold">调研对象筛选</h2>
        <p v-if="showForm" class="mt-2 text-sm leading-6 text-stone-600 dark:text-stone-400">写下想弄清的问题，或选择研究方向、已有任务。填写多项时会一起考虑。</p>
      </div>
      <button v-if="!IS_STATIC && showForm" type="button" class="py-1 text-sm text-accent hover:underline" :aria-expanded="showReviews"
        @click="showReviews = !showReviews">{{ showReviews ? '收起合作核对' : '核对合作线索' }}</button>
    </header>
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
            <optgroup label="技术专题">
              <option v-for="topic in options?.topics.filter(t => !t.emerging)" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
            </optgroup>
            <optgroup v-if="options?.topics.some(t => t.emerging)" label="正在跟踪的热点">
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
      <div v-show="expandedFilters" id="more-visit-filters" class="grid gap-4 border-t border-stone-200 pt-4 dark:border-stone-700 sm:grid-cols-2">
        <label class="min-w-0">关注能力<input v-model="filters.capability" maxlength="160" class="judgment-field block w-full" placeholder="例如流片验证、先进封装"></label>
        <fieldset>
          <legend>单位类型</legend>
          <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <label v-for="(label, id) in unitTypes" :key="id"><input v-model="filters.types" type="checkbox" :value="id"> {{ label }}</label>
          </div>
        </fieldset>
        <fieldset class="sm:col-span-2">
          <legend>所在地区</legend>
          <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <label v-for="region in options?.regions" :key="region"><input v-model="filters.regions" type="checkbox" :value="region"> {{ region }}</label>
          </div>
        </fieldset>
        <fieldset class="sm:col-span-2">
          <legend>对象层级</legend>
          <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
            <label v-for="[id, label] in scopeOptions" :key="id"><input v-model="filters.scopes" type="checkbox" :value="id"> {{ label }}</label>
          </div>
        </fieldset>
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
        <button type="button" class="text-accent hover:underline" :aria-expanded="expandedFilters" aria-controls="more-visit-filters" @click="expandedFilters = !expandedFilters">
          {{ expandedFilters ? '收起更多条件 ▴' : '更多条件 ▾' }}
        </button>
        <span v-if="!expandedFilters" class="text-xs text-stone-600 dark:text-stone-400">{{ [filters.capability, ...moreFilters(filters)].filter(Boolean).join('、') || '能力、地区、单位类型、对象层级' }}</span>
        <div class="ml-auto flex items-center gap-4">
          <button v-if="hasFilters || requested" type="button" class="hover:underline" @click="resetFilters">清空条件</button>
          <button type="submit" class="judgment-button" :disabled="!canSearch || pending">{{ IS_STATIC ? '筛选对象' : '分析调研对象' }}</button>
        </div>
      </div>
      <p v-if="!IS_STATIC" class="text-xs leading-5 text-stone-500 dark:text-stone-400">新分析会将问题、任务要求和公开成果片段发送给已配置的模型，可能产生费用。已有建议会直接复用。</p>
    </form>

    <section v-else-if="requested && options && !pending" class="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-700 dark:bg-stone-900" aria-label="本次调研">
      <div class="min-w-0 flex-1 basis-80">
        <p class="text-xs text-stone-600 dark:text-stone-400">本次调研</p>
        <h3 class="mt-1 break-words text-lg font-semibold">{{ purpose }}</h3>
        <p v-if="topicQuestion" class="mt-1 break-words text-sm leading-6">关注的问题　{{ topicQuestion }}</p>
        <p v-if="limits" class="mt-1 text-sm">{{ limits }}</p>
      </div>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        <RouterLink v-if="applied.task && applied.indicator" :to="{name:'task-matching', params:{taskId:applied.task},query:{indicator:applied.indicator},hash:'#peer-comparison'}" class="text-accent hover:underline">返回任务对照</RouterLink>
        <button type="button" class="judgment-button" @click="editFilters">调整条件</button>
      </div>
    </section>

    <p v-if="pending" role="status" class="text-sm">{{ IS_STATIC && requested ? '正在筛选公开成果…' : '正在读取研究方向和任务…' }}</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}
      <button type="button" class="underline" @click="queryVersion++">重试</button>
    </p>
    <VisitRecommendations v-if="!IS_STATIC && !showForm && requested && !pending"
      :result="advice" :pending="advicePending" :analyzing="analyzing" :error="adviceError" :selected="selected"
      @toggle="toggle" @run="loadAdvice(true)">
      <template #contact="{ row }"><VisitContact :row="row" @saved="syncContact" /></template>
    </VisitRecommendations>

    <details v-if="shortlist.length" :open="currentShortlist" class="rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700" aria-label="拜访清单">
      <summary class="cursor-pointer font-semibold">我的拜访清单（{{ shortlist.length }}）</summary>
      <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="row in shortlist" :key="row.id" class="flex items-baseline gap-3 py-2">
          <div class="min-w-0 flex-1 break-words">
            <button type="button" class="text-left font-medium hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
            <span class="ml-2 text-xs text-stone-600 dark:text-stone-400">{{ row.purpose }}</span>
            <p v-if="row.issues[0]" class="mt-1 leading-6">{{ row.issues[0].text }}</p>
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

    <PublicVisitResults v-if="IS_STATIC && !showForm && requested && !pending && publicResults"
      :key="route.fullPath" :data="publicResults" :selected="selected" @toggle="toggle" />
  </div>
</template>
