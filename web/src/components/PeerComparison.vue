<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import BenchmarkConditions from './BenchmarkConditions.vue'
import JudgmentSources from './JudgmentSources.vue'
import { collaborationLabels, subjectCatalog, openSubject, refreshSubjects, subjectTopics } from '../research-subjects'
import { downloadJudgmentPdf, evidenceMarkdown, evaluationLabels, gradeLabel, judgment, markdown, unitTypes,
  taskTiers, type Comparison, type Team, type TopicRecommendation, type Work } from '../ic-judgment'

const props = defineProps<{ taskId: string; related: boolean }>()
const emit = defineEmits<{ scopeSaved: [title: string, goal: string]; workSaved: [] }>()
const route = useRoute()
const result = ref<Comparison>()
const selected = ref<string[]>([])
let manualSelection = false
const editing = ref(false)
const ownersOnly = ref(false)
const ownerQuery = ref('')
const ownerSearch = ref<HTMLInputElement>()
const adding = ref(false)
const busy = ref(false)
const error = ref('')
const exporting = ref(false)
const notice = ref('')
const pending = ref(true)
const analyzing = ref(false)
const verifying = ref(false)
const verifiedCards = computed(() => result.value?.analysis?.verification?.papers.flatMap(paper => paper.updates) ?? [])
const online = ref(true)
const analysisError = ref('')
const update = ref(0)
const scope = reactive({ topic: '', owners: [] as string[], indicators: [] as string[], title: '', goal: '' })
const suggestions = ref<TopicRecommendation[]>()
const suggesting = ref(false)
const subjects = computed(() => subjectCatalog.value.filter(subject => subject.collaborationScope !== 'parent'))
const owningSubjects = computed(() => subjects.value.filter(subject => subject.kind !== 'person' &&
  (!IS_STATIC || [...result.value?.owners ?? [], ...result.value?.peers ?? []].some(team => team.id === subject.id))))
const ownerOptions = computed(() => {
  const query = ownerQuery.value.trim().toLowerCase()
  return owningSubjects.value.filter(subject => scope.owners.includes(subject.id) || !query ||
    [subject.name, subject.affiliation, ...subject.aliases].some(value => value?.toLowerCase().includes(query)))
})
const selectedOwnerNames = computed(() => owningSubjects.value.filter(subject => scope.owners.includes(subject.id)).map(subject => subject.name))
const scopeIndicatorCount = computed(() => ownersOnly.value ? result.value?.indicators.length ?? 0 : scope.indicators.length)
const topicOptions = computed(() => Object.keys(result.value?.formalTopics ?? {}))
const allIndicators = computed(() => [...result.value?.task.criteria ?? [], ...result.value?.task.metrics ?? []])
const columns = computed(() => {
  const data = result.value
  if (!data) return []
  const peers = new Map(data.peers.map(team => [team.id, team]))
  return [...data.owners, ...selected.value.flatMap(id => peers.get(id) ?? [])]
})
const comparedIndicators = computed(() => (result.value?.indicators ?? []).filter(indicator =>
  columns.value.some(team => team.matrix[indicator.id].length)))
const missingIndicators = computed(() => (result.value?.indicators ?? []).filter(indicator =>
  !columns.value.some(team => team.matrix[indicator.id].length)))
const comparableMetrics = computed(() => (result.value?.task.metrics ?? []).filter(metric =>
  comparedIndicators.value.some(indicator => indicator.id === metric.id) && columns.value.some(team =>
    team.matrix[metric.id].some(cell => ['同口径达标', '同口径未达标'].includes(cell.status)))))
const selectedMetrics = computed(() => (result.value?.task.metrics ?? []).filter(metric =>
  result.value?.indicators.some(indicator => indicator.id === metric.id)))
const reportedResults = computed(() => result.value?.analysis?.matches.filter(match => match.fit === 'result').length ?? 0)
function indicatorStatus(id: string, matches = result.value?.analysis?.matches ?? []) {
  const hits = matches.filter(match => match.indicator === id)
  if (hits.some(match => match.fit === 'result' && !match.differentGeneration)) return '有结果，口径待核对'
  if (hits.some(match => match.fit === 'result')) return '代际不同，不可直接比较'
  return hits.length ? '仅有方法参考' : '未找到依据'
}
const groups = computed(() => {
  const data = result.value
  if (!data) return []
  if (data.analysis) return taskTiers.map(tier => ({ ...tier, teams: data.peers.filter(row => row.tier === tier.id) }))
  return [...new Set(data.peers.map(row => row.level))].map(level => ({ id: String(level), hint: '',
    name: level ? '第 ' + level + ' 级 ' + data.stages[level] : '有公开成果，任务阶段待核实',
    teams: data.peers.filter(row => row.level === level) }))
})
const form = reactive(makeWork())

