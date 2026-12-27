<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import PeerComparison from '../components/PeerComparison.vue'
import EvidenceAudit from '../components/EvidenceAudit.vue'
import '../planning.css'
import { judgment, type Comparison, type TopicRecommendation } from '../ic-judgment'
import type { Origin } from '../planning'

type MatchingTask = Comparison['task'] & { planning?: Origin }

const route = useRoute()
const evidenceOnly = computed(() => !IS_STATIC && route.query.evidence === '1')
const router = useRouter()
const taskOptions = ref<MatchingTask[]>([])
const loading = ref(false)
const error = ref('')
const formalTopics = ref<Record<string, string>>({})
const draft = reactive({ title: '', goal: '', topic: '', criteria: '' })
const draftError = ref('')
const draftBusy = ref(false)
const drafting = ref(false)
const deleting = ref(false)
const deleteError = ref('')
const recommendations = ref<TopicRecommendation[]>([])
const localTask = computed(() => String(route.params.taskId).startsWith('local-'))
const activeTask = computed(() => taskOptions.value.find(task => task.id === route.params.taskId))
const related = ref(true)

function switchTask(event: Event) {
  const taskId = (event.target as HTMLSelectElement).value
  if (taskId) router.push({ name: 'task-matching', params: { taskId },
    query: evidenceOnly.value ? { evidence: '1' } : {} })
}

watch(() => route.query.compareTopic, key => { drafting.value = !!key }, { immediate: true })

async function loadTaskOptions() {
  const data = await judgment<{ tasks: MatchingTask[]; topics: Record<string, string> }>('/tasks')
  formalTopics.value = data.topics
  taskOptions.value = data.tasks
}

async function refreshOptions() {
  loading.value = true
  error.value = ''
  try { await loadTaskOptions() }
  catch (cause) { error.value = (cause as Error).message }
  finally { loading.value = false }
}

watch(() => route.params.taskId, () => {
  deleteError.value = ''
  related.value = true
  if (!activeTask.value && !loading.value) void refreshOptions()
}, { immediate: true })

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
    Object.assign(draft, { title: '', goal: '', topic: '', criteria: '' })
    recommendations.value = []
    drafting.value = false
    await router.push({ name: 'task-matching', params: { taskId: entry.id } })
  } catch (cause) { draftError.value = (cause as Error).message }
  finally { draftBusy.value = false }
}

