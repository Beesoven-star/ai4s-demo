<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import PeerComparison from '../components/PeerComparison.vue'
import { findSubject, openSubject, refreshSubjects, subjectCatalog, subjectKindLabels, type SubjectKind } from '../research-subjects'
import { judgment, type TopicRecommendation } from '../ic-judgment'
import type { Origin } from '../planning'

interface Comparison {
  id: string
  label: string
  status: string
  detail: string
}

interface Work {
  id: string
  title: string
  topic: string
  year: number
  stage: string
  role: string
  reason: string
  boundary: string
  url: string
  sourceLabel: string
  supports: string[]
  comparisons?: Comparison[]
}

interface Candidate {
  id: string
  name: string
  kind: SubjectKind
  evidence: Work[]
}

interface MatchResult {
  task: {
    planning?: Origin
    title: string
    question: string
    topic: string
    relatedTopics: string[]
    criteria: { id: string; label: string }[]
    metrics: { label: string }[]
  }
  topics: Record<string, string>
  searchedTopics: string[]
  groups: { direct: Candidate[]; complementary: Candidate[] }
  candidateCount: number
}

const route = useRoute()
const router = useRouter()
const taskOptions = ref([{ id: 'rtl', title: 'RTL 验证' }, { id: 'hbm', title: 'HBM 近存计算' }])
const formalTopics = ref<Record<string, string>>({})
const draft = reactive({ title: '', goal: '', topic: '', owners: [] as string[], criteria: '' })
const draftError = ref('')
const draftBusy = ref(false)
const drafting = ref(false)
const deleting = ref(false)
const deleteError = ref('')
const recommendations = ref<TopicRecommendation[]>([])
const owners = computed(() => subjectCatalog.value.filter(row => !['person', 'parent'].includes(row.collaborationScope ?? '')))
const localTask = computed(() => String(route.params.taskId).startsWith('local-'))
const activeTask = computed(() => taskOptions.value.find(task => task.id === route.params.taskId))

function switchTask(event: Event) {
  const taskId = (event.target as HTMLSelectElement).value
  if (taskId) router.push({ name: 'task-matching', params: { taskId } })
}

watch(() => route.query.compareTopic, key => { drafting.value = !!key }, { immediate: true })

async function loadTaskOptions() {
  const data = await judgment<{ tasks: { id: string; title: string }[]; topics: Record<string, string> }>('/tasks')
  formalTopics.value = data.topics
  taskOptions.value = data.tasks
}
onMounted(async () => {
  try { await loadTaskOptions() }
  catch (cause) { draftError.value = (cause as Error).message }
})
watch([formalTopics, () => route.query.compareTopic], ([topics, id]) => {
  if (typeof id === 'string' && topics[id] && !draft.title && !draft.goal) draft.topic = id
})

async function submitDraft(create: boolean) {
  draftBusy.value = true
  draftError.value = ''
  try {
    if (!create) {
      const data = await judgment<{ topics: TopicRecommendation[] }>('/recommend-topics', 'POST',
        { title: draft.title, goal: draft.goal, capabilities: draft.criteria.trim().slice(0, 800) })
      recommendations.value = data.topics
      if (!data.topics.length) draftError.value = '现有资料不足以推荐，可手动选择正式专题。'
      return
    }
    const entry = await judgment<{ id: string }>('/tasks', 'POST',
      { ...draft, criteria: draft.criteria.split('\n').map(value => value.trim()).filter(Boolean) })
    await loadTaskOptions()
    Object.assign(draft, { title: '', goal: '', topic: '', owners: [], criteria: '' })
    recommendations.value = []
    drafting.value = false
    await router.push({ name: 'task-matching', params: { taskId: entry.id } })
  } catch (cause) { draftError.value = (cause as Error).message }
  finally { draftBusy.value = false }
}

