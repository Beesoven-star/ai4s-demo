<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import BenchmarkConditions from './BenchmarkConditions.vue'
import JudgmentSources from './JudgmentSources.vue'
import IndicatorAdvice from './IndicatorAdvice.vue'
import TeamRecommendations from './TeamRecommendations.vue'
import StageChecks from './StageChecks.vue'
import SubjectName from './SubjectName.vue'
import { collaborationLabels, subjectCatalog, openSubject, refreshSubjects, subjectTopics } from '../research-subjects'
import { downloadJudgmentPdf, evidenceMarkdown, evaluationLabels, gradeLabel, judgment, markdown, unitTypes,
  type Comparison, type Team, type TeamReport, type TopicRecommendation, type Work } from '../ic-judgment'

const props = defineProps<{ taskId: string; related: boolean }>()
const emit = defineEmits<{ scopeSaved: [title: string, goal: string]; workSaved: [] }>()
const route = useRoute()
const result = ref<Comparison>()
const report = ref<TeamReport>()
const matching = ref(false)
const matchError = ref('')
const matchRevision = ref(0)
const advanced = ref<HTMLDetailsElement>()
const editor = ref<HTMLFormElement>()
const ownerRank = computed(() => new Map([
  ...report.value?.groups.priority ?? [], ...report.value?.groups.potential ?? [],
].map((row, index) => [row.id, index])))
const ownerBadge = computed(() => new Map(Object.values(report.value?.groups ?? {}).flat().map(row =>
  [row.id, row.group === 'priority' ? '优先攻关' : row.group === 'potential' ? '潜在攻关' : '技术参考'])))

watch([() => props.taskId, matchRevision], async ([id], _prior, cleanup) => {
  if (IS_STATIC) return
  const request = new AbortController()
  cleanup(() => request.abort())
  report.value = undefined
  matchError.value = ''
  matching.value = true
  try {
    const next = await judgment<TeamReport>('/comparison/' + encodeURIComponent(id) + '/recommendations',
      'POST', undefined, request.signal)
    if (request.signal.aborted) return
    report.value = next
    const known = new Set(subjectCatalog.value.map(subject => subject.id))
    if (next.search?.works?.some(work => work.id && !known.has(work.id))) {
      try {
        await refreshSubjects()
        if (!request.signal.aborted) update.value++
      } catch {
        if (!request.signal.aborted) notice.value = '队伍建议已生成，新增能力卡暂未载入。刷新后可查看。'
      }
    }
  } catch (cause) {
    if (!request.signal.aborted) matchError.value = (cause as Error).message
  } finally {
    if (!request.signal.aborted) matching.value = false
  }
}, { immediate: true })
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
    .sort((a, b) => (ownerRank.value.get(a.id) ?? ownerRank.value.size) - (ownerRank.value.get(b.id) ?? ownerRank.value.size))
})
const selectedOwnerNames = computed(() => owningSubjects.value.filter(subject => scope.owners.includes(subject.id)).map(subject => subject.name))
const scopeIndicatorCount = computed(() => ownersOnly.value ? result.value?.indicators.length ?? 0 : scope.indicators.length)
const topicOptions = computed(() => {
  const options = Object.keys(result.value?.formalTopics ?? {})
  const lead = result.value?.task.topic
  if (lead?.startsWith('insight-')) options.unshift(lead)
  return options
})
const allIndicators = computed(() => [...result.value?.task.criteria ?? [], ...result.value?.task.metrics ?? []])
const columns = computed(() => {
  const data = result.value
  if (!data) return []
  const peers = new Map(data.peers.map(team => [team.id, team]))
  return [...data.owners, ...selected.value.flatMap(id => peers.get(id) ?? [])]
})
const comparedIndicators = computed(() => result.value?.indicators ?? [])
const hasValues = computed(() => columns.value.some(team => coveredCount(team) > 0))
const peerTeams = computed(() => result.value?.peers.filter(t => t.scope !== 'person') || [])
const researchers = computed(() => result.value?.peers.filter(t => t.scope === 'person') || [])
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
  return [...new Set(peerTeams.value.map(row => row.level))].sort((a,b) => b-a)
    .map(level => ({ id: String(level),
      name: level ? '第 ' + level + ' 级 ' + data.stages[level] : '有公开成果，任务阶段待核实',
      teams: peerTeams.value.filter(row => row.level === level) }))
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
      const desired = route.query.subject
      const focus = typeof route.query.indicator === 'string' ? route.query.indicator : ''
      const pool = data.peers.filter(row => row.scope !== 'person')
      selected.value = [...new Set([
        ...pool.filter(t => t.id === desired || (focus && t.matrix[focus]?.length)),
        ...pool.filter(t => coveredCount(t) > 0), ...pool,
      ].map(t => t.id))].slice(0, 5)
    }
    suggestions.value = undefined
    if (!editing.value) Object.assign(scope, savedScope(data))
    if (changingTask) {
      await nextTick()
      if (advanced.value) advanced.value.open = IS_STATIC || Boolean(route.query.indicator || route.query.subject || route.query.addTeam)
    }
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

