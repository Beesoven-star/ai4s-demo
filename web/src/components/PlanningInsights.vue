<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePlanningNav } from '../planning-nav'
import {
  generateInsights, insightStatus, lanes, loadInsights, recurringIssues, savedInsights, stage, type Feasibility, type Insights, type UpdateStatus,
} from '../planning-insights'
import PlanningInsightDetail from './PlanningInsightDetail.vue'
import PlanningInsightTask from './PlanningInsightTask.vue'

const route = useRoute()
const router = useRouter()
const { days, view } = usePlanningNav()
const board = ref<Insights>()
const update = ref<UpdateStatus>()
const pending = ref(false)
const failure = ref('')
const reload = ref(0)
const report = computed(() => board.value?.report?.laneDates ? board.value.report : null)
const period = computed(() => board.value?.metrics.current)
const selected = computed(() => report.value?.rows.find(row => row.id === route.query.problem))
const list = computed(() => ({ name: 'planning', query: { days: String(days.value) } }))
const locate = (id: string, task = false) => ({ name: 'planning',
  query: { days: String(days.value), view: task ? 'insight-task' : 'insight', problem: id } })
const busy = computed(() => pending.value || board.value?.running || update.value?.running || update.value?.pending)
function reviewed(value: Feasibility) {
  if (board.value && selected.value) board.value.feasibility[selected.value.id] = value
}
function missing(review?: Feasibility) {
  if (!review || board.value?.stale) return ''
  const gaps = review.checks.filter(c => review.stage === 'blocked' ? c.state === 'blocked'
    : c.state === 'unknown' && (review.stage !== 'revise' || c.warning))
  if (gaps.length > 2) return gaps.slice(0, 2).map(c => c.label).join('、') + '等 ' + gaps.length + ' 项'
  return gaps.length ? gaps.map(c => c.label).join('、') : '已逐项核对'
}
const groups = computed(() => lanes.map(lane => {
  const rows = (report.value?.rows ?? []).filter(row => row.lane === lane.id &&
    !board.value?.linked[row.id] && !board.value?.holds.includes(row.topic))
  const tasks = new Set(rows.map(row => row.profile.tasks[0]?.title).filter(Boolean))
  const records = new Set(rows.map(row => row.profile.documents[0]?.line).filter(Boolean))
  const past = records.size === 1 ? [...records][0]?.replace(/^[\d.、\s]+/u, '') : ''
  const summary = (tasks.size === 1 && [...tasks][0]) || (past && past.length <= 36 && past) || lane.summary
  return { ...lane, rows, summary }
}))
const issueKey = ref('')
const issues = computed(() => recurringIssues(board.value, groups.value.flatMap(g => g.rows)))
const activeIssue = computed(() => issues.value.find(item => item.key === issueKey.value))
const visibleGroups = computed(() => {
  const issue = activeIssue.value
  if (!issue) return groups.value
  return groups.value.map(g => ({ ...g, rows: g.rows.filter(row => issue.ids.has(row.id)) }))
    .filter(g => g.rows.length)
})
watch(issues, () => { if (!activeIssue.value) issueKey.value = '' })

watch([days, reload], async ([period], _, cleanup) => {
  const request = new AbortController()
  const { signal } = request
  let timer = 0
  cleanup(() => { request.abort(); clearTimeout(timer) })
  board.value = undefined
  issueKey.value = ''
  update.value = undefined
  failure.value = ''

  async function poll() {
    if (signal.aborted) return
    try {
      if (!pending.value && !view.value && !document.hidden) {
        const latest = await insightStatus(period, signal)
        if (signal.aborted || pending.value || view.value) return
        const changed = latest.saved !== (board.value?.report?.version ?? '') ||
          latest.checked !== update.value?.checked || (busy.value && !latest.running && !latest.pending)
        update.value = latest
        if (changed && !latest.running) {
          const next = await loadInsights(period, signal)
          if (!signal.aborted && !pending.value && !view.value) board.value = next
        }
      }
    } catch {
      // A transient background check must not hide the displayed report.
    } finally {
      if (!signal.aborted) timer = window.setTimeout(poll, busy.value ? 5000 : 20000)
    }
  }

  try {
    const [last, state] = await Promise.all([
      view.value === 'insight-task' ? null : savedInsights(period, signal).catch(() => null),
      insightStatus(period, signal).catch(() => undefined),
    ])
    if (signal.aborted) return
    if (last) board.value = last
    update.value = state
    const current = await loadInsights(period, signal)
    if (signal.aborted) return
    board.value = current
    timer = window.setTimeout(poll, busy.value ? 5000 : 20000)
  } catch (e) {
    if (!signal.aborted) failure.value = (e as Error).message
  }
}, { immediate: true })

