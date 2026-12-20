<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { IS_STATIC } from '../static-mode'
import { agenda, loadBoard, nextAction, states, type Board, type State, type Link } from '../planning'
import { usePlanningNav } from '../planning-nav'
import PlanningDetail from '../components/PlanningDetail.vue'
import PlanningBrief from '../components/PlanningBrief.vue'
import PlanningMethod from '../components/PlanningMethod.vue'
import PlanningEvidence from '../components/PlanningEvidence.vue'
import PlanningTasks from '../components/PlanningTasks.vue'
import PlanningEditor from '../components/PlanningEditor.vue'
import PlanningInsights from '../components/PlanningInsights.vue'
import '../planning.css'

const route = useRoute()
const router = useRouter()
const { days, status: requested, topic, view, taskId, page } = usePlanningNav()
const insights = computed(() => !IS_STATIC && !topic.value && ['', 'insight', 'insight-task'].includes(view.value))
const secondary = !IS_STATIC && ['127.0.0.1','localhost'].includes(location.hostname) && location.port === '8002'
const board = ref<Board>()
const loading = ref(true)
const failure = ref('')
const revision = ref(0)
const reference = ref<Link>()

const selected = computed(() => board.value?.rows.find(r => r.topic === topic.value))
const overdue = computed(() => board.value?.rows.filter(row => row.review?.revisit && row.review.revisit <= board.value!.current.to) ?? [])
const counts = computed(() => (Object.keys(states) as State[]).map(state => ({
  state, count: board.value?.rows.filter(r => r.status === state).length || 0,
})).filter(item => item.count))
// On a first visit show one recommendation group. An explicit "all" survives deep links and exports.
const status = computed<State | ''>(() => {
  if (route.query.status === 'all') return ''
  if (selected.value) return selected.value.status
  if (requested.value && counts.value.some(c => c.state === requested.value)) return requested.value
  return counts.value[0]?.state || ''
})
const visible = computed(() => board.value?.rows.filter(r => !status.value || r.status === status.value) ?? [])
const spotlight = computed(() => {
  const [item] = agenda(visible.value)
  const row = item?.row ?? visible.value[0]
  if (!row) return
  return {
    row,
    label: { verify: '本期重点', evidence: '核查重点', watch: '持续观察', hold: '暂缓安排', linked: '任务跟进' }[row.status],
    step: row.status === 'watch' ? row.rationale : item?.step || nextAction(row),
  }
})
const overview = computed(() => !topic.value && !['method', 'brief'].includes(view.value))
const backToDirection = computed(() => !!selected.value && !!view.value)
const due = (id: string) => overdue.value.some(r => r.topic === id)

