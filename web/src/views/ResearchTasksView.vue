<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

type Goal = 'survey' | 'reproduce'
interface Scope {
  title: string; question: string; goal: Goal; deliverable: string; constraints: string
  topics: string[]; context: string[]; exclude: string[]
}
interface Material {
  id: string; kind: 'paper' | 'news'; title: string; source: string; url: string | null
  basis: 'title' | 'abstract' | 'brief' | 'summary'; excerpt: string; reason: string; step: string
  status: 'accepted' | 'pending'; manual?: number; collected_date: string
}
interface Step { id: string; title: string; action: string; done_when: string; done: boolean; notes: string }
interface Direction { key: string; label: string; scope: Scope; examples: Material[]; distinction?: string }
interface GoalOption { id: Goal; label: string; deliverable: string }
interface Clarification {
  directions: Direction[]; goal: Goal | null; goals: GoalOption[]
  question?: string; goal_question?: string | null; warning?: string | null; model_used?: boolean
}
interface TaskRow { id: string; scope: Scope; paused: boolean; checked_at: string; pending: number }
interface Preview {
  scope: Scope; route: Step[]; sample: Material[]; counts: { accepted: number; pending: number }
  model_used?: boolean; preview_id?: string; warning?: string
  expanded_topics?: string[]
  reviews?: { id: string; title: string; status: 'accepted' | 'pending' | 'excluded'; reason: string }[]
}
interface Task extends Omit<TaskRow, 'pending'> {
  materials: Material[]; route: { version: number; steps: Step[] }
  suggestions: { item_id: string; step: string; title: string; text: string }[]
  versions: { version: number; label: string; created_at: string; steps: Step[] }[]
  activity: { id: number; created_at: string; message: string }[]
}
type Form = Omit<Scope, 'topics' | 'context' | 'exclude'> & { topics: string; context: string; exclude: string }

const route = useRoute()
const router = useRouter()
const example = '我想跟一下 AI 芯片的先进封装，看看有没有我们能做的方向。'
const goalLabels: Record<Goal, string> = { survey: '方法调研', reproduce: '复现对比' }
const basisLabels: Record<Material['basis'], string> = { title: '仅题录', abstract: '库内摘要', brief: '报道简介', summary: '资料概述' }
const description = ref('')
const useModel = ref(false)
const clarification = ref<Clarification | null>(null)
const selectedDirection = ref('')
const selectedGoal = ref<Goal | null>(null)
const followUpAnswer = ref('')
const form = ref<Form | null>(null)
const preview = ref<Preview | null>(null)
const tasks = ref<TaskRow[]>([])
const task = ref<Task | null>(null)
const routeDraft = ref<Step[] | null>(null)
const busy = ref(false)
const error = ref('')
const loading = ref(true)
const editingScope = ref(false)
const replaceRoute = ref(false)
const showAll = ref(false)
let poll: ReturnType<typeof setInterval> | undefined

const activeForm = computed(() => form.value && {
  ...form.value,
  topics: terms(form.value.topics), context: terms(form.value.context), exclude: terms(form.value.exclude),
})
const canPreview = computed(() => Boolean(activeForm.value?.title.trim() && activeForm.value.question.trim()
  && activeForm.value.deliverable.trim() && activeForm.value.topics.length && activeForm.value.constraints.length <= 400))
const previewCurrent = computed(() => preview.value && JSON.stringify(preview.value.scope) === JSON.stringify(activeForm.value))
const pending = computed(() => task.value?.materials.filter(item => item.status === 'pending') ?? [])
const accepted = computed(() => task.value?.materials.filter(item => item.status === 'accepted') ?? [])
const nextStep = computed(() => task.value?.route.steps.find(step => !step.done))
const showGoal = computed(() => clarification.value && selectedDirection.value && !form.value)

function terms(value: string) {
  return [...new Set(value.split(/[、,，;；\n]+/).map(term => term.trim().toLowerCase()).filter(Boolean))]
}

function fromScope(scope: Scope): Form {
  return { ...scope, topics: scope.topics.join('，'), context: scope.context.join('，'), exclude: scope.exclude.join('，') }
}

function dateTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value))
}