async function generate() {
  const data = board.value
  if (!data?.version || busy.value) return
  pending.value = true
  failure.value = ''
  try {
    const result = await generateInsights(data)
    if (board.value === data) board.value = result
  } catch (e) {
    if (board.value === data) failure.value = (e as Error).message
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <div class="planning mx-auto max-w-4xl">
    <header v-if="!view" class="flex flex-wrap items-center justify-between gap-3">
      <h2 class="plan-title">任务部署与攻关</h2>
      <div class="flex items-center gap-4">
        <div class="inline-flex rounded-md bg-stone-100 p-0.5 dark:bg-stone-800" role="group" aria-label="新闻与近期论文的时间范围">
          <button v-for="n in [7, 30]" :key="n" :aria-pressed="days === n" :disabled="pending"
            class="rounded px-3 py-1.5 text-sm"
            :class="days === n ? 'bg-white font-semibold text-stone-900 shadow-sm dark:bg-stone-700 dark:text-white' : 'plan-muted hover:text-accent'"
            @click="router.replace({name:'planning', query:{days:String(n)}})">近 {{ n }} 天</button>
        </div>
        <RouterLink class="plan-link" :to="{name:'planning',query:{days:String(days),view:'directions'}}">按专题查看 →</RouterLink>
      </div>
    </header>
    <RouterLink v-else class="plan-back mb-4" :to="view === 'insight-task' && selected ? locate(selected.id) : list">
      ← {{ view === 'insight-task' && selected ? '返回问题详情' : '返回攻关建议' }}
    </RouterLink>
    <p v-if="failure" class="my-4 leading-6 text-red-700 dark:text-red-300" role="alert">
      {{ failure }} <button class="plan-link ml-2" @click="reload++">重新读取</button>
    </p>
    <div v-if="!board && !failure" class="mt-6 space-y-5" role="status">
      <p class="plan-muted">正在核对新闻、论文与在研任务…</p>
      <div v-for="n in 3" :key="n" class="h-24 animate-pulse rounded-lg bg-stone-200 dark:bg-stone-800" />
    </div>
    <template v-if="board && period">
      <template v-if="!view">
        <p class="plan-muted mt-2 flex flex-wrap items-baseline gap-x-3 leading-6" role="status">
          <span>{{ period.from }} 至 {{ period.to }}</span>
          <span v-if="pending || board.running || update?.running">正在更新建议，完成后会自动显示</span>
          <span v-else-if="update?.pending">正在核对新资料与任务…</span>
          <span v-else-if="!board.version && !failure">正在核对新资料与任务…</span>
          <span v-else-if="report && !board.stale && update?.enabled">采集完成或任务变动后自动核对</span>
        </p>
        <p v-if="!busy && board.version && (!report || board.stale)" class="plan-muted mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 leading-6">
          <span v-if="!board.metrics.bundles">本期还没有可以相互对照的材料。</span>
          <template v-else>
            <span v-if="update?.outcome === 'failed'">自动研判未完成。{{ report ? '下方保留上次结果。' : '' }}</span>
            <span v-else-if="update?.outcome === 'offline'">本地模型暂不可用，已暂停自动研判。</span>
            <span v-else>{{ report ? '资料或任务有变化，下方为上次研判。' : '这个时段还没有三类攻关建议。' }}</span>
            <button v-if="board.configured" class="plan-link" @click="generate">{{ report ? '更新研判' : '生成研判' }}</button>
            <RouterLink v-else class="plan-link" :to="{name:'settings'}">配置模型接口 →</RouterLink>
          </template>
        </p>
        <section v-if="issues.length" aria-label="本期共性问题" class="mt-4 rounded-md bg-stone-50 px-4 py-3 text-sm leading-6 dark:bg-stone-800">
          <div class="flex flex-wrap items-center gap-2">
            <h3 class="mr-1 font-semibold">本期共性问题</h3>
            <button v-for="item in issues" :key="item.key" type="button" :aria-pressed="issueKey === item.key"
              class="rounded border px-2.5 py-1"
              :class="issueKey === item.key ? 'border-teal-800 bg-teal-800 text-white dark:border-teal-400' :
                'border-stone-300 bg-white hover:border-teal-700 dark:border-stone-600 dark:bg-stone-900'"
              @click="issueKey = issueKey === item.key ? '' : item.key">{{ item.label }} · {{ item.ids.size }} 条</button>
            <button v-if="activeIssue" type="button" class="plan-link ml-1" @click="issueKey = ''">查看全部</button>
          </div>
          <p class="plan-muted mt-1.5" aria-live="polite">{{ activeIssue?.hint || '点选问题可筛选建议。同一条建议可能涉及多项，待核实的条件单独统计。' }}</p>
        </section>
        <div v-if="report" class="mt-5 divide-y divide-stone-200 border-y border-stone-200 dark:divide-stone-700 dark:border-stone-700">
          <section v-for="group in visibleGroups" :key="group.id" class="md:grid md:grid-cols-[11rem_minmax(0,1fr)] md:gap-x-8"
            :aria-labelledby="'lane-' + group.id">
            <header class="pt-5 md:pb-5">
              <h3 :id="'lane-' + group.id" class="font-serif text-lg font-bold text-teal-800 dark:text-teal-300">{{ group.name }}</h3>
              <p class="plan-muted mt-1 text-sm leading-6 [text-wrap:balance]">{{ group.summary }}</p>
            </header>
            <ol v-if="group.rows.length" class="min-w-0 divide-y divide-stone-200/70 dark:divide-stone-800">
              <li v-for="row in group.rows" :key="row.id">
                <RouterLink :to="locate(row.id)" class="group flex items-center gap-3 py-4 md:py-5">
                  <div class="min-w-0 flex-1">
                    <h4 class="font-serif text-[1.06rem] font-bold leading-relaxed [text-wrap:balance] group-hover:text-accent sm:text-lg">{{ row.question }}</h4>
                    <p class="plan-muted mt-1 leading-6 [text-wrap:pretty]">验证目标　{{ row.criteria[0] }}</p>
                    <p class="mt-1 flex flex-wrap items-baseline gap-x-3 text-sm leading-6">
                      <span class="font-medium" :class="board.feasibility?.[row.id]?.stage === 'blocked' ? 'text-red-700 dark:text-red-300' : 'text-teal-800 dark:text-teal-300'">{{ stage(row, board) }}</span>
                      <span class="plan-muted">{{ board.feasibility?.[row.id]?.checks.find(c => c.key === issueKey)?.warning ||
                        missing(board.feasibility?.[row.id]) }}</span>
                    </p>
                  </div>
                  <span aria-hidden="true" class="shrink-0 text-lg text-stone-400 group-hover:text-accent">→</span>
                </RouterLink>
              </li>
            </ol>
            <p v-else class="plan-muted self-center py-5 leading-6">{{ group.empty }}</p>
          </section>
        </div>
      </template>
      <p v-else-if="!selected || !report" class="plan-muted">这条建议已不在最近一次研判中，请返回查看当前问题。</p>
      <p v-else-if="view === 'insight-task' && !board.feasibility?.[selected.id]?.draft" class="plan-muted">未取得实验条件和任务草案，请返回详情刷新后核对。</p>
      <PlanningInsightTask v-else-if="view === 'insight-task'" :key="selected.id" :board="board" :row="selected" />
      <PlanningInsightDetail v-else :key="selected.id" :board="board" :row="selected" :task-link="locate(selected.id,true)" @reviewed="reviewed" />
    </template>
  </div>
</template>