async function deleteCurrentTask() {
  const task = activeTask.value
  if (!localTask.value || !task || deleting.value) return
  if (!window.confirm(`删除「${task.title}」？该任务的指标设置、分析结果和单独登记的任务依据会一并删除，操作不可撤销。`)) return
  deleting.value = true
  deleteError.value = ''
  try {
    await judgment('/tasks/' + encodeURIComponent(task.id), 'DELETE')
    taskOptions.value = taskOptions.value.filter(option => option.id !== task.id)
    if (route.params.taskId === task.id) {
      await router.replace({ name: 'task-matching', params: { taskId: 'rtl' } })
    }
  } catch (cause) {
    deleteError.value = (cause as Error).message
  } finally {
    deleting.value = false
  }
}

watch(() => route.params.taskId, () => { deleteError.value = '' })

const related = ref(true)
const result = ref<MatchResult | null>(null)
const loading = ref(false)
const error = ref('')
const cardError = ref('')
const openingCard = ref(false)
const retry = ref(0)
const groups = [
  { id: 'direct', name: '直接相关' },
  { id: 'complementary', name: '可补充能力' },
] as const
const criteria = computed(() => new Map(result.value?.task.criteria.map(row => [row.id, row.label]) || []))

function applyTaskText(title: string, goal: string) {
  if (!result.value) return
  if (title.trim()) result.value.task.title = title
  if (title.trim() && activeTask.value) activeTask.value.title = title
  if (goal.trim()) result.value.task.question = goal
}