watch([() => route.query.addTeam, () => result.value?.task.id], async ([name, task]) => {
  if (IS_STATIC || !task || typeof name !== 'string' || !name.trim()) return
  if (adding.value && (form.name || form.title || form.subjectId)) {
    notice.value = '请先处理正在填写的成果。已保留原有内容。'
    return
  }
  startWork()
  form.name = name.trim().slice(0, 160)
  notice.value = '已带入待补充的名称。请先核对任务和专题，登记公开依据后才会入库。'
  await nextTick()
  document.getElementById('peer-comparison')?.scrollIntoView({ block: 'start' })
})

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
  await nextTick()
  editor.value?.scrollIntoView({ block: 'nearest' })
  if (onlyOwners) ownerSearch.value?.focus({ preventScroll: true })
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
    if (props.taskId === id) {
      update.value++
      if (verifyOnly || online.value) matchRevision.value++
    }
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
  if (advanced.value) advanced.value.open = true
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
    if (id === props.taskId) {
      update.value++
      if (kind === 'work' || !ownersOnly.value) matchRevision.value++
    }
  } catch (cause) {
    if (id === props.taskId) error.value = (cause as Error).message
  } finally { busy.value = false }
}

function topicName(id: string) {
  if (id.startsWith('insight-')) return '单独跟踪'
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

function forIndicator(id: string) {
  return peerTeams.value.filter(team => team.matrix[id]?.length)
}
async function compareIndicator(id: string) {
  manualSelection = true
  selected.value = forIndicator(id).slice(0, 5).map(team => team.id)
  await nextTick()
  document.getElementById('indicator-' + id)?.scrollIntoView({ block: 'center' })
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
  const table: string[] = []
  const matrixRow = (values:string[]) => '| ' + values.join(' | ') + ' |'
  for (let offset=0; offset<columns.value.length; offset+=6) {
    const chunk = columns.value.slice(offset, offset + 6)
    table.push('', matrixRow(['任务指标', ...chunk.map(team =>
      (data.owners.some(o => o.id === team.id) ? '承担 · ' : '') + markdown(team.name))]),
      matrixRow(['---', ...chunk.map(() => '---')]),
      ...data.indicators.map(item => matrixRow([markdown(item.label), ...chunk.map(team => {
        const cells = team.matrix[item.id]
        if (!cells.length) return '未见公开'
        const decision = data.decisions?.find(row => row.id === item.id)?.owners.find(o => o.id === team.id)
        const basis = cells.find(cell => cell.evidence.grade !== 'internal')
        if (!basis) return '未见公开 · 有内部材料'
        const summary = decision?.conflict ? '需复核' : decision?.label || basis.status
        return evidenceMarkdown({...basis.evidence, title:summary})
      })])), '')
  }
  const lines = ['# ' + markdown(data.task.title) + ' · 同向队伍', '',
    '> 依据核对至 ' + data.reviewedOn + ' · ' + data.coverage + ' 条国内公开依据 · 已选 ' + selected.value.length + ' 支对照队伍', '',
    markdown(data.task.question), '',
    '未见公开的项目仍需补充材料。点击表内链接可核对原始依据，具体数值和适用条件见后文。',
    ...table,
    ...(selectedMetrics.value.length && !comparableMetrics.value.length ? ['所选队伍暂无同口径量化结果。'] : []),
    ...(data.decisions?.length ? ['', '## 逐项建议', ...data.decisions.flatMap(item => [
      '', '### ' + markdown(item.label), markdown(item.action) + '。' + markdown(item.question), '',
      ...item.offers.filter(offer => selected.value.includes(offer.id)).map(offer =>
        '- ' + markdown(offer.name) + ' · ' + (offer.limited ? '仅供参考 · ' : '') + markdown(offer.hint) + ' ' +
        evidenceMarkdown({...offer.source, title:'依据'})),
    ])] : []),
    ...columns.value.flatMap(row => ['', '## ' + markdown(row.name) + ' · ' + stage(row),
      '> ' + (data.owners.some(o => o.id === row.id) ? '承担队伍' : '对照队伍') + (row.unit ? ' · ' + markdown(row.unit) : ''),
      ...row.stageEvidence.map(s => evidenceMarkdown({...s, title:'阶段依据'})),
      ...(row.tierReason ? [markdown(row.tierReason)] : []), '',
      ...comparedIndicators.value.flatMap(({ id, label }) => row.matrix[id].map(cell =>
        '- ' + markdown(label) + ' · ' + markdown(cell.status) + '　' + markdown(cell.value)
        + (cell.quote ? ' 原文 ' + markdown(cell.quote) : '') + ' ' + evidenceMarkdown({...cell.evidence, title:'出处'}))),
      ...row.works.flatMap(work => work.url ? [
        '', '### ' + evidenceMarkdown({ title: work.title, url: work.url, grade: work.grade }),
        [data.relations[work.relation || ''], work.route].filter(Boolean).map(value => markdown(value!)).join(' · '),
        markdown(work.boundary || work.reason), ...Object.entries(work.evaluation).map(([key, text]) => evaluationLabels[key] + '　' + markdown(text)),
      ] : [])])]
  exporting.value = true
  try {
    await downloadJudgmentPdf(data.task.title + ' - 同向队伍', lines.join('\n'), 'comparison')
  } catch {
    error.value = '对照 PDF 下载失败，请重试。'
  } finally {
    exporting.value = false
  }
}

function addIndicator(key: string) {
  startWork()
  nextTick(() => document.getElementById('work-value-' + key)?.focus())
}

function teamEvidence(team: Team) {
  return team.stageEvidence.filter((source, index, rows) => rows.findIndex(row => row.url === source.url) === index)
}
</script>

<template>
  <section id="peer-comparison" class="space-y-4 rounded-lg border border-stone-200 p-4 dark:border-stone-700 sm:p-5" aria-labelledby="peer-title">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="peer-title" class="font-serif text-xl font-bold">{{ IS_STATIC ? '同向队伍' : '队伍建议' }}</h3>
      <div v-if="result" class="flex flex-wrap items-center gap-3 text-sm">
        <button type="button" class="judgment-button" @click="editScope(true)">
          {{ result.owners.length ? '更改承担队伍' : '选定承担队伍' }}
        </button>
        <RouterLink v-if="result.owners.length && route.name !== 'in-progress-tasks'"
          :to="{name:'in-progress-tasks', query:{task:taskId}}" class="text-accent hover:underline">查看在研任务</RouterLink>
      </div>
    </div>
    <p v-if="pending" role="status" class="text-sm">正在读取队伍对照…</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}
      <button v-if="!result" type="button" class="underline" @click="update++">重试</button>
    </p>
    <p v-if="notice" role="status" class="text-sm">{{ notice }}</p>
    <template v-if="result">
      <div v-if="!IS_STATIC && result.owners.length" class="text-sm">已选承担队伍　{{ result.owners.map(t => t.name).join('、') }}</div>
      <form v-if="editing" ref="editor" class="space-y-3 rounded border p-3 text-sm dark:border-stone-700" @submit.prevent="save('scope')">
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
              <span>{{ row.name }} <span v-if="ownerBadge.has(row.id)" class="ml-1 text-xs text-teal-700 dark:text-teal-300">{{ ownerBadge.get(row.id) }}</span></span>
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
        <p v-if="!ownersOnly && !IS_STATIC" class="leading-6 text-stone-600 dark:text-stone-400">更改任务范围后，会用公开技术词查论文，再将任务名称、目标、指标和公开成果发给已配置的模型重新匹配。</p>
        <div class="flex flex-wrap items-center gap-3">
          <button type="submit" class="judgment-button" :disabled="busy || scopeIndicatorCount < 3 || scopeIndicatorCount > 5">
            {{ ownersOnly ? '保存承担队伍' : '保存研判范围' }}
          </button>
          <button type="button" class="text-accent hover:underline" :disabled="busy" @click="editing = false">取消</button>
        </div>
      </form>
      <template v-if="!IS_STATIC">
        <p v-if="matching" role="status" class="py-3 text-sm leading-6">正在检索论文和项目，核对哪些队伍做过相关实验。首次匹配需要一些时间，离开页面后仍会继续。</p>
        <p v-else-if="matchError" role="alert" class="py-3 text-sm leading-6">
          队伍建议暂不可用。{{ matchError }}
          <button class="ml-2 text-accent hover:underline" @click="matchRevision++">重试</button>
        </p>
        <TeamRecommendations v-else-if="report" :report="report" :owners="result.owners.map(t => t.id)" />
      </template>
      <details ref="advanced" class="space-y-4 border-t border-stone-200 pt-3 dark:border-stone-700">
        <summary class="cursor-pointer text-sm font-medium">逐项核对成果与任务设置</summary>
        <div class="flex flex-wrap gap-4 text-sm">
          <button type="button" class="text-accent hover:underline" v-if="!IS_STATIC" @click="editScope(false)">设置专题和指标</button>
          <button type="button" class="text-accent hover:underline" v-if="!IS_STATIC" @click="adding ? adding = false : startWork()">{{ adding ? '收起登记' : '补充队伍或成果' }}</button>
          <RouterLink :to="{name:'visit-screening', query:{task:taskId}}" class="text-accent hover:underline">按此任务找合作对象</RouterLink>
        </div>
      <p v-if="report" class="text-sm leading-6 text-stone-600 dark:text-stone-400">
        这里仅对照已登记或核实的指标结果。上方建议的试验分工不会计为已完成的实验。
      </p>
      <IndicatorAdvice v-if="result.decisions?.length" :data="result" :report="report" @compare="compareIndicator" @add="addIndicator" />
      <details v-if="taskId.startsWith('local-')" class="rounded border border-stone-200 p-3 text-sm dark:border-stone-700">
        <summary class="mb-2 cursor-pointer font-medium">检索补充材料与查看原文核对记录</summary>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <p v-if="analyzing" role="status">{{ online ? '正在检索公开论文并核对指标…' : '正在逐项核对本库材料与任务指标…' }}</p>
          <p v-else-if="result.analysis">
            上次分析了 {{ result.analysis.materials }} 条材料，找到 {{ reportedResults }} 条相关结果和
            {{ result.analysis.matches.length - reportedResults }} 条方法参考。
            <span v-if="result.analysis.excluded">另排除 {{ result.analysis.excluded }} 条原文与指标不符的引用。</span>
          </p>
          <p v-else>需要核对具体测量值时，可另行查找原文和实验条件。</p>
          <button v-if="!analyzing && !verifying" class="text-accent hover:underline" type="button" @click="analyze(Boolean(result.analysis))">{{ result.analysis ? '重新核对指标原文' : '用模型核对指标原文' }}</button>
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
              <p v-for="author in source.byline" :key="author" class="text-xs">原始署名线索
                <SubjectName :name="author" :context="'task:' + taskId + ':' + source.url.slice(0,200)" kind="person" /></p>
            </li>
          </ol>
        </details>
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
      </details>
      <section v-for="test in result.relatedTests" :key="test.id + test.source.url" class="rounded border-l-4 border-teal-600 bg-teal-50 p-3 text-sm dark:bg-teal-950">
        <h4 class="font-semibold">已核实的相关实验 · 供测试设计参考</h4>
        <button type="button" class="my-1 text-accent hover:underline" @click="openSubject(test.id)">{{ test.subject }}</button>
        <p>{{ test.result }}</p>
        <p class="mb-1 text-stone-600 dark:text-stone-300">{{ test.boundary }}</p>
        <JudgmentSources :sources="[test.source]" />
      </section>
      <p v-if="!result.decisions?.length" class="text-sm leading-6">
        公开资料 {{ result.coverage }} 条，找到 {{ peerTeams.length }} 支国内对照队伍。依据核对至 {{ result.reviewedOn }}，结果可能不全。
        {{ result.owners.length ? '承担队伍为' + result.owners.map(t => t.name + ' · ' + stage(t)).join('、') : '承担队伍待确认。' }}
      </p>
      <p class="text-xs">主专题 {{ topicName(scope.topic) }}<span v-if="!result.config">（待确认）</span>。阶段按公开成果或注明的内部材料确定。</p>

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
            <label class="min-w-0 flex-1">{{ row.label }}<input :id="'work-value-' + row.id" v-model="form.values[row.id].value" maxlength="300" class="judgment-field block w-full"></label>
            <label><span class="sr-only">{{ row.label }}判断</span><select v-model="form.values[row.id].status" class="judgment-field">
              <option>已公开</option><option v-if="taskId.startsWith('local-')">已核实同口径</option><option>优势</option><option>缺口</option></select></label>
          </div>
        </fieldset>
        <button type="submit" class="judgment-button justify-self-start" :disabled="busy">登记成果依据</button>
      </form>

      <div v-if="hasValues" class="max-h-[65vh] overflow-auto rounded border border-stone-200 dark:border-stone-700" tabindex="0" aria-label="滚动查看任务指标对照">
        <table class="w-full border-collapse text-left text-sm">
          <caption class="sticky left-0 w-fit p-2 text-left font-semibold">任务指标对照 · 可横向滚动</caption>
          <thead class="sticky top-0 z-10 bg-stone-100 dark:bg-stone-800"><tr class="border-b dark:border-stone-700"><th scope="col" class="sticky left-0 bg-stone-100 p-2 dark:bg-stone-800">指标</th>
            <th v-for="team in columns" :key="team.id" scope="col" class="min-w-48 p-2 align-top">
              <button class="text-accent hover:underline" type="button" @click="openSubject(team.id)">{{ team.name }}</button>
              <small v-if="result.owners.some(row => row.id === team.id)" class="block font-normal">承担队伍</small>
            </th></tr></thead>
          <tbody>
            <tr :id="'indicator-' + indicator.id" v-for="indicator in comparedIndicators" :key="indicator.id" class="border-b dark:border-stone-700">
              <th scope="row" class="sticky left-0 min-w-24 max-w-36 bg-stone-50 p-2 align-top dark:bg-stone-900 sm:min-w-36">{{ indicator.label }}</th>
              <td v-for="team in columns" :key="team.id" class="p-2 align-top">
                <p v-if="!team.matrix[indicator.id].some(c => c.evidence.grade !== 'internal')" class="text-stone-500 dark:text-stone-400">未见公开</p>
                <div v-for="(cell, index) in team.matrix[indicator.id]" :key="index" class="mb-2">
                  <p class="font-medium"><span v-if="cell.evidence.grade === 'internal'">内部材料 · </span>{{ cell.status === '同口径未达标' && result.owners.some(row => row.id === team.id) ? '缺口 · 同口径未达标' : cell.status }}</p>
                  <p class="break-words">{{ cell.value }}</p>
                  <a :href="safeExternalUrl(cell.evidence.url)" :title="cell.evidence.title" target="_blank" rel="noopener noreferrer" class="text-xs text-accent hover:underline">{{ gradeLabel(cell.evidence.grade) }}依据 ↗</a>
                  <details v-if="cell.quote"><summary class="cursor-pointer">查看原文</summary><blockquote class="text-stone-600 dark:text-stone-400">{{ cell.quote }}</blockquote></details>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else-if="columns.length" class="text-sm text-stone-600 dark:text-stone-400">所选队伍暂无可逐项比较的实验记录。核实数据后会在这里显示对照表。</p>
      <p v-else class="rounded bg-stone-100 px-3 py-2 text-sm dark:bg-stone-800">
        暂无已选队伍。可在下方勾选有依据的队伍，或补充漏掉的团队。
      </p>
      <p v-if="columns.length && selectedMetrics.length && !comparableMetrics.length" class="text-sm">
        所选队伍暂无同口径量化结果。标注为「不可直接比较」的数据可用于参考测试方案。
      </p>
      <p v-if="peerTeams.length" class="text-xs">可在下方勾选最多 5 支对照队伍，已选 {{ selected.length }} 支。按成果阶段分组，组内不排名。</p>
      <button v-if="columns.length" type="button" class="judgment-button" :disabled="exporting" @click="exportComparison">
        {{ exporting ? '正在生成 PDF…' : '导出所选对照 PDF' }}
      </button>
      <StageChecks v-if="!IS_STATIC" :data="result" :related="related" @saved="update++" />
      <details v-if="result.owners.length" class="text-sm">
        <summary class="cursor-pointer font-medium">承担队伍成果与阶段依据</summary>
        <div v-for="team in result.owners" :key="team.id" class="mt-2"><button type="button" class="font-medium text-accent hover:underline" @click="openSubject(team.id)">{{ team.name }}</button> · {{ stage(team) }}
          <JudgmentSources :sources="teamEvidence(team)" />
          <div v-for="work in team.works" :key="work.id" class="my-2">
            <RouterLink v-if="work.grade !== 'internal' && !work.evidenceOnly" class="text-accent hover:underline" :to="workLink(work)">{{ work.title }}</RouterLink>
            <span v-else>{{ work.title }}</span> · {{ gradeLabel(work.grade) }}
            <p>{{ work.route }}　{{ work.reason }}</p>
            <p v-for="(description, key) in work.evaluation" :key="key">{{ evaluationLabels[key] }}　{{ description }}</p>
          </div>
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
          <p v-if="team.works[0]" class="mt-1">{{ result.relations[team.works[0].relation || ''] }}　{{ team.works[0].evaluation?.enablement || team.works[0].reason }}</p>
          <details class="mt-2">
            <summary class="cursor-pointer text-accent">技术路线、代表成果与评价（{{ team.works.length }}）</summary>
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
          </details>
        </article>
      </section>
      <details v-if="researchers.length" class="text-sm">
        <summary class="cursor-pointer font-medium">相关人员与个人成果（{{ researchers.length }} 位，单独列出）</summary>
        <div v-for="person in researchers" :key="person.id" class="mt-2">
          <button type="button" class="text-accent hover:underline" @click="openSubject(person.id)">{{ person.name }}</button>
          {{ person.unit }} · {{ stage(person) }}
          <JudgmentSources :sources="person.stageEvidence" />
        </div>
      </details>
      <details v-if="result.leads.length" class="text-sm">
        <summary class="cursor-pointer font-medium">待核实线索（{{ result.leads.length }}）</summary>
        <div v-for="lead in result.leads" :key="lead.id" class="mt-2">
          <button type="button" class="font-semibold text-accent hover:underline" @click="openSubject(lead.id)">{{ lead.name }}</button>
          <JudgmentSources :sources="lead.sources" />
        </div>
      </details>
      </details>
    </template>
  </section>
</template>