async function api<T>(path = '', method = 'GET', data?: unknown): Promise<T> {
  const response = await fetch(`/api/research-tasks${path}`, { method, cache: 'no-store',
    headers: data === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: data === undefined ? undefined : JSON.stringify(data),
  })
  const result = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : '操作未完成，请检查输入或重试。')
  return result as T
}

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (failure) { error.value = failure instanceof Error ? failure.message : '操作未完成，请重试。' }
  finally { busy.value = false }
}

async function loadList() {
  tasks.value = (await api<{ tasks: TaskRow[] }>()).tasks
}

function clearDraft() {
  clarification.value = null
  selectedDirection.value = ''
  selectedGoal.value = null
  followUpAnswer.value = ''
  form.value = null
  preview.value = null
}

async function openTask(id: string) {
  await run(async () => {
    const result = await api<Task>(`/${id}`)
    editingScope.value = false
    routeDraft.value = null
    showAll.value = false
    task.value = result
    clearDraft()
    await router.replace({ query: { task: id } })
    window.scrollTo({ top: 0 })
  })
}

async function startNew() {
  task.value = null
  editingScope.value = false
  routeDraft.value = null
  description.value = ''
  useModel.value = false
  error.value = ''
  clearDraft()
  await router.replace({ query: {} })
  window.scrollTo({ top: 0 })
}

function inspectDescription() {
  return run(async () => {
    clearDraft()
    const result = await api<Clarification>('/clarify', 'POST', { description: description.value, use_model: useModel.value })
    clarification.value = result
    if (!result.directions.length) chooseDirection('custom')
  })
}

function chooseDirection(key: string) {
  selectedDirection.value = key
  selectedGoal.value = null
  followUpAnswer.value = ''
  form.value = null
  preview.value = null
  if (key === 'custom' || (clarification.value?.goal && !clarification.value.goal_question)) chooseGoal(clarification.value?.goal ?? 'survey')
}

function chooseGoal(goal: Goal) {
  selectedGoal.value = goal
  const selected = clarification.value?.directions.find(direction => direction.key === selectedDirection.value)
  const fallback = clarification.value?.goals.find(option => option.id === goal)?.deliverable ?? ''
  const base = selected?.scope ?? { title: description.value.slice(0, 32), question: description.value.slice(0, 500),
    goal, deliverable: fallback, constraints: '', topics: [], context: [], exclude: [] }
  const constraints = [base.constraints.trim(), followUpAnswer.value.trim()].filter(Boolean).join('\n')
  form.value = fromScope({ ...base, goal, constraints,
    deliverable: selected?.key.startsWith('model-') && base.goal === goal ? base.deliverable : fallback })
  preview.value = null
}

function requestPreview() {
  return run(async () => {
    if (!activeForm.value) return
    const result = await api<Preview>(useModel.value ? '/model-preview' : '/preview', 'POST', activeForm.value)
    form.value = fromScope(result.scope)
    preview.value = result
  })
}

function saveTask() {
  return run(async () => {
    if (!previewCurrent.value || !activeForm.value) return
    const result = await api<Task>('', 'POST', { description: description.value, scope: activeForm.value, preview_id: preview.value?.preview_id })
    task.value = result
    description.value = ''
    clearDraft()
    await router.replace({ query: { task: result.id } })
    await loadList()
    window.scrollTo({ top: 0 })
  })
}

function beginScopeEdit() {
  if (!task.value) return
  form.value = fromScope(task.value.scope)
  replaceRoute.value = false
  editingScope.value = true
}

async function updateTask(suffix: string, method: 'PATCH' | 'POST', body?: unknown) {
  const id = task.value?.id
  if (!id) return false
  let saved = false
  await run(async () => {
    task.value = await api<Task>(`/${id}${suffix}`, method, body)
    saved = true
    await loadList()
  })
  return saved
}

async function saveScope() {
  if (await updateTask('/scope', 'PATCH', { scope: activeForm.value, replace_route: replaceRoute.value })) {
    editingScope.value = false
    form.value = null
  }
}

async function saveRoute() {
  if (await updateTask('/route', 'PATCH', { version: task.value?.route.version, steps: routeDraft.value })) routeDraft.value = null
}