function record(link: Link) {
  reference.value = link
  void router.push(page('review'))
}
async function reviewSaved() {
  await router.replace(page())
  revision.value++
}
watch([topic, view], ([id, section], [before]) => {
  if (id !== before || section !== 'review') reference.value = undefined
})
watch([days, revision, insights], async ([period, , useInsights], _, cleanup) => {
  if (useInsights) return
  const request = new AbortController()
  cleanup(() => request.abort())
  failure.value = ''
  loading.value = true
  try {
    const data = await loadBoard(period, request.signal)
    if (!request.signal.aborted) board.value = data
  } catch (err) {
    if (!request.signal.aborted) failure.value = (err as Error).message
  } finally {
    if (!request.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <PlanningInsights v-if="insights" />
  <div v-else class="planning" :class="{ 'max-w-4xl': !overview }">
    <RouterLink v-if="!IS_STATIC && overview" class="plan-back mb-4" :to="{name:'planning',query:{days:String(days)}}">← 返回攻关建议</RouterLink>
    <div v-if="loading" class="space-y-5 py-4" role="status">
      <p class="plan-muted">正在整理近 {{ days }} 天的报道…</p>
      <div v-for="n in 3" :key="n" class="h-20 animate-pulse rounded-lg bg-stone-200 dark:bg-stone-800" />
    </div>
    <p v-else-if="failure" role="alert">{{ failure }} <button class="plan-link" @click="revision++">重试</button>
      <a v-if="secondary" class="plan-link ml-4" :href="'http://127.0.0.1:8001'+route.fullPath">打开本地工作台新版入口</a>
    </p>
    <template v-else-if="board">

      <header v-if="overview || !view" class="flex flex-wrap items-center justify-between gap-3" :class="{ 'mb-5': !overview }">
        <div v-if="overview">
          <h2 class="plan-title">{{ IS_STATIC ? '任务部署与攻关' : '按专题查看' }}</h2>
          <p class="plan-muted mt-2">集成电路 · {{ board.current.from }} 至 {{ board.current.to }}<span v-if="IS_STATIC"> · 公开快照</span></p>
        </div>
        <RouterLink v-else class="plan-back" :to="page('', { topic: '', status })"><span aria-hidden="true">←</span> 返回方向列表</RouterLink>
        <div class="flex items-center gap-4">
          <div class="inline-flex rounded-md bg-stone-100 p-0.5 dark:bg-stone-800" role="group" aria-label="统计时段">
            <button v-for="n in [7,30]" :key="n" :aria-pressed="days === n" class="rounded px-3 py-1.5 text-sm"
              :class="days === n ? 'bg-white font-semibold text-stone-900 shadow-sm dark:bg-stone-700 dark:text-white' : 'plan-muted hover:text-accent'"
              @click="router.replace(page('', {days:n}))">近 {{ n }} 天</button>
          </div>
          <RouterLink v-if="overview" :to="page('brief', { status })" class="plan-link">简报与导出 <span aria-hidden="true">→</span></RouterLink>
        </div>
      </header>
      <RouterLink v-else class="plan-back mb-5" :to="page('', { topic: backToDirection ? topic : '' })">
        <span aria-hidden="true">←</span>
        {{ backToDirection ? '返回' + selected?.focus : '返回方向列表' }}
      </RouterLink>

      <template v-if="overview">
        <nav v-if="counts.length" class="plan-filters" aria-label="按建议筛选">
          <button v-for="item in counts" :key="item.state" :aria-pressed="status === item.state"
            @click="router.replace(page('', {status:item.state}))">{{ states[item.state] }} {{ item.count }}</button>
          <button :aria-pressed="!status" @click="router.replace(page('', { status:'' }))">全部 {{ board.rows.length }}</button>
        </nav>

        <p v-if="overdue.length" class="mb-5 text-amber-800 dark:text-amber-300">
          待复查　<RouterLink v-for="row in overdue" :key="row.topic" :to="page('review', {topic:row.topic, status:''})" class="mr-4 underline underline-offset-4">{{ row.focus }}</RouterLink>
        </p>
        <RouterLink v-if="spotlight" :to="page('', { topic:spotlight.row.topic, status })"
          class="plan-spotlight group mb-6 block border-l-2 border-accent pl-4">
          <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <span class="font-semibold text-accent">{{ spotlight.label }}</span>
            <h3 class="font-serif text-xl font-bold leading-snug group-hover:underline">{{ spotlight.row.title }}</h3>
          </div>
          <p class="mt-2 leading-6 text-stone-700 dark:text-stone-300">{{ spotlight.step }}</p>
        </RouterLink>

        <section v-if="visible.length" class="grid gap-4 md:grid-cols-2" aria-label="攻关方向">
          <RouterLink v-for="row in visible" :key="row.topic" :id="'direction-' + row.topic" :to="page('', {topic:row.topic, status})"
            class="plan-direction group min-w-0 rounded-lg border border-stone-200 bg-white p-4 hover:border-accent/50 dark:border-stone-700 dark:bg-stone-900 dark:hover:border-accent">
            <div class="flex items-baseline justify-between gap-2">
              <h3 class="font-serif text-lg font-bold leading-6 group-hover:text-accent">{{ row.focus }}</h3>
              <span v-if="!status" class="shrink-0 text-xs" :class="row.status==='verify' ? 'text-teal-800 dark:text-teal-300' : 'plan-muted'">{{ states[row.status] }}</span>
              <span v-else aria-hidden="true" class="text-stone-400 group-hover:text-accent">→</span>
            </div>
            <p class="mt-1.5 leading-6">{{ row.title }}</p>
            <p class="plan-muted mt-2 text-xs leading-5 tabular-nums">
              近 {{ days }} 天 {{ row.current.events }} 起相关事件 · 前 {{ days }} 天 {{ row.previous.events }} 起
            </p>
          </RouterLink>
        </section>
        <p v-else class="plan-panel">当前没有可展示的方向。</p>
        <footer class="plan-muted mt-5 flex flex-wrap items-center justify-between gap-3 text-sm">
          <p>多篇报道提到同一件事，只计一次。<RouterLink :to="page('method')" class="plan-link">查看统计说明</RouterLink></p>
          <button v-if="!IS_STATIC" class="plan-link" @click="revision++">刷新建议</button>
        </footer>
      </template>
      <p v-else-if="topic && !selected" role="status">本期没有找到这个方向，请返回列表选择其他方向。</p>
      <PlanningMethod v-else-if="view === 'method'" :board="board" />
      <PlanningBrief v-else-if="view === 'brief'" :board="board" :filter="status" :selected="selected" :rows="visible" :task-id="taskId" />
      <template v-else-if="selected">
        <PlanningEvidence v-if="['evidence', 'papers', 'leads'].includes(view)" :row="selected" :board="board" :key="selected.topic" @record="record" />
        <PlanningEditor v-else-if="!IS_STATIC && (view === 'review' || view === 'task')" :key="route.fullPath"
          :row="selected" :board="board" :reference="reference" @saved="reviewSaved" />
        <PlanningTasks v-else-if="view === 'tasks' && !IS_STATIC" :row="selected" />
        <PlanningDetail v-else :row="selected" :board="board" :due="due(selected.topic)" />
      </template>
    </template>
  </div>
</template>