async function deleteCurrentTask() {
  const task = activeTask.value
  if (!localTask.value || !task || deleting.value) return
  if (!window.confirm(`删除「${task.title}」？该任务的指标设置、分析结果、单独登记的任务依据以及关联的调研议题和反馈历史会一并删除，操作不可撤销。`)) return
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

const searchedTopics = computed(() => {
  const task = activeTask.value
  if (!task) return []
  return related.value ? [task.topic, ...task.relatedTopics] : [task.topic]
})

// Keep the heading and search scope in sync with the comparison, including saved edits.
function applyTask(task: Comparison['task'], topic: string) {
  const current = activeTask.value
  if (!current || current.id !== task.id) return
  const relatedTopics = [...new Set([task.topic, ...task.relatedTopics])].filter(id => id !== topic)
  Object.assign(current, task, { topic, relatedTopics })
}

function applyTaskText(title: string, goal: string) {
  if (!activeTask.value) return
  if (title.trim()) activeTask.value.title = title
  if (goal.trim()) activeTask.value.question = goal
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
          <button v-if="!IS_STATIC && !evidenceOnly" type="button" class="shrink-0 font-medium text-accent hover:underline" :aria-expanded="drafting"
            @click="drafting = !drafting">{{ drafting ? '收起' : '新建任务' }}</button>
        </div>
      </div>
      <div v-if="!IS_STATIC && !evidenceOnly && drafting" class="mt-4 rounded-lg border border-stone-200 bg-white p-4 text-sm dark:border-stone-700 dark:bg-stone-900">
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
          <label>核对指标（3–5 项，每行一项）<textarea v-model="draft.criteria" required rows="4" maxlength="805" class="judgment-field block w-full" /></label>
          <p v-if="draftError" role="alert">{{ draftError }}</p>
          <p class="text-sm leading-6 text-stone-600 dark:text-stone-400">创建后用公开技术词查论文，核实后补入库。任务名称、目标、指标和公开成果会发给已配置的模型匹配队伍，消耗 API 额度。</p>
          <button type="submit" class="judgment-button justify-self-start" :disabled="draftBusy">创建并匹配队伍</button>
        </form>
      </div>
    </header>

    <EvidenceAudit v-if="evidenceOnly" :key="String(route.params.taskId)" :task-id="String(route.params.taskId)" />
    <p v-else-if="loading" role="status" class="text-sm">正在读取任务…</p>
    <p v-else-if="!activeTask" role="alert" class="text-sm">
      {{ error || (IS_STATIC ? '请选择公开示例任务。' : '任务不存在，请切换任务。') }}
      <button type="button" class="text-accent underline" @click="refreshOptions">重试</button>
    </p>
    <template v-else>
      <section :key="'task-' + activeTask.id" class="space-y-2">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="font-serif text-xl font-bold leading-relaxed">{{ activeTask.title }}</h3>
          <RouterLink v-if="!IS_STATIC" class="judgment-button text-sm" :to="{ name: 'task-matching',
            params: { taskId: route.params.taskId }, query: { evidence: '1' } }">核查本地证据与实验记录</RouterLink>
        </div>
        <p class="text-sm leading-6 text-stone-600 dark:text-stone-300">{{ activeTask.question.split('\n')[0] }}</p>
        <details class="text-sm leading-6">
          <summary class="cursor-pointer font-medium">{{ activeTask.planning ? '任务目标、指标与建项依据' : '任务目标与指标' }}</summary>
          <p v-if="activeTask.question.includes('\n')" class="mt-3 whitespace-pre-line">{{ activeTask.question.split('\n').slice(1).join('\n') }}</p>
          <ul class="my-3 list-disc space-y-1 pl-5 text-sm">
            <li v-for="criterion in activeTask.criteria" :key="criterion.id">{{ criterion.label }}</li>
            <li v-for="metric in activeTask.metrics" :key="metric.label">{{ metric.label }}</li>
          </ul>
        <details v-if="activeTask.planning" class="my-3 rounded border border-stone-200 p-3 text-sm leading-6 dark:border-stone-700">
          <summary class="cursor-pointer font-medium text-accent">建项依据 · {{ activeTask.planning.focus }} · {{ activeTask.planning.date }}</summary>
          <template v-if="activeTask.planning.lead?.startsWith('insight-')">
            <p class="mt-2">{{ activeTask.planning.status }} · {{ activeTask.planning.model }} 辅助研判</p>
            <p v-if="activeTask.planning.criteria?.length">原验证指标　{{ activeTask.planning.criteria.join('、') }}</p>
            <p>{{ activeTask.planning.basis }}</p>
            <p>验证假设　{{ activeTask.planning.hypothesis }}</p>
            <p>对照方案　{{ activeTask.planning.baseline }}</p>
            <ol class="my-2 list-decimal pl-5"><li v-for="step in activeTask.planning.steps" :key="step">{{ step }}</li></ol>
          </template>
          <p v-else class="mt-2">{{ activeTask.planning.status }} · {{ activeTask.planning.from }} 至 {{ activeTask.planning.date }} 有 {{ activeTask.planning.events }} 组事件<span v-if="activeTask.planning.media">，覆盖 {{ activeTask.planning.media }} 家媒体</span>。前期 {{ activeTask.planning.previous }} 组。</p>
            <p v-if="activeTask.planning.trend">同期全库由 {{ activeTask.planning.priorTotal }} 组变为 {{ activeTask.planning.total }} 组。全库口径 · {{ activeTask.planning.trend }}，共同媒体口径 · {{ activeTask.planning.commonTrend }}。</p>
            <p v-if="activeTask.planning.boundary">依据的局限　{{ activeTask.planning.boundary }}</p>
          <p>{{ activeTask.planning.rationale }}</p>
          <p v-for="gap in activeTask.planning.gaps" :key="gap">{{ gap }}</p>
          <p>{{ activeTask.planning.stop }}</p>
          <ul class="mt-2 list-disc pl-5">
            <li v-for="source in [...activeTask.planning.news,...activeTask.planning.papers,...activeTask.planning.resources]" :key="source.url">
              <a :href="safeExternalUrl(source.url)" target="_blank" rel="noreferrer" class="text-accent hover:underline">{{ source.title }}</a>
            </li>
          </ul>
          <RouterLink class="mt-2 inline-block text-accent hover:underline" :to="{ name:'planning', query:{
            topic: activeTask.planning.lead?.startsWith('insight-') ? undefined : activeTask.planning.topic,
            days:activeTask.planning.days } }">回看最新研判 →</RouterLink>
        </details>
        <div v-if="localTask" class="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <button type="button" class="text-red-700 hover:underline disabled:opacity-50 dark:text-red-400" :disabled="deleting" @click="deleteCurrentTask">
            {{ deleting ? '正在删除…' : '删除当前任务' }}
          </button>
          <p v-if="deleteError" role="alert">{{ deleteError }}</p>
        </div>
        </details>
      </section>

      <section v-if="!IS_STATIC && !localTask" aria-label="召回范围" class="space-y-2 text-sm">
        <div v-if="activeTask.relatedTopics.length" class="flex flex-wrap gap-2">
          <button type="button" :aria-pressed="!related" class="rounded-md border border-stone-300 px-3 py-1.5 dark:border-stone-700"
            :class="!related ? 'border-accent font-medium text-accent' : ''" @click="related = false">只搜主专题</button>
          <button type="button" :aria-pressed="related" class="rounded-md border border-stone-300 px-3 py-1.5 dark:border-stone-700"
            :class="related ? 'border-accent font-medium text-accent' : ''" @click="related = true">扩展到相关专题</button>
        </div>
        <p class="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>检索专题</span>
          <RouterLink v-for="topicId in searchedTopics" :key="topicId"
            :to="{ name: 'ic-technology-topic', params: { topicId } }" class="text-accent hover:underline">
            {{ formalTopics[topicId] || topicId }}
          </RouterLink>
        </p>
      </section>

      <PeerComparison :key="activeTask.id" :task-id="activeTask.id" :related="related"
        @task-loaded="applyTask" @scope-saved="applyTaskText" />
    </template>
  </div>
</template>