function makeWork() {
  return { subjectId: '', name: '', city: '', affiliation: '', unitType: '', topic: '', title: '', url: '', date: '',
    grade: 'B', level: 2, relation: 'parallel', reason: '', route: '', boundary: '', partnerId: '', cooperation: '', science: '',
    evaluation: Object.fromEntries(Object.keys(evaluationLabels).map(key => [key, ''])),
    values: {} as Record<string, {value: string; status: string}> }
}

watch([() => props.taskId, () => props.related, update], async ([id, related], previous, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  const changingTask = id !== previous?.[0]
  if (changingTask) { result.value = undefined; editing.value = false; adding.value = false; notice.value = ''; ownerQuery.value = '' }
  pending.value = true
  error.value = ''
  try {
    const data = await judgment<Comparison>('/comparison/' + encodeURIComponent(id) + '?include_related=' + related,
      'GET', undefined, controller.signal)
    if (controller.signal.aborted) return
    result.value = data
    if (changingTask || related !== previous?.[1]) manualSelection = false
    if (manualSelection) selected.value = selected.value.filter(key => data.peers.some(row => row.id === key))
    else {
      selected.value = data.peers.map(team => ({
        id: team.id, covered: coveredCount(team),
      })).filter(team => team.covered > 0).sort((a, b) => b.covered - a.covered).slice(0, 5).map(team => team.id)
    }
    suggestions.value = undefined
    if (!editing.value) Object.assign(scope, savedScope(data))
    if (changingTask && route.hash === '#peer-comparison') {
      await nextTick()
      document.getElementById('peer-comparison')?.scrollIntoView({ block: 'start' })
    }
  } catch (cause) {
    if (!controller.signal.aborted) { result.value = undefined; error.value = (cause as Error).message }
  } finally {
    if (!controller.signal.aborted) pending.value = false
  }
}, { immediate: true })

function savedScope(data: Comparison) {
  return { topic: data.config?.topic || data.task.topic, owners: [...data.config?.owners ?? []],
    title: data.task.title, goal: data.task.question, indicators: data.indicators.map(row => row.id) }
}

async function editScope(onlyOwners: boolean) {
  if (busy.value || !result.value) return
  if (!editing.value) {
    Object.assign(scope, savedScope(result.value))
    ownerQuery.value = ''
  }
  ownersOnly.value = onlyOwners
  editing.value = true
  if (onlyOwners) {
    await nextTick()
    ownerSearch.value?.focus()
  }
}

async function analyze(refresh = false, verifyOnly = false, source = '') {
  if (analyzing.value || verifying.value) return
  const id = props.taskId
  verifying.value = verifyOnly
  analyzing.value = !verifyOnly
  analysisError.value = ''
  try {
    const action = verifyOnly ? '/verify' + (source ? '?source=' + encodeURIComponent(source) : '') : '/analyze?refresh=' + refresh + '&online=' + online.value
    await judgment('/comparison/' + encodeURIComponent(id) + action, 'POST')
    if (verifyOnly || online.value) await refreshSubjects()
    if (props.taskId === id) update.value++
  } catch (cause) {
    if (props.taskId === id) analysisError.value = (cause as Error).message
  } finally {
    analyzing.value = false
    verifying.value = false
  }
}

function startWork() {
  if (!result.value) return
  Object.assign(form, makeWork(), { topic: scope.topic,
    values: Object.fromEntries(allIndicators.value.map(key => [key.id, { value: '', status: '已公开' }])) })
  adding.value = true
}

async function save(kind: 'scope' | 'work') {
  const id = props.taskId
  busy.value = true
  notice.value = ''
  error.value = ''
  try {
    if (kind === 'scope') {
      if (!result.value) return
      const payload = ownersOnly.value ? { ...savedScope(result.value), owners: scope.owners } : scope
      await judgment('/comparison/' + encodeURIComponent(id), 'PUT', payload)
      emit('scopeSaved', payload.title, payload.goal)
      editing.value = false
      notice.value = ownersOnly.value
        ? payload.owners.length ? '承担队伍已保存，可在「在研任务」查看。' : '已清空承担队伍。'
        : '任务研判范围已确认。'
    } else {
      const values = Object.fromEntries(Object.entries(form.values).filter(([, cell]) => cell.value.trim()))
      await judgment('/comparison/' + encodeURIComponent(id) + '/work', 'POST', { ...form, values })
      adding.value = false
      notice.value = '成果依据已登记。'
      emit('workSaved')
      await refreshSubjects()
    }
    if (id === props.taskId) update.value++
  } catch (cause) {
    if (id === props.taskId) error.value = (cause as Error).message
  } finally { busy.value = false }
}

function topicName(id: string) {
  return result.value?.formalTopics[id] || subjectTopics.find(row => row.id === id)?.name || id
}

async function recommend() {
  const id = props.taskId
  const input = { title: scope.title, goal: scope.goal }
  suggesting.value = true
  try {
    const result = await judgment<{ topics: TopicRecommendation[] }>('/recommend-topics', 'POST', input)
    if (id === props.taskId && input.title === scope.title && input.goal === scope.goal) suggestions.value = result.topics
  } catch (cause) {
    if (id === props.taskId) error.value = (cause as Error).message
  } finally { suggesting.value = false }
}