onMounted(async () => {
  await run(loadList)
  loading.value = false
  if (typeof route.query.task === 'string') await openTask(route.query.task)
  poll = setInterval(async () => {
    const current = task.value
    if (!current || busy.value || routeDraft.value || editingScope.value || current.paused) return
    try {
      const updated = await api<Task>(`/${current.id}`)
      if (task.value === current && !busy.value && !routeDraft.value && !editingScope.value) {
        task.value = updated
        tasks.value = tasks.value.map(row => row.id === updated.id ? { ...row, checked_at: updated.checked_at,
          pending: updated.materials.filter(item => item.status === 'pending').length } : row)
      }
    } catch { /* Manual checks display request errors. */ }
  }, 15000)
})
onUnmounted(() => clearInterval(poll))
</script>

<template>
  <div class="task-workspace mx-auto max-w-[1440px] px-4 py-7 sm:px-7 sm:py-10">
    <header class="mb-7 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 class="font-serif text-3xl font-bold tracking-tight sm:text-4xl">在研任务</h1>
        <p class="muted mt-2 text-sm">从研究问题出发，把库内文献和产业动态接到研究路线。</p>
      </div>
      <button v-if="task" type="button" class="primary" :disabled="busy" @click="startNew">新建任务</button>
    </header>

    <div class="grid items-start gap-5 xl:grid-cols-[218px_minmax(0,1fr)]">
      <aside class="panel p-3 xl:sticky xl:top-5" aria-label="任务列表">
        <div class="mb-2 flex items-center justify-between gap-2 px-2">
          <h2 class="text-sm font-semibold">我的任务</h2><span class="muted text-xs">{{ tasks.length }}</span>
        </div>
        <p v-if="loading || !tasks.length" class="muted px-2 pb-2 text-sm">{{ loading ? '正在读取…' : '确认后的任务会显示在这里。' }}</p>
        <div v-else class="flex flex-wrap gap-1.5 xl:block xl:space-y-1.5">
          <button v-for="row in tasks" :key="row.id" type="button" class="task-link" :class="{ selected: task?.id === row.id }"
            :aria-pressed="task?.id === row.id" :disabled="busy" @click="openTask(row.id)">
            <span class="block break-words font-medium">{{ row.scope.title }}</span>
            <span class="muted mt-1 block text-xs">{{ row.paused ? '已暂停' : '跟踪中' }} · {{ row.pending }} 条待确认</span>
          </button>
        </div>
      </aside>

      <div class="min-w-0 space-y-5">
        <p v-if="error" role="alert" class="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">{{ error }}</p>

        <section v-if="!task" class="panel p-5 sm:p-7" aria-labelledby="new-task-heading">
          <div class="mb-4 flex flex-wrap items-start justify-between gap-3">
            <div>
              <h2 id="new-task-heading" class="section-title">你现在想研究什么？</h2>
              <p class="muted mt-2 text-sm">可以用模型和库内资料澄清问题，也可以直接填写任务范围。</p>
            </div>
            <button v-if="!clarification" class="secondary" type="button" :disabled="busy" @click="description = example">填入示例描述</button>
          </div>
          <form v-if="!clarification" class="space-y-3" @submit.prevent="inspectDescription()">
            <label class="sr-only" for="task-description">任务描述</label>
            <textarea id="task-description" v-model="description" rows="3" maxlength="2000"
              placeholder="例如，想跟一下 AI 芯片的先进封装，看看有没有我们能做的方向。" />
            <div class="flex flex-wrap items-center justify-between gap-3">
              <label class="muted inline-flex items-center gap-2 text-sm">
                <input v-model="useModel" type="checkbox" /> 启用模型辅助澄清、筛选和路线草拟
              </label>
              <button class="primary" :disabled="busy || description.trim().length < 3">{{ busy ? '正在查找资料并澄清…' : useModel ? '查资料并生成澄清问题' : '直接填写范围' }}</button>
            </div>
            <p v-if="useModel" class="muted text-xs">澄清时发送任务描述与最多 12 条库内公开资料片段。预览时发送确认后的范围与最多 22 条候选片段。接收方是工作台已配置的模型服务。</p>
          </form>
          <div v-else class="flex items-start justify-between gap-4 rounded-lg bg-stone-100 px-4 py-3 dark:bg-stone-900">
            <p class="text-sm leading-relaxed">{{ description }}</p>
            <button type="button" class="text-action shrink-0" :disabled="busy" @click="clearDraft">修改描述</button>
          </div>
        </section>

        <section v-if="!task && clarification && (clarification.directions.length || clarification.warning)" class="panel p-5 sm:p-7" aria-labelledby="direction-heading">
          <p v-if="clarification.model_used" class="muted mb-2 text-xs">模型提出的问题 · 样例来自本地库</p>
          <h2 id="direction-heading" class="section-title">{{ clarification.question || (clarification.directions.length > 1 ? '哪个方向更接近你想做的事？' : '确认研究方向') }}</h2>
          <p v-if="clarification.warning" class="muted mt-2 text-sm" role="status">{{ clarification.warning }}</p>
          <div v-if="clarification.directions.length" class="mt-4 grid gap-3 lg:grid-cols-2">
            <article v-for="direction in clarification.directions" :key="direction.key" class="choice" :class="{ selected: direction.key === selectedDirection }">
              <h3 class="font-semibold">{{ direction.label }}</h3>
              <p class="muted mt-2 text-sm">{{ direction.scope.question }}</p>
              <p v-if="direction.distinction" class="muted mt-1 text-xs">{{ direction.distinction }}</p>
              <ul v-if="direction.examples.length" class="mt-3 space-y-2 border-t border-stone-200 pt-3 text-sm dark:border-stone-700">
                <li v-for="item in direction.examples" :key="item.id" class="flex items-start gap-2">
                  <span class="material-type">{{ item.kind === 'paper' ? '论文' : '动态' }}</span>
                  <div class="min-w-0">
                    <RouterLink class="source-link" :to="`/discover/item/${item.id}`" target="_blank">{{ item.title }}</RouterLink>
                    <p v-if="item.excerpt" class="muted mt-1 line-clamp-2 text-xs" :title="item.excerpt">{{ item.excerpt }}</p>
                  </div>
                </li>
              </ul>
              <p v-else class="muted mt-3 text-xs">库内暂缺有代表性的样例。</p>
              <button type="button" class="secondary mt-4" :aria-pressed="direction.key === selectedDirection" :disabled="busy" @click="chooseDirection(direction.key)">
                {{ direction.key === selectedDirection ? '已选方向' : '选择此方向' }}
              </button>
            </article>
          </div>
          <button v-if="clarification.directions.length" type="button" class="text-action mt-4" :disabled="busy" @click="chooseDirection('custom')">自己填写范围</button>
        </section>

        <section v-if="!task && showGoal" class="panel p-5 sm:p-7" aria-labelledby="goal-heading">
          <h2 id="goal-heading" class="section-title">{{ clarification?.goal_question || '这一期希望做出什么？' }}</h2>
          <label v-if="clarification?.goal_question" class="mt-3">补充回答（选填）<textarea v-model="followUpAnswer" rows="2" maxlength="400" /></label>
          <p class="muted mt-2 text-sm">选择交付目标后，可以继续编辑任务范围。</p>
          <div class="mt-4 grid gap-3 sm:grid-cols-2">
            <button v-for="goal in clarification?.goals" :key="goal.id" type="button" class="choice text-left" :aria-pressed="selectedGoal === goal.id" @click="chooseGoal(goal.id)">
              <strong class="block text-sm">{{ goal.label }}</strong><span class="muted mt-1 block text-sm">{{ goal.deliverable }}</span>
            </button>
          </div>
        </section>

        <section v-if="task" class="panel border-l-4 border-l-orange-600 p-5 sm:p-7" aria-labelledby="task-title">
          <div class="flex flex-wrap items-start justify-between gap-3">
            <div class="min-w-0">
              <div class="mb-2 flex flex-wrap gap-2 text-xs"><span class="badge">{{ task.paused ? '已暂停' : '跟踪中' }}</span><span class="badge neutral">{{ goalLabels[task.scope.goal] }}</span></div>
              <h2 id="task-title" class="break-words font-serif text-2xl font-bold sm:text-3xl">{{ task.scope.title }}</h2>
              <p class="mt-2 text-sm leading-relaxed">{{ task.scope.question }}</p>
            </div>
            <div class="flex flex-wrap gap-2">
              <button class="secondary" type="button" :disabled="busy || editingScope || Boolean(routeDraft)" @click="beginScopeEdit">编辑范围</button>
              <button class="secondary" type="button" :disabled="busy || task.paused" @click="updateTask('/check', 'POST')">立即检查</button>
              <button class="text-action" type="button" :disabled="busy" @click="updateTask('/tracking', 'PATCH', { paused: !task.paused })">{{ task.paused ? '恢复跟踪' : '暂停跟踪' }}</button>
            </div>
          </div>
          <dl class="mt-5 grid gap-3 rounded-lg bg-stone-100 p-4 text-sm dark:bg-stone-900 sm:grid-cols-2">
            <div><dt class="muted text-xs">本期交付</dt><dd class="mt-1">{{ task.scope.deliverable }}</dd></div>
            <div><dt class="muted text-xs">当前下一步</dt><dd class="mt-1 font-medium">{{ nextStep?.title ?? '路线已完成' }}</dd></div>
            <div v-if="task.scope.constraints"><dt class="muted text-xs">资源与时间限制</dt><dd class="mt-1 whitespace-pre-wrap">{{ task.scope.constraints }}</dd></div>
            <div><dt class="muted text-xs">最近检查</dt><dd class="mt-1">{{ dateTime(task.checked_at) }}</dd></div>
          </dl>
        </section>

        <section v-if="form && (!task || editingScope)" class="panel p-5 sm:p-7" aria-labelledby="scope-heading">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h2 id="scope-heading" class="section-title">{{ editingScope ? '编辑任务范围' : '确认任务范围' }}</h2>
            <button v-if="!editingScope && !clarification?.goal" class="text-action" type="button" @click="form = null; preview = null">重选交付目标</button>
          </div>
          <form class="mt-4 space-y-4" @submit.prevent="editingScope ? saveScope() : requestPreview()">
            <div class="grid gap-3 sm:grid-cols-2">
              <label>任务名称<input v-model="form.title" required maxlength="100" /></label>
              <label>交付类型<select v-model="form.goal"><option value="survey">方法调研</option><option value="reproduce">复现对比</option></select></label>
            </div>
            <label>研究问题<textarea v-model="form.question" required maxlength="500" rows="2" /></label>
            <div class="grid gap-3 sm:grid-cols-2">
              <label>本期交付<textarea v-model="form.deliverable" required maxlength="400" rows="2" /></label>
              <label>现有资源和时间限制<textarea v-model="form.constraints" maxlength="400" rows="2" placeholder="例如，两周、公开参数、没有厂商版图" /></label>
            </div>
            <p v-if="form.constraints.length > 400" class="muted text-sm" role="status">请将资源限制和补充回答合并到 400 字以内。</p>
            <details class="rounded-lg border border-stone-200 px-3 py-2 dark:border-stone-700" :open="selectedDirection === 'custom' || editingScope || undefined">
              <summary class="cursor-pointer text-sm font-medium">筛选条件</summary>
              <div class="mt-3 grid gap-3">
                <label>研究主题<input v-model="form.topics" required placeholder="例如，热仿真，thermal simulation，hotspot" /></label>
                <label>还需涉及的对象<input v-model="form.context" placeholder="例如，芯粒，chiplet，封装" /></label>
                <label>排除内容<input v-model="form.exclude" placeholder="例如，线路板可靠性，PCB reliability" /></label>
                <p class="muted text-xs">用逗号分隔同组词。填写对象后，匹配还需要涉及其中至少一个对象。</p>
              </div>
            </details>
            <label v-if="editingScope" class="flex items-center gap-2"><input v-model="replaceRoute" type="checkbox" /> 按确认后的目标生成新路线版本</label>
            <div class="flex flex-wrap justify-end gap-2">
              <button v-if="editingScope" type="button" class="secondary" :disabled="busy" @click="editingScope = false; form = null">取消</button>
              <button class="primary" :disabled="busy || !canPreview">{{ busy ? '正在处理…' : editingScope ? '保存并重查资料' : '预览资料和路线' }}</button>
            </div>
          </form>
        </section>

        <section v-if="!task && previewCurrent && preview" class="panel p-5 sm:p-7" aria-labelledby="preview-heading">
          <h2 id="preview-heading" class="section-title">首批资料与路线预览</h2>
          <p class="muted mt-2 text-sm">{{ preview.model_used ? '模型辅助筛选 · ' : '' }}{{ preview.counts.accepted }} 条符合范围 · {{ preview.counts.pending }} 条待确认</p>
          <p v-if="preview.warning" class="muted mt-2 text-sm" role="status">{{ preview.warning }}</p>
          <div class="mt-4 grid gap-5 lg:grid-cols-2">
            <ol class="space-y-3">
              <li v-for="(step, index) in preview.route" :key="step.id" class="flex gap-3">
                <span class="step-number">{{ index + 1 }}</span><div><h3 class="text-sm font-semibold">{{ step.title }}</h3><p class="muted mt-1 text-sm">{{ step.action }}</p></div>
              </li>
            </ol>
            <ul v-if="preview.sample.length" class="divide-y divide-stone-200 text-sm dark:divide-stone-700">
              <li v-for="item in preview.sample.slice(0, 5)" :key="item.id" class="py-2 first:pt-0">
                <RouterLink class="source-link font-medium" :to="`/discover/item/${item.id}`" target="_blank">{{ item.title }}</RouterLink>
                <p class="muted mt-1 text-xs">{{ item.kind === 'paper' ? '文献' : '产业线索' }} · {{ basisLabels[item.basis] }} · {{ item.reason }}</p>
              </li>
            </ul>
            <p v-else class="muted text-sm">这一范围暂无库内资料。路线将从待补证据开始。</p>
          </div>
          <details v-if="preview.reviews?.length" class="mt-4 rounded-lg border border-stone-200 px-3 py-2 dark:border-stone-700">
            <summary class="cursor-pointer text-sm font-medium">查看 {{ preview.reviews.length }} 条候选与筛选理由</summary>
            <p v-if="preview.expanded_topics?.length" class="muted mt-2 text-xs">本次补充检索词 · {{ preview.expanded_topics.join('、') }}</p>
            <ul class="mt-2 divide-y divide-stone-200 text-sm dark:divide-stone-700">
              <li v-for="review in preview.reviews" :key="review.id" class="py-2">
                <RouterLink class="source-link" :to="`/discover/item/${review.id}`" target="_blank">{{ review.title }}</RouterLink>
                <p class="muted mt-1 text-xs">{{ review.status === 'accepted' ? '符合范围' : review.status === 'pending' ? '待确认' : '超出范围' }} · {{ review.reason }}</p>
              </li>
            </ul>
          </details>
          <div class="mt-5 flex justify-end"><button type="button" class="primary" :disabled="busy" @click="saveTask">确认并开始跟踪</button></div>
        </section>

        <template v-if="task">
          <section class="panel p-5 sm:p-7" aria-labelledby="roadmap-heading">
            <div class="mb-4 flex flex-wrap items-center justify-between gap-2">
              <h2 id="roadmap-heading" class="section-title">研究路线 <span class="muted ml-1 text-xs font-normal">v{{ task.route.version }}</span></h2>
              <button v-if="!routeDraft" type="button" class="secondary" :disabled="busy || editingScope" @click="routeDraft = task.route.steps.map(step => ({ ...step }))">编辑路线</button>
            </div>
            <form v-if="routeDraft" class="space-y-3" @submit.prevent="saveRoute">
              <fieldset v-for="(step, index) in routeDraft" :key="step.id" class="choice grid gap-2">
                <legend class="px-1 text-sm font-medium">步骤 {{ index + 1 }}</legend>
                <label>标题<input v-model="step.title" maxlength="100" required /></label>
                <label>下一步<textarea v-model="step.action" maxlength="800" required rows="2" /></label>
                <label>完成条件<textarea v-model="step.done_when" maxlength="800" required rows="2" /></label>
                <label>备注<textarea v-model="step.notes" maxlength="8000" rows="2" /></label>
                <label class="flex items-center gap-2"><input v-model="step.done" type="checkbox" /> 标记完成</label>
              </fieldset>
              <div class="flex justify-end gap-2"><button type="button" class="secondary" @click="routeDraft = null">取消</button><button class="primary" :disabled="busy">保存路线版本</button></div>
            </form>
            <ol v-else class="space-y-3">
              <li v-for="(step, index) in task.route.steps" :key="step.id" class="choice flex gap-3" :class="{ 'current-step': nextStep?.id === step.id }">
                <span class="step-number">{{ index + 1 }}</span>
                <div class="min-w-0 flex-1">
                  <h3 class="font-semibold">{{ step.title }} <span v-if="step.done" class="muted ml-1 text-xs">已完成</span></h3>
                  <p class="mt-2 text-sm">{{ step.action }}</p><p class="muted mt-1 text-sm">完成条件 · {{ step.done_when }}</p>
                  <p v-if="step.notes" class="mt-2 whitespace-pre-wrap text-sm">{{ step.notes }}</p>
                  <ul v-if="accepted.some(item => item.step === step.id)" class="mt-3 space-y-1 text-sm">
                    <li v-for="item in accepted.filter(item => item.step === step.id).slice(0, 3)" :key="item.id">
                      <RouterLink class="source-link" :to="`/discover/item/${item.id}`" target="_blank">{{ item.title }}</RouterLink>
                      <span class="muted ml-2 text-xs">{{ basisLabels[item.basis] }}</span>
                    </li>
                  </ul>
                  <p v-else class="muted mt-3 text-xs">本步骤暂无直接关联的资料。</p>
                </div>
              </li>
            </ol>
            <div v-if="task.suggestions.length" class="mt-4 space-y-2" aria-label="路线建议">
              <article v-for="suggestion in task.suggestions" :key="suggestion.item_id" class="choice">
                <h3 class="text-sm font-semibold">路线建议</h3><p class="mt-1 text-sm">{{ suggestion.text }}</p>
                <div class="mt-2 flex gap-2">
                  <button class="primary" type="button" :disabled="busy || Boolean(routeDraft)" @click="updateTask(`/suggestions/${suggestion.item_id}`, 'PATCH', { accept: true })">接受并保存版本</button>
                  <button class="secondary" type="button" :disabled="busy" @click="updateTask(`/suggestions/${suggestion.item_id}`, 'PATCH', { accept: false })">忽略</button>
                </div>
              </article>
            </div>
            <details v-if="task.versions.length > 1" class="mt-4 text-sm">
              <summary class="cursor-pointer font-medium">路线版本记录</summary>
              <details v-for="version in task.versions" :key="version.version" class="mt-2 rounded border border-stone-200 p-2 dark:border-stone-700">
                <summary class="cursor-pointer">v{{ version.version }} · {{ version.label }} <span class="muted">{{ dateTime(version.created_at) }}</span></summary>
                <ol class="mt-2 list-decimal space-y-1 pl-5"><li v-for="step in version.steps" :key="step.id">{{ step.title }} · {{ step.action }}<p v-if="step.notes" class="muted whitespace-pre-wrap">{{ step.notes }}</p></li></ol>
              </details>
            </details>
          </section>

          <section class="panel p-5 sm:p-7" aria-labelledby="materials-heading">
            <h2 id="materials-heading" class="section-title">任务资料</h2>
            <details v-if="pending.length" class="mt-4 rounded-lg border border-orange-200 p-3 dark:border-orange-900" open>
              <summary class="cursor-pointer text-sm font-semibold">待确认 · {{ pending.length }}</summary>
              <ul class="divide-y divide-stone-200 dark:divide-stone-700">
                <li v-for="item in pending" :key="item.id" class="py-3 text-sm">
                  <RouterLink class="source-link font-medium" :to="`/discover/item/${item.id}`" target="_blank">{{ item.title }}</RouterLink>
                  <p class="muted mt-1 text-xs">{{ basisLabels[item.basis] }} · {{ item.source }} · {{ item.reason }}</p>
                  <div class="mt-2 flex gap-3">
                    <button type="button" class="text-action" :disabled="busy" @click="updateTask(`/materials/${item.id}`, 'PATCH', { status: 'accepted' })">加入任务</button>
                    <button type="button" class="text-action" :disabled="busy" @click="updateTask(`/materials/${item.id}`, 'PATCH', { status: 'dismissed' })">移出这条</button>
                  </div>
                </li>
              </ul>
            </details>
            <h3 class="mt-4 text-sm font-semibold">已收录 · {{ accepted.length }}</h3>
            <p v-if="!accepted.length" class="muted mt-2 text-sm">暂无已收录的匹配资料。</p>
            <ul v-else class="divide-y divide-stone-200 dark:divide-stone-700">
              <li v-for="item in (showAll ? accepted : accepted.slice(0, 8))" :key="item.id" class="py-3 text-sm">
                <div class="flex items-start justify-between gap-3">
                  <RouterLink class="source-link font-medium" :to="`/discover/item/${item.id}`" target="_blank">{{ item.title }}</RouterLink>
                  <button type="button" class="text-action shrink-0" :disabled="busy" @click="updateTask(`/materials/${item.id}`, 'PATCH', { status: 'dismissed' })">移出</button>
                </div>
                <p class="muted mt-1 text-xs">{{ item.kind === 'paper' ? '文献' : '产业线索' }} · {{ basisLabels[item.basis] }} · {{ item.collected_date }} 收录 · {{ task.route.steps.find(step => step.id === item.step)?.title || '待分配步骤' }}</p>
                <p class="muted mt-1 text-xs">{{ item.reason }}</p>
              </li>
            </ul>
            <button v-if="accepted.length > 8" type="button" class="text-action mt-2" @click="showAll = !showAll">{{ showAll ? '收起资料' : '展开全部资料' }}</button>
          </section>

          <section class="panel p-5 sm:p-7" aria-labelledby="activity-heading">
            <h2 id="activity-heading" class="section-title">更新记录</h2>
            <ol class="mt-3 divide-y divide-stone-200 dark:divide-stone-700">
              <li v-for="update in task.activity" :key="update.id" class="flex gap-3 py-2 text-sm">
                <time class="muted shrink-0 text-xs" :datetime="update.created_at">{{ dateTime(update.created_at) }}</time><span>{{ update.message }}</span>
              </li>
            </ol>
          </section>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.panel { @apply rounded-xl border border-stone-200 bg-white shadow-sm dark:border-stone-700 dark:bg-stone-800; }