watch([() => route.params.taskId, related, retry], async ([taskId, includeRelated], prior, onCleanup) => {
  const request = new AbortController()
  onCleanup(() => request.abort())
  loading.value = true
  cardError.value = ''
  if (prior && prior[0] !== taskId) result.value = null
  error.value = ''
  try {
    if (IS_STATIC) {
      const { publicData } = await import('../api/public-judgment')
      const entry = (await publicData()).comparisons[String(taskId)]
      if (!entry?.task) throw new Error('请选择公开示例任务。')
      if (!request.signal.aborted) result.value = { task: entry.task, topics: entry.formalTopics,
        searchedTopics: [], groups: { direct: [], complementary: [] }, candidateCount: entry.peers.length }
      return
    }
    const response = await fetch(
      '/api/task-matching/' + encodeURIComponent(String(taskId)) + '?include_related=' + includeRelated,
      { signal: request.signal },
    )
    if (!response.ok) throw new Error('暂时无法读取试点任务')
    const data = await response.json()
    if (!request.signal.aborted) result.value = data
  } catch (cause) {
    if (!request.signal.aborted) {
      error.value = cause instanceof Error ? cause.message : '暂时无法读取试点任务'
      result.value = null
    }
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}, { immediate: true })

function missing(candidate: Candidate) {
  const found = new Set(candidate.evidence.flatMap(work => work.supports))
  return [...criteria.value].filter(([id]) => !found.has(id)).map(([, label]) => label)
}

async function showCard(candidate: Candidate) {
  if (openingCard.value) return
  cardError.value = ''
  const page = route.fullPath
  if (findSubject(candidate.id)) {
    openSubject(candidate.id)
    return
  }
  openingCard.value = true
  try {
    await refreshSubjects()
    if (route.fullPath !== page) return
    if (!findSubject(candidate.id)) throw new Error('A03 暂未读取到这张能力卡')
    openSubject(candidate.id)
  } catch (cause) {
    if (route.fullPath === page) cardError.value = cause instanceof Error ? cause.message : '暂时无法打开能力卡'
  } finally {
    openingCard.value = false
  }
}
</script>

<template>
  <div class="min-w-0 space-y-5 [overflow-wrap:anywhere]">
    <header class="border-b border-stone-200 pb-4 dark:border-stone-700">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="font-serif text-3xl font-bold">任务匹配</h2>
        <div class="flex min-w-0 max-w-full items-center gap-4 text-sm">
          <select class="judgment-field mt-0 min-w-0 max-w-[22rem] truncate" aria-label="切换任务" :value="route.params.taskId" @change="switchTask">
            <option v-for="task in taskOptions" :key="task.id" :value="task.id">{{ task.title }}</option>
          </select>
          <button v-if="!IS_STATIC" type="button" class="shrink-0 font-medium text-accent hover:underline" :aria-expanded="drafting"
            @click="drafting = !drafting; refreshSubjects().catch(() => undefined)">{{ drafting ? '收起' : '新建任务' }}</button>
        </div>
      </div>
      <div v-if="!IS_STATIC && drafting" class="mt-4 rounded-lg border border-stone-200 bg-white p-4 text-sm dark:border-stone-700 dark:bg-stone-900">
        <RouterLink to="/planning" class="inline-block text-accent hover:underline">从热点研判拟定任务 →</RouterLink>
        <p v-if="route.query.compareTopic" class="mt-2">该方向暂无对应任务。填写目标和 3–5 项指标后即可对照，系统不会自动指定承担队伍。</p>
        <form class="mt-3 grid gap-3" @submit.prevent="submitDraft(true)">
          <label>任务名称<input v-model="draft.title" required maxlength="160" class="judgment-field block w-full"></label>
          <label>任务目标<textarea v-model="draft.goal" required rows="3" maxlength="1200" class="judgment-field block w-full" /></label>
          <button type="button" class="judgment-button justify-self-start" :disabled="draftBusy || !draft.goal.trim()"
            @click="submitDraft(false)">推荐技术专题</button>
          <div v-if="recommendations.length" class="flex flex-wrap gap-3">
            <div v-for="topic in recommendations" :key="topic.id" class="space-y-1">
              <button type="button" @click="draft.topic = topic.id" :aria-pressed="draft.topic === topic.id"
                class="text-accent hover:underline">{{ topic.name }}（{{ topic.materials }} 条资料）</button>
              <p v-if="topic.terms.length" class="text-xs text-stone-600 dark:text-stone-300">{{ topic.terms.join('、') }}</p>
            </div>
          </div>
          <label>确认主专题<select v-model="draft.topic" required class="judgment-field block">
            <option value="" disabled>请选择</option><option v-for="(name, id) in formalTopics" :key="id" :value="id">{{ name }}</option>
          </select></label>
          <label>当前承担队伍（可多选）<select v-model="draft.owners" multiple size="4" class="judgment-field block w-full">
            <option v-for="team in owners" :key="team.id" :value="team.id">{{ team.name }}</option>
          </select></label>
          <label>核对指标（3–5 项，每行一项）<textarea v-model="draft.criteria" required rows="4" maxlength="805" class="judgment-field block w-full" /></label>
          <p v-if="draftError" role="alert">{{ draftError }}</p>
          <p class="text-sm leading-6 text-stone-600 dark:text-stone-400">创建后用公开技术词查论文，核实后补入库。任务名称、目标、指标和公开成果会发给已配置的模型匹配队伍，消耗 API 额度。</p>
          <button type="submit" class="judgment-button justify-self-start" :disabled="draftBusy">创建并匹配队伍</button>
        </form>
      </div>
    </header>

    <p v-if="error" role="alert" class="text-sm">{{ error }} <button type="button" class="text-accent underline" @click="retry += 1">重试</button></p>
    <p v-else-if="loading" role="status" class="text-sm">正在匹配任务与成果…</p>
    <template v-if="result">
      <section :key="String(route.params.taskId)" class="space-y-2">
        <h3 class="font-serif text-xl font-bold leading-relaxed">{{ result.task.title }}</h3>
        <p class="text-sm leading-6 text-stone-600 dark:text-stone-300">{{ result.task.question.split('\n')[0] }}</p>
        <details class="text-sm leading-6">
          <summary class="cursor-pointer font-medium">{{ result.task.planning ? '任务目标、指标与建项依据' : '任务目标与指标' }}</summary>
          <p v-if="result.task.question.includes('\n')" class="mt-3 whitespace-pre-line">{{ result.task.question.split('\n').slice(1).join('\n') }}</p>
          <ul class="my-3 list-disc space-y-1 pl-5 text-sm">
            <li v-for="criterion in result.task.criteria" :key="criterion.id">{{ criterion.label }}</li>
            <li v-for="metric in result.task.metrics" :key="metric.label">{{ metric.label }}</li>
          </ul>
        <details v-if="result.task.planning" class="my-3 rounded border border-stone-200 p-3 text-sm leading-6 dark:border-stone-700">
          <summary class="cursor-pointer font-medium text-accent">建项依据 · {{ result.task.planning.focus }} · {{ result.task.planning.date }}</summary>
          <template v-if="result.task.planning.lead?.startsWith('insight-')">
            <p class="mt-2">{{ result.task.planning.status }} · {{ result.task.planning.model }} 辅助研判</p>
            <p>{{ result.task.planning.basis }}</p>
            <p>验证假设　{{ result.task.planning.hypothesis }}</p>
            <p>对照方案　{{ result.task.planning.baseline }}</p>
            <ol class="my-2 list-decimal pl-5"><li v-for="step in result.task.planning.steps" :key="step">{{ step }}</li></ol>
          </template>
          <p v-else class="mt-2">{{ result.task.planning.status }} · {{ result.task.planning.from }} 至 {{ result.task.planning.date }} 有 {{ result.task.planning.events }} 组事件<span v-if="result.task.planning.media">，覆盖 {{ result.task.planning.media }} 家媒体</span>。前期 {{ result.task.planning.previous }} 组。</p>
            <p v-if="result.task.planning.trend">同期全库由 {{ result.task.planning.priorTotal }} 组变为 {{ result.task.planning.total }} 组。全库口径 · {{ result.task.planning.trend }}，共同媒体口径 · {{ result.task.planning.commonTrend }}。</p>
            <p v-if="result.task.planning.boundary">依据的局限　{{ result.task.planning.boundary }}</p>
          <p>{{ result.task.planning.rationale }}</p>
          <p v-for="gap in result.task.planning.gaps" :key="gap">{{ gap }}</p>
          <p>{{ result.task.planning.stop }}</p>
          <ul class="mt-2 list-disc pl-5">
            <li v-for="source in [...result.task.planning.news,...result.task.planning.papers,...result.task.planning.resources]" :key="source.url">
              <a :href="safeExternalUrl(source.url)" target="_blank" rel="noreferrer" class="text-accent hover:underline">{{ source.title }}</a>
            </li>
          </ul>
          <RouterLink class="mt-2 inline-block text-accent hover:underline" :to="{ name:'planning', query:{
            topic: result.task.planning.lead?.startsWith('insight-') ? undefined : result.task.planning.topic,
            days:result.task.planning.days } }">回看最新研判 →</RouterLink>
        </details>
        <div v-if="localTask && activeTask" class="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <button type="button" class="text-red-700 hover:underline dark:text-red-400" :disabled="deleting" @click="deleteCurrentTask">
            {{ deleting ? '正在删除…' : '删除当前任务' }}
          </button>
          <p v-if="deleteError" role="alert">{{ deleteError }}</p>
        </div>
        </details>
      </section>

      <section v-if="!IS_STATIC && !localTask" aria-label="召回范围" class="space-y-2 text-sm">
        <div v-if="result.task.relatedTopics.length" class="flex flex-wrap gap-2">
          <button type="button" :aria-pressed="!related" class="rounded-md border border-stone-300 px-3 py-1.5 dark:border-stone-700"
            :class="!related ? 'border-accent font-medium text-accent' : ''" @click="related = false">只搜主专题</button>
          <button type="button" :aria-pressed="related" class="rounded-md border border-stone-300 px-3 py-1.5 dark:border-stone-700"
            :class="related ? 'border-accent font-medium text-accent' : ''" @click="related = true">扩展到相关专题</button>
        </div>
        <p class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>检索专题</span>
          <RouterLink v-for="topicId in result.searchedTopics" :key="topicId"
            :to="{ name: 'ic-technology-topic', params: { topicId } }" class="text-accent hover:underline">
            {{ result.topics[topicId] }}
          </RouterLink>
        </p>
        <p v-if="cardError" role="alert" class="text-red-700 dark:text-red-400">{{ cardError }}</p>
      </section>

      <PeerComparison :key="String(route.params.taskId)" :task-id="String(route.params.taskId)" :related="related" @scope-saved="applyTaskText" />

      <details v-if="!IS_STATIC && !localTask" class="space-y-4"><summary class="cursor-pointer text-sm font-medium">查看原试点的候选人与成果（{{ result.candidateCount }} 个）</summary>
      <section v-for="group in groups" :key="group.id" :aria-label="group.name">
        <h3 class="mb-3 font-serif text-xl font-bold">{{ group.name }}</h3>
        <p v-if="!result.groups[group.id].length" class="text-sm text-stone-600 dark:text-stone-300">当前范围内未找到候选。</p>
        <div v-else class="space-y-3">
          <article v-for="candidate in result.groups[group.id]" :key="candidate.id"
            class="rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-700 dark:bg-stone-900 sm:p-5">
            <header class="flex flex-wrap items-center justify-between gap-2">
              <h4 class="font-semibold">
                <button type="button" class="text-accent hover:underline" @click="showCard(candidate)">{{ candidate.name }}</button> <span class="ml-1 text-xs font-normal text-stone-600 dark:text-stone-300">{{ subjectKindLabels[candidate.kind] }}</span>
              </h4>
              <button type="button" :disabled="openingCard" class="text-sm text-accent hover:underline disabled:opacity-60" @click="showCard(candidate)">查看能力卡</button>
            </header>
            <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700" aria-label="匹配成果与原始证据">
              <li v-for="work in candidate.evidence" :key="work.id" class="space-y-2 py-3 text-sm">
                <p class="font-medium">{{ work.title }}</p>
                <p class="text-xs text-stone-600 dark:text-stone-300">
                  {{ work.year }} · {{ work.stage }} · {{ result.topics[work.topic] }}{{ work.topic === result.task.topic ? '' : '（跨专题）' }}
                </p>
                <p>{{ work.role }}</p>
                <p class="leading-6"><strong>推荐依据</strong>　{{ work.reason }}</p>
                <p class="leading-6"><strong>支持要求</strong>　{{ work.supports.map(id => criteria.get(id)).filter(Boolean).join('、') }}</p>
                <p class="leading-6 text-stone-600 dark:text-stone-300">{{ work.boundary }}</p>
                <ul v-if="work.comparisons?.length" class="space-y-1 rounded-md bg-stone-50 p-3 dark:bg-stone-800" aria-label="任务指标可比性">
                  <li v-for="comparison in work.comparisons" :key="comparison.id">
                    <strong>{{ comparison.label }} · {{ comparison.status }}</strong>
                    <span class="ml-2 text-stone-600 dark:text-stone-300">{{ comparison.detail }}</span>
                  </li>
                </ul>
                <a v-if="safeExternalUrl(work.url)" :href="safeExternalUrl(work.url)" target="_blank" rel="noopener noreferrer"
                  class="inline-block text-accent hover:underline">原始证据 · {{ work.sourceLabel }} ↗</a>
              </li>
            </ul>
            <p v-if="missing(candidate).length" class="mt-2 text-xs text-stone-600 dark:text-stone-300">本次证据尚待核对：{{ missing(candidate).join('、') }}</p>
          </article>
        </div>
      </section>
      </details>
    </template>
  </div>
</template>