function stage(team: Team) {
  return team.level ? '第 ' + team.level + ' 级 ' + result.value?.stages[team.level] : '阶段待核实'
}

function coveredCount(team: Team) {
  return Object.values(team.matrix).filter(cells => cells.length).length
}

function workLink(work: Work) {
  return { name: 'ic-technology-topic', params: { topicId: work.topic }, query: { progress: work.progress || 'comparison-' + work.id } }
}

async function exportComparison() {
  if (!result.value || exporting.value) return
  const data = result.value
  const lines = ['# ' + markdown(data.task.title) + ' · 同向队伍', '', '依据核对截至 ' + data.reviewedOn,
    ...(missingIndicators.value.length ? ['', '所选队伍暂无指标依据：' + missingIndicators.value.map(row => markdown(row.label)).join('、')] : []),
    ...(selectedMetrics.value.length && !comparableMetrics.value.length ? ['', '所选队伍暂无同口径量化结果。'] : []),
    ...columns.value.flatMap(row => ['', '## ' + markdown(row.name) + ' · ' + stage(row),
      ...(row.tier ? [taskTiers.find(t => t.id === row.tier)?.name + ' · ' + markdown(row.tierReason || '')] : []),
      ...comparedIndicators.value.flatMap(({ id, label }) => [
        '- ' + markdown(label) + '：' + (row.matrix[id].map(cell => markdown(cell.status) + ' · ' + markdown(cell.value)
          + (cell.quote ? ' 原文 ' + markdown(cell.quote) : '') + ' ' + evidenceMarkdown(cell.evidence)).join('；') || '暂无指标依据'),
      ]), ...row.works.flatMap(work => work.url ? [
        '', evidenceMarkdown({ title: work.title, url: work.url, grade: work.grade }),
        markdown(work.reason), ...Object.entries(work.evaluation).map(([key, text]) => evaluationLabels[key] + '：' + markdown(text)),
      ] : [])])]
  exporting.value = true
  try {
    await downloadJudgmentPdf(data.task.title + ' - 同向队伍', lines.join('\n'))
  } catch {
    error.value = '对照 PDF 下载失败，请重试。'
  } finally {
    exporting.value = false
  }
}

function comparablePeers(owner: Team) {
  return result.value?.peers.filter(row => row.level >= owner.level).map(row => row.name).join('、') || '本次未发现'
}

function teamEvidence(team: Team) {
  return team.stageEvidence.filter((source, index, rows) => rows.findIndex(row => row.url === source.url) === index)
}
</script>