.section-title { @apply font-serif text-xl font-bold tracking-tight; }
.muted { @apply text-stone-600 dark:text-stone-300; }
.primary { @apply rounded-lg bg-orange-700 px-4 py-2 text-sm font-semibold text-white hover:bg-orange-800 disabled:cursor-not-allowed disabled:opacity-50; }
.secondary { @apply rounded-lg border border-stone-300 bg-white px-3 py-2 text-sm font-medium text-stone-800 hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-stone-600 dark:bg-stone-800 dark:text-stone-100 dark:hover:bg-stone-700; }
.text-action { @apply rounded px-1 py-1 text-sm font-medium text-orange-800 hover:bg-orange-50 disabled:opacity-50 dark:text-orange-200 dark:hover:bg-stone-700; }
.source-link { @apply break-words text-stone-800 underline decoration-stone-300 underline-offset-4 hover:text-orange-800 dark:text-stone-100 dark:hover:text-orange-200; }
.task-link { @apply rounded-lg px-2 py-2 text-left text-sm hover:bg-stone-100 disabled:opacity-50 dark:hover:bg-stone-700 xl:w-full; }
.choice { @apply rounded-lg border border-stone-200 p-4 dark:border-stone-700; }
button.choice { @apply hover:border-orange-400 hover:bg-orange-50 dark:hover:bg-stone-700; }
.selected, .current-step { @apply border-orange-300 bg-orange-50 dark:border-orange-900 dark:bg-orange-950/30; }
.material-type { @apply shrink-0 rounded bg-stone-100 px-1.5 py-0.5 text-xs text-stone-700 dark:bg-stone-700 dark:text-stone-100; }
.step-number { @apply flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-stone-100 text-xs font-semibold text-stone-700 dark:bg-stone-900 dark:text-stone-200; }
.badge { @apply inline-flex rounded-full bg-orange-100 px-2 py-1 font-semibold text-orange-900 dark:bg-orange-950 dark:text-orange-200; }
.badge.neutral { @apply bg-stone-100 text-stone-700 dark:bg-stone-900 dark:text-stone-200; }
label { @apply block text-sm font-medium; }
input:not([type=checkbox]), select, textarea { @apply mt-1 w-full rounded-lg border border-stone-300 bg-white px-3 py-2.5 text-sm font-normal leading-relaxed text-stone-900 placeholder:text-stone-500 dark:border-stone-600 dark:bg-stone-900 dark:text-stone-100; }
textarea { @apply resize-y; }
</style>