<template>
  <section id="peer-comparison" class="space-y-4 rounded-lg border border-stone-200 p-4 dark:border-stone-700 sm:p-5" aria-labelledby="peer-title">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="peer-title" class="font-serif text-xl font-bold">同向队伍</h3>
      <div v-if="result" class="flex flex-wrap items-center gap-3 text-sm">
        <button type="button" class="judgment-button" @click="editScope(true)">
          {{ result.owners.length ? '更改承担队伍' : '选定承担队伍' }}
        </button>
        <RouterLink v-if="result.owners.length && route.name !== 'in-progress-tasks'"
          :to="{name:'in-progress-tasks', query:{task:taskId}}" class="text-accent hover:underline">查看在研任务</RouterLink>
        <button type="button" class="text-accent hover:underline" v-if="!IS_STATIC" @click="editScope(false)">设置专题和指标</button>
        <button type="button" class="text-accent hover:underline" v-if="!IS_STATIC" @click="adding ? adding = false : startWork()">{{ adding ? '收起登记' : '补充队伍或成果' }}</button>
        <RouterLink :to="{name:'visit-screening', query:{task:taskId}}" class="text-accent hover:underline">按此任务找合作对象</RouterLink>
      </div>
    </div>
    <p v-if="pending" role="status" class="text-sm">正在读取队伍对照…</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}
      <button v-if="!result" type="button" class="underline" @click="update++">重试</button>
    </p>
    <p v-if="notice" role="status" class="text-sm">{{ notice }}</p>
    <template v-if="result">
      <div v-if="taskId.startsWith('local-')" class="rounded border border-stone-200 p-3 text-sm dark:border-stone-700">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p v-if="analyzing" role="status">{{ online ? '正在检索公开论文并核对指标…' : '正在逐项核对本库材料与任务指标…' }}</p>
          <p v-else-if="result.analysis">
            上次分析了 {{ result.analysis.materials }} 条材料，找到 {{ reportedResults }} 条相关结果和
            {{ result.analysis.matches.length - reportedResults }} 条方法参考。
            <span v-if="result.analysis.excluded">另排除 {{ result.analysis.excluded }} 条原文与指标不符的引用。</span>
          </p>
          <p v-else>尚未完成逐项证据分析。</p>
          <button v-if="!analyzing && !verifying" class="text-accent hover:underline" type="button" @click="analyze(Boolean(result.analysis))">{{ result.analysis ? '重新调用模型分析' : '调用模型分析公开证据' }}</button>
        </div>
        <label class="mt-2 block"><input v-model="online" type="checkbox" :disabled="analyzing"> 联网检索国内署名论文（OpenAlex）</label>
        <p v-if="online" class="mt-1 text-xs">联网分析后自动核对 Crossref、OpenAlex 与 ORCID。院系或身份待核实时，使用公开作者名和论文关键词检索高校官网、实验室及教师主页。证据充分才建档。</p>
        <p class="mt-1 text-xs text-stone-600 dark:text-stone-400">联网时仅向论文索引发送通用技术词，最多补充 6 篇摘要。分析时将任务名称、目标、指标和公开材料片段发送给设置中的模型服务。</p>
        <p v-if="result.analysis?.search" class="mt-2">
          OpenAlex · {{ result.analysis.search.query }} · 返回 {{ result.analysis.search.found }} 篇，去重筛选后送入模型 {{ result.analysis.search.added }} 篇
          <strong v-if="result.analysis.search.warning">{{ result.analysis.search.warning }}</strong>
        </p>
        <p v-if="result.analysis?.usage?.total_tokens" class="mt-1 text-xs">本次模型用量 {{ result.analysis.usage.total_tokens }} tokens（输入 {{ result.analysis.usage.prompt_tokens }}，输出 {{ result.analysis.usage.completion_tokens }}）</p>
        <p v-if="analysisError" role="alert" class="mt-2 text-red-700 dark:text-red-400">{{ analysisError }}</p>
        <section v-if="result.analysis?.sources?.some(source => source.online)" class="mt-3 rounded border p-3 dark:border-stone-700">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <strong>联网线索核对与入库</strong>
            <button type="button" :disabled="analyzing || verifying" class="text-accent hover:underline" @click="analyze(false, true)">
              {{ verifying ? '正在核对论文与作者…' : '仅核对署名与入库（不调用模型）' }}
            </button>
          </div>
          <template v-if="result.analysis.verification">
            <p class="my-2 text-xs">{{ result.analysis.verification.date }} · 核对 {{ result.analysis.verification.papers.length }} 篇
              · 新增 {{ verifiedCards.filter(row => row.status === '新增').length }} 个主体
              · 补充证据 {{ verifiedCards.filter(row => row.status === '补充证据').length }} 次
              · 已有记录 {{ verifiedCards.filter(row => row.status === '已有记录').length }} 条</p>
            <div class="flex flex-wrap gap-3">
              <button v-for="row in verifiedCards" :key="row.id + row.role" type="button" class="text-accent hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
            </div>
            <details class="mt-2">
              <summary class="cursor-pointer">逐篇查看署名、入库依据与待核实原因</summary>
              <article v-for="paper in result.analysis.verification.papers" :key="paper.url" class="mt-2 border-t pt-2 dark:border-stone-700">
                <a :href="safeExternalUrl(paper.url)" target="_blank" rel="noopener noreferrer" class="font-medium text-accent">{{ paper.title }} ↗</a>
                <button type="button" class="ml-2 text-xs underline" :disabled="analyzing || verifying" @click="analyze(false, true, paper.url)">仅复核此论文及高校主页</button>
                <p v-if="paper.pending">待核实 · {{ paper.pending }}</p>
                <p v-for="row in paper.updates" :key="row.id" class="mt-1">{{ row.status }} · {{ row.name }} · {{ row.role }}</p>
                <div v-for="person in paper.people" :key="person.name + person.unit" class="mt-1 text-xs">
                  {{ person.name }} · {{ person.unit || '署名院系不详' }} ·
                  <span v-if="person.pending">待核实 · {{ person.pending }}</span>
                  <a v-else-if="person.campusId" :href="safeExternalUrl(person.campusId)" target="_blank" rel="noopener noreferrer" class="text-accent">高校主页核实 ↗</a>
                  <a v-else :href="'https://orcid.org/' + person.oid" target="_blank" rel="noopener noreferrer" class="text-accent">ORCID {{ person.oid }} ↗</a>
                  <div v-if="person.campus" class="my-2 rounded bg-stone-100 p-2 dark:bg-stone-800">
                    <p v-if="person.campus.warning">{{ person.campus.warning }}</p>
                    <p v-for="hit in person.campus.matches" :key="hit.url">
                      <a :href="safeExternalUrl(hit.url)" target="_blank" rel="noopener noreferrer" class="text-accent">{{ hit.title }} ↗</a>
                      {{ hit.unit }} · {{ hit.note }}
                    </p>
                    <details v-if="person.campus.domain" class="mt-1">
                      <summary class="cursor-pointer">高校检索 · {{ person.campus.domain }} · 已读 {{ person.campus.pages.length }} 页，未读取 {{ person.campus.failed }} 页</summary>
                      <a v-for="page in person.campus.pages" :key="page.url" :href="safeExternalUrl(page.url)" target="_blank" rel="noopener noreferrer" class="block text-accent">{{ page.kind }} · {{ page.title }} ↗</a>
                    </details>
                  </div>
                </div>
              </article>
            </details>
          </template>
        </section>
        <p v-if="result.analysis && result.relatedTests?.some(test => !result?.analysis?.sources?.some(source => source.url === test.source.url))"
          class="mt-2 rounded bg-amber-50 px-3 py-2 text-amber-900 dark:bg-amber-950 dark:text-amber-100">
          {{ result.analysis.sources ? '上次送入模型的材料未覆盖下方全部实验。' : '旧记录未保存送入模型的材料清单，无法确认是否覆盖下方实验。' }}
          重新调用模型可按当前资料逐项分析。
        </p>
        <details v-if="result.analysis?.sources?.length" class="mt-2">
          <summary class="cursor-pointer">查看上次送入模型的材料（{{ result.analysis.sources.length }}）</summary>
          <ol class="mt-1 max-h-52 list-decimal overflow-auto pl-6">
            <li v-for="source in result.analysis.sources" :key="source.url">
              <span v-if="source.online" class="text-xs">联网 · </span>
              <a v-if="/^https?:\/\//i.test(source.url)" :href="source.url" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ source.title }} ↗</a>
              <span v-else>{{ source.title }}</span>
              <p v-for="author in source.byline" :key="author" class="text-xs">原始署名线索 {{ author }}</p>
            </li>
          </ol>
        </details>
        <ul v-if="result.analysis" class="mt-3 grid gap-1 sm:grid-cols-2">
          <li v-for="item in result.indicators" :key="item.id" class="flex justify-between gap-2 rounded bg-stone-100 px-3 py-2 dark:bg-stone-800" :title="item.label">
            <span>{{ item.label.split(/[：:]/)[0] }}</span>
            <span class="shrink-0 text-xs self-center">{{ indicatorStatus(item.id) }}</span>
          </li>
        </ul>
        <details v-if="result.analysis?.matches.length" class="mt-2">
          <summary class="cursor-pointer font-medium">查看公开结果、方法参考与原文</summary>
          <ul class="mt-2 space-y-2">
            <li v-for="match in result.analysis.matches" :key="match.indicator + match.source.url" class="border-t border-stone-200 pt-2 dark:border-stone-700">
              <p class="font-medium">{{ result.indicators.find(indicator => indicator.id === match.indicator)?.label }}</p>
              <p class="text-xs text-stone-600 dark:text-stone-400">{{ indicatorStatus(match.indicator, [match]) }} · {{ match.excerptKind === 'review' ? '核对记录摘录' : '公开材料摘录' }}</p>
              <p>{{ match.relevance }}</p>
              <blockquote class="text-stone-600 dark:text-stone-400">{{ match.quote }}</blockquote>
              <JudgmentSources :sources="[match.source]" />
              <p v-if="!match.subjects.length" class="text-xs">尚未核实国内合作主体归属。</p>
            </li>
          </ul>
        </details>
      </div>
      <section v-for="test in result.relatedTests" :key="test.id + test.source.url" class="rounded border-l-4 border-teal-600 bg-teal-50 p-3 text-sm dark:bg-teal-950">
        <h4 class="font-semibold">已核实的相关实验 · 供测试设计参考</h4>
        <button type="button" class="my-1 text-accent hover:underline" @click="openSubject(test.id)">{{ test.subject }}</button>
        <p>{{ test.result }}</p>
        <p class="mb-1 text-stone-600 dark:text-stone-300">{{ test.boundary }}</p>
        <JudgmentSources :sources="[test.source]" />
      </section>
      <div v-if="result.analysis" class="grid gap-2 sm:grid-cols-3">
        <div v-for="group in groups" :key="group.id" class="rounded border border-stone-200 p-3 dark:border-stone-700">
          <strong>{{ group.name }} · {{ group.teams.length }}</strong>
          <p class="mt-1 text-xs">{{ group.hint }}</p>
          <button v-for="team in group.teams" :key="team.id" type="button" class="mt-2 block text-left text-sm text-accent hover:underline" @click="openSubject(team.id)">{{ team.name }}</button>
        </div>
      </div>
      <p class="text-sm leading-6">找到 {{ result.peers.length }} 个有 A/B 级任务相关依据的国内对象。
        <template v-if="result.owners.length">
          承担队伍阶段 {{ result.owners.map(row => row.name + ' ' + stage(row)).join('、') }}。
          <template v-for="owner in result.owners.filter(row => row.level)" :key="owner.id">
            与{{ owner.name }}同级或更高的队伍 {{ comparablePeers(owner) }}。
          </template>
        </template>
        <template v-else>承担队伍待确认。</template>
        <template v-if="!result.analysis">国内主体公开资料 {{ result.coverage }} 条，结果可能不全。依据核对截至 {{ result.reviewedOn }}。</template>
      </p>
      <p class="text-xs">主专题 {{ topicName(scope.topic) }}<span v-if="!result.config">（待确认）</span>。阶段按公开成果或注明的内部材料确定。</p>

      <form v-if="editing" class="space-y-3 rounded border p-3 text-sm dark:border-stone-700" @submit.prevent="save('scope')">
        <fieldset class="space-y-2">
          <legend class="font-semibold">当前承担队伍</legend>
          <label class="block">
            搜索队伍名称
            <input ref="ownerSearch" v-model="ownerQuery" type="search" class="judgment-field block w-full"
              placeholder="输入团队、院系或机构名称">
          </label>
          <p class="text-xs text-stone-600 dark:text-stone-400">
            {{ selectedOwnerNames.length ? '已选 ' + selectedOwnerNames.length + ' 支：' + selectedOwnerNames.join('、') : '可勾选多支队伍。' }}
          </p>
          <div class="max-h-48 overflow-y-auto rounded border border-stone-200 p-2 dark:border-stone-700">
            <p v-if="!ownerOptions.length" class="text-stone-500">未找到队伍。</p>
            <label v-for="row in ownerOptions" :key="row.id" class="flex cursor-pointer items-start gap-2 rounded px-2 py-1.5 hover:bg-stone-100 dark:hover:bg-stone-800">
              <input v-model="scope.owners" type="checkbox" :value="row.id"
                :disabled="scope.owners.length >= 20 && !scope.owners.includes(row.id)" class="mt-1">
              <span>{{ row.name }}</span>
            </label>
          </div>
        </fieldset>
        <template v-if="!ownersOnly">
          <label class="block">任务名称<input v-model="scope.title" maxlength="160" class="judgment-field block w-full" @input="suggestions = undefined"></label>
          <label class="block">任务目标<textarea v-model="scope.goal" rows="3" maxlength="1200" class="judgment-field block w-full" @input="suggestions = undefined" /></label>
          <button type="button" class="judgment-button" :disabled="suggesting || !(scope.title.trim() || scope.goal.trim())" @click="recommend">推荐技术专题</button>
          <div v-if="suggestions" aria-label="推荐技术专题" class="space-y-2">
            <p v-if="!suggestions.length">现有资料不足以推荐专题，可手动选择。</p>
            <div v-for="topic in suggestions" :key="topic.id">
              <button type="button" class="text-accent hover:underline" @click="scope.topic = topic.id">选用 {{ topic.name }}</button>
              <span class="ml-2 text-xs">{{ topic.terms.join('、') }} · {{ topic.materials }} 条库内资料</span>
            </div>
          </div>
          <label>主专题 <select v-model="scope.topic" class="judgment-field">
            <option v-for="id in topicOptions" :key="id" :value="id">{{ topicName(id) }}</option>
          </select></label>
          <fieldset>
            <legend class="font-medium">选取 3–5 项任务指标</legend>
            <label v-for="row in allIndicators" :key="row.id" class="mt-1 block"><input v-model="scope.indicators" type="checkbox" :value="row.id"> {{ row.label }}</label>
          </fieldset>
        </template>
        <div class="flex flex-wrap items-center gap-3">
          <button type="submit" class="judgment-button" :disabled="busy || scopeIndicatorCount < 3 || scopeIndicatorCount > 5">
            {{ ownersOnly ? '保存承担队伍' : '保存研判范围' }}
          </button>
          <button type="button" class="text-accent hover:underline" :disabled="busy" @click="editing = false">取消</button>
        </div>
      </form>

      <form v-if="adding" class="grid gap-3 rounded border p-3 text-sm dark:border-stone-700 sm:grid-cols-2" @submit.prevent="save('work')">
        <label>主体<select v-model="form.subjectId" class="judgment-field block w-full">
          <option value="">新建团队</option>
          <option v-for="row in subjects" :key="row.id" :value="row.id">{{ row.name }}</option>
        </select></label>
        <template v-if="!form.subjectId">
          <label>队伍名称<input v-model="form.name" required maxlength="160" class="judgment-field block w-full"></label>
          <label>所在城市<input v-model="form.city" required maxlength="40" class="judgment-field block w-full"></label>
          <label>所属单位<input v-model="form.affiliation" maxlength="160" class="judgment-field block w-full"></label>
          <label>单位类型<select v-model="form.unitType" class="judgment-field block w-full"><option value="">待核实</option>
            <option v-for="(label, id) in unitTypes" :key="id" :value="id">{{ label }}</option></select></label>
        </template>
        <label>成果专题<select v-model="form.topic" class="judgment-field block w-full">
          <option v-for="id in topicOptions" :key="id" :value="id">{{ topicName(id) }}</option></select></label>
        <label>成果或材料名称<input v-model="form.title" required maxlength="280" class="judgment-field block w-full"></label>
        <label>依据链接<input v-model="form.url" type="url" required maxlength="2000" class="judgment-field block w-full"></label>
        <label>成果日期<input v-model="form.date" type="date" required class="judgment-field block w-full"></label>
        <label>依据等级<select v-model="form.grade" class="judgment-field block w-full">
          <option value="A">A · 可独立核验的一手依据</option><option value="B">B · 有明确范围的一手材料</option>
          <option value="C">C · 间接报道</option><option value="D">D · 待核实线索</option>
          <option v-if="result.owners.some(row => row.id === form.subjectId)" value="internal">内部材料</option>
        </select></label>
        <label>阶段<select v-model.number="form.level" class="judgment-field block w-full">
          <option v-for="(label, id) in result.stages" :key="id" :value="Number(id)">{{ label }}</option></select></label>
        <label>关系<select v-model="form.relation" class="judgment-field block w-full">
          <option v-for="(label, id) in result.relations" :key="id" :value="id">{{ label }}</option></select></label>
        <label>技术路线<input v-model="form.route" required maxlength="200" class="judgment-field block w-full"></label>
        <label>可借力点或成果说明<input v-model="form.reason" required maxlength="400" class="judgment-field block w-full"></label>
        <label>证据边界<input v-model="form.boundary" maxlength="400" class="judgment-field block w-full"></label>
        <label>可核实的科学能力<select v-model="form.science" class="judgment-field block w-full">
          <option value="">未登记</option><option value="publication">高水平论文或成果</option>
          <option value="national-project">国家级项目</option><option value="award">重要奖项</option>
        </select></label>
        <label>实质 AI 合作形式<select v-model="form.cooperation" class="judgment-field block w-full"
          @change="form.cooperation || (form.partnerId = '')">
          <option value="">未登记</option><option value="paper">联合发表论文</option><option value="project">联合承担项目</option>
          <option value="platform">共建平台</option><option value="deployment">产品或系统落地</option>
        </select></label>
        <label v-if="form.cooperation">合作对象<select v-model="form.partnerId" required class="judgment-field block w-full">
          <option value="">请选择已建档主体</option>
          <option v-for="row in subjects.filter(row => row.id !== form.subjectId)" :key="row.id" :value="row.id">{{ row.name }}</option>
        </select></label>
        <label v-for="(label, id) in evaluationLabels" :key="id">{{ label }}
          <input v-model="form.evaluation[id]" required maxlength="300" class="judgment-field block w-full">
        </label>
        <fieldset class="space-y-2 sm:col-span-2">
          <legend class="font-medium">公开指标值和已核实的优势／缺口</legend>
          <div v-for="row in allIndicators" :key="row.id" class="flex flex-wrap items-center gap-2">
            <label class="min-w-0 flex-1">{{ row.label }}<input v-model="form.values[row.id].value" maxlength="300" class="judgment-field block w-full"></label>
            <label><span class="sr-only">{{ row.label }}判断</span><select v-model="form.values[row.id].status" class="judgment-field">
              <option>已公开</option><option v-if="taskId.startsWith('local-')">已核实同口径</option><option>优势</option><option>缺口</option></select></label>
          </div>
        </fieldset>
        <button type="submit" class="judgment-button justify-self-start" :disabled="busy">登记成果依据</button>
      </form>

      <div v-if="comparedIndicators.length" class="overflow-x-auto">
        <table class="w-full border-collapse text-left text-sm">
          <caption class="mb-2 text-left font-semibold">任务指标对照</caption>
          <thead><tr class="border-b dark:border-stone-700"><th scope="col" class="p-2">指标</th>
            <th v-for="team in columns" :key="team.id" scope="col" class="min-w-36 p-2 align-top">
              <button class="text-accent hover:underline" type="button" @click="openSubject(team.id)">{{ team.name }}</button>
              <small v-if="result.owners.some(row => row.id === team.id)" class="block font-normal">承担队伍</small>
            </th></tr></thead>
          <tbody>
            <tr v-for="indicator in comparedIndicators" :key="indicator.id" class="border-b dark:border-stone-700">
              <th scope="row" class="min-w-32 p-2 align-top">{{ indicator.label }}</th>
              <td v-for="team in columns" :key="team.id" class="p-2 align-top">
                <p v-if="!team.matrix[indicator.id].length" class="text-stone-500 dark:text-stone-400">暂无指标依据</p>
                <div v-for="(cell, index) in team.matrix[indicator.id]" :key="index" class="mb-2">
                  <p class="font-medium">{{ cell.status === '同口径未达标' && result.owners.some(row => row.id === team.id) ? '缺口 · 同口径未达标' : cell.status }}</p><p>{{ cell.value }}</p>
                  <blockquote v-if="cell.quote" class="text-stone-600 dark:text-stone-400">{{ cell.quote }}</blockquote>
                  <JudgmentSources :sources="[cell.evidence]" />
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!comparedIndicators.length" class="rounded bg-stone-100 px-3 py-2 text-sm dark:bg-stone-800">
        {{ columns.length ? '所选队伍暂无可列入指标对照的依据。可查看下方成果。' : '暂无可默认列入对照的队伍。可查看下方成果并手动勾选。' }}
      </p>
      <p v-if="columns.length && missingIndicators.length" class="text-sm">
        所选队伍暂无指标依据：{{ missingIndicators.map(row => row.label).join('、') }}。
      </p>
      <p v-if="columns.length && selectedMetrics.length && !comparableMetrics.length" class="text-sm">
        所选队伍暂无同口径量化结果。标注为「不可直接比较」的数据可用于参考测试方案。
      </p>
      <p v-if="result.peers.length" class="text-xs">勾选最多 5 支对照队伍。当前 {{ selected.length }} 支。</p>
      <button v-if="columns.length" type="button" class="judgment-button" :disabled="exporting" @click="exportComparison">
        {{ exporting ? '正在生成 PDF…' : '导出所选对照 PDF' }}
      </button>
      <details v-if="result.owners.length" class="text-sm">
        <summary class="cursor-pointer font-medium">承担队伍成果与阶段依据</summary>
        <div v-for="team in result.owners" :key="team.id" class="mt-2"><strong>{{ team.name }} · {{ stage(team) }}</strong>
          <JudgmentSources :sources="teamEvidence(team)" />
          <JudgmentSources v-if="team.works.some(work => work.evidenceOnly)" :sources="team.works
            .filter(work => work.evidenceOnly && work.url).map(work => ({ title: work.title, url: work.url!, grade: work.grade }))" />
          <p v-if="!team.works.length">暂无对应成果。</p>
        </div>
      </details>
      <section v-for="group in groups.filter(g => g.teams.length)" :key="group.id" class="space-y-2">
        <h4 class="font-semibold">{{ group.name }}</h4>
        <article v-for="team in group.teams" :key="team.id"
          class="rounded border border-stone-200 p-3 text-sm dark:border-stone-700">
          <p v-if="team.tier" class="mb-2 text-xs">{{ stage(team) }} · {{ team.tierReason }}</p>
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h5 class="font-semibold"><button type="button" class="text-accent hover:underline" @click="openSubject(team.id)">{{ team.name }}</button>
              <span class="ml-2 text-xs font-normal">{{ collaborationLabels[team.scope] }}</span>
              <span v-if="team.unit" class="ml-2 text-xs font-normal">{{ team.unit }}</span>
            </h5>
            <div class="flex flex-wrap items-center gap-2 text-xs">
              <span class="text-stone-600 dark:text-stone-400">{{ coveredCount(team) ? coveredCount(team) + ' 项有指标依据' : '暂无指标依据' }}</span>
              <label><input v-model="selected" type="checkbox" :value="team.id" @change="manualSelection = true"
                :disabled="selected.length >= 5 && !selected.includes(team.id)"> 纳入对照</label>
            </div>
          </div>
          <div v-for="work in team.works" :key="work.id" class="mt-2 border-t border-stone-200 pt-2 dark:border-stone-700">
            <RouterLink v-if="!work.evidenceOnly" :to="workLink(work)" class="font-medium text-accent hover:underline">{{ work.title }}</RouterLink>
            <RouterLink v-else-if="work.materialId && work.materialLinks?.some(link => link.id === work.materialId && link.kind === 'paper')"
              :to="{ name:'discover-detail', params:{ id:work.materialId } }"
              class="font-medium text-accent hover:underline">{{ work.title }}</RouterLink>
            <a v-else :href="safeExternalUrl(work.url || '')" target="_blank" rel="noopener noreferrer"
              class="font-medium text-accent hover:underline">{{ work.title }}</a>
            <span class="ml-2 text-xs">{{ work.stage }} · {{ gradeLabel(work.grade) }}</span>
            <p v-if="team.scope === 'person' && work.role" class="mt-1">{{ work.role }}</p>
            <p v-if="work.relation || work.route" class="mt-1">{{ result.relations[work.relation || ''] }}<template v-if="work.route"> · {{ work.route }}</template></p>
            <p class="mt-1"><strong>{{ work.evidenceOnly ? '成果说明' : '可借力点' }}</strong> {{ work.reason }}</p>
            <p v-if="work.boundary" class="mt-1">{{ work.boundary }}</p>
            <dl class="mt-2 grid gap-1 sm:grid-cols-3">
              <div v-for="(value, key) in work.evaluation" :key="key"><dt class="font-medium">{{ evaluationLabels[key] }}</dt><dd>{{ value }}</dd></div>
            </dl>
            <BenchmarkConditions v-if="work.benchmarks?.length" :benchmarks="work.benchmarks" />
            <JudgmentSources v-if="work.url" class="mt-2" :sources="[{ title: work.sourceLabel || work.title, url: work.url, grade: work.grade }]" />
          </div>
        </article>
      </section>
      <details v-if="result.leads.length" class="text-sm">
        <summary class="cursor-pointer font-medium">待核实线索（{{ result.leads.length }}）</summary>
        <div v-for="lead in result.leads" :key="lead.id" class="mt-2">
          <button type="button" class="font-semibold text-accent hover:underline" @click="openSubject(lead.id)">{{ lead.name }}</button>
          <JudgmentSources :sources="lead.sources" />
        </div>
      </details>
    </template>
  </section>
</template>
