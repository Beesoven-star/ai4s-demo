<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { getTechnologyTopic, type TechnologyEvent, type TechnologyTopicDetail } from '../api/ic-editor'
import { newsGenreLabel, readingBasisLabel, safeExternalUrl } from '../api/discovery'
import { unreadTopicEvents, useTopicFollow } from '../composables/useTopicFollow'
import { topicEvidenceMarkdown } from '../topic-evidence-export'
import TopicEvaluationCard from '../components/TopicEvaluationCard.vue'
import { findSubject, openSubject, subjectKindLabels, subjectsForTopic } from '../research-subjects'
import SubjectName from '../components/SubjectName.vue'
import TopicMaterials from '../components/TopicMaterials.vue'
import { IS_STATIC } from '../static-mode'

const props = defineProps<{ topicId: string }>()
const relatedSubjects = computed(() => subjectsForTopic(props.topicId))
const topic = ref<TechnologyTopicDetail | null>(null)
const error = ref('')
const unreadIds = ref<string[]>([])
const selectingEvidence = ref(false)
const selectedEvents = ref<string[]>([])
const route = useRoute()
const requestedWork = computed(() => typeof route.query.progress === 'string' && route.query.progress.startsWith('evidence-')
  ? route.query.progress : '')
const { followed, seen, error: followError, setFollowed, markViewed } = useTopicFollow(() => props.topicId)
let controller: AbortController | undefined

async function load() {
  controller?.abort()
  const request = new AbortController()
  controller = request
  error.value = ''
  topic.value = null
  try {
    const data = await getTechnologyTopic(props.topicId, request.signal, requestedWork.value)
    if (!request.signal.aborted) topic.value = data
  }
  catch (cause) {
    if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '读取专题失败'
  }
}
watch([() => props.topicId, requestedWork], () => {
  selectingEvidence.value = false
  selectedEvents.value = []
  void load()
}, { immediate: true })
watch([topic, followed], ([record, isFollowed]) => {
  unreadIds.value = []
  if (!record || record.id !== props.topicId || !isFollowed) return
  const timeline = record.events.filter(event => !event.comparison_only)
  unreadIds.value = unreadTopicEvents(timeline, seen.value).map(event => event.id)
  markViewed(timeline)
})
watch([topic, () => route.query.progress], async ([record, progress]) => {
  if (typeof progress !== 'string' || !record?.events.some(event => event.id === progress)) return
  await nextTick()
  if (topic.value !== record || route.query.progress !== progress) return
  const target = document.getElementById(`topic-progress-${progress}`)
  target?.focus({ preventScroll: true })
  target?.scrollIntoView({ block: 'start' })
})

function evidenceUrl(event: TechnologyEvent, sourceId: string) {
  const source = event.sources.find(row => row.id === sourceId)
  return source ? safeExternalUrl(source.url) : undefined
}

function exportEvidence() {
  const current = topic.value
  if (!current) return
  const events = current.events.filter(event => selectedEvents.value.includes(event.id))
  if (!events.length) return
  const file = new Blob([topicEvidenceMarkdown(current, events)], { type: 'text/markdown;charset=utf-8' })
  const url = URL.createObjectURL(file)
  const link = document.createElement('a')
  link.href = url
  link.download = current.name.replace(/[<>:"/\\|?*]/g, '_') + ' - 证据.md'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

onBeforeUnmount(() => controller?.abort())
</script>

<template>
  <div class="mx-auto max-w-4xl">
    <RouterLink :to="{ name: 'ic-exploration', query: { technology: props.topicId, days: route.query.days, category: route.query.category } }" class="text-sm text-accent hover:underline">← 返回专题概览</RouterLink>
    <p v-if="error" role="alert" class="py-8">{{ error }} <button type="button" class="underline" @click="load">重试</button></p>
    <p v-else-if="!topic" role="status" class="py-8 text-sm">正在读取专题…</p>
    <template v-else>
      <header class="mb-6 mt-4 border-b border-stone-300 pb-5 dark:border-stone-700">
        <p class="text-xs text-stone-600 dark:text-stone-400">
          {{ topic.status === 'active' ? '跟踪中' : topic.status === 'history' ? '历史专题' : '已并入' }}
          <template v-if="topic.reviewed_through"> · 整理至 <time :datetime="topic.reviewed_through">{{ topic.reviewed_through }}</time></template>
          <template v-else-if="topic.latest_progress"> · 最近进展 {{ topic.latest_progress }}</template>
        </p>
        <div class="mt-2 flex flex-wrap items-center justify-between gap-4">
          <h2 class="min-w-0 break-words font-serif text-3xl font-bold sm:text-4xl">{{ topic.name }}</h2>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm">
            <RouterLink v-if="topic.formal" :to="{ name: 'planning', query: { topic: props.topicId } }" class="text-accent hover:underline">查看攻关建议</RouterLink>
            <RouterLink v-if="!IS_STATIC && topic.status === 'active'" :to="{ name: 'visit-screening', query: { topic: props.topicId, question: topic.question || undefined } }" class="text-accent hover:underline">找相关团队与议题</RouterLink>
            <RouterLink v-if="!IS_STATIC && ['rtl', 'hbm'].includes(props.topicId)"
              :to="{ name: 'task-matching', params: { taskId: props.topicId } }" class="text-accent hover:underline">查看任务匹配</RouterLink>
            <button type="button" :aria-pressed="followed" aria-label="关注专题"
              class="rounded-md border px-4 py-2 font-medium transition-colors"
              :class="followed ? 'border-accent text-accent hover:bg-orange-50 dark:hover:bg-orange-950/40' : 'border-transparent bg-accent text-white hover:opacity-90'"
              @click="setFollowed(!followed, topic.events)">{{ followed ? '已关注' : '关注专题' }}</button>
            <RouterLink v-if="followed" :to="{ name: 'library' }" class="text-accent hover:underline">我的关注 →</RouterLink>
          </div>
        </div>
        <p v-if="followError" role="alert" class="mt-2 text-sm text-red-700 dark:text-red-400">{{ followError }}</p>
        <RouterLink v-if="topic.merged_into" :to="{ name: 'ic-technology-topic', params: { topicId: topic.merged_into } }"
          class="mt-3 inline-block text-sm text-accent hover:underline">前往合并后的专题 →</RouterLink>
        <p v-if="topic.question?.trim()" class="mt-3 text-sm font-medium leading-6">{{ topic.question }}</p>
        <details v-if="topic.overview?.trim() || topic.follow_up?.trim()" class="mt-3 text-sm">
          <summary class="w-fit cursor-pointer text-accent">研究范围与待验证事项</summary>
          <p v-if="topic.overview?.trim()" class="mt-2 break-words leading-7 text-stone-700 dark:text-stone-300">{{ topic.overview }}</p>
          <p v-if="topic.follow_up?.trim()" class="mt-2 break-words leading-7 text-stone-700 dark:text-stone-300"><strong class="mr-2 font-medium">待验证</strong>{{ topic.follow_up }}</p>
        </details>
        <details v-if="topic.evaluation" class="mt-3 text-sm">
          <summary class="w-fit cursor-pointer text-accent">查看技术评价</summary>
          <TopicEvaluationCard :evaluation="topic.evaluation" />
        </details>
      </header>
      <TopicMaterials v-if="topic.formal && !IS_STATIC" :topic-id="props.topicId" />
      <p v-if="topic.parent_topics?.length" class="mb-5 flex flex-wrap gap-2 text-sm">
        <span>相关正式专题</span>
        <RouterLink v-for="parent in topic.parent_topics" :key="parent.id" :to="{name:'ic-technology-topic', params:{topicId:parent.id}}"
          class="text-accent hover:underline">{{ parent.name }}</RouterLink>
      </p>
      <section v-if="relatedSubjects.length && (!topic.formal || IS_STATIC)" aria-labelledby="topic-subjects" class="mb-6">
        <h3 id="topic-subjects" class="font-serif text-xl font-bold">相关国内主体</h3>
        <ul class="mt-2 flex flex-wrap gap-2">
          <li v-for="subject in relatedSubjects" :key="subject.id">
            <button type="button" class="rounded-md border border-stone-300 px-3 py-1.5 text-left text-sm text-accent hover:underline dark:border-stone-700"
              @click="openSubject(subject.id)">
              {{ subject.name }} <span class="ml-1 text-xs text-stone-600 dark:text-stone-400">{{ subjectKindLabels[subject.kind] }}</span>
            </button>
          </li>
        </ul>
      </section>
      <section aria-labelledby="topic-events">
        <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h3 id="topic-events" class="font-serif text-xl font-bold">进展与出处</h3>
            <p v-if="topic.events.length" class="text-sm text-stone-600 dark:text-stone-400">{{ topic.events.length }} 条</p>
          </div>
          <button v-if="topic.events.length" type="button" :aria-expanded="selectingEvidence" aria-controls="topic-evidence-controls"
            class="rounded-md border border-stone-300 px-3 py-1.5 text-sm text-accent dark:border-stone-700"
            @click="selectingEvidence = !selectingEvidence">{{ selectingEvidence ? '取消导出' : '导出证据' }}</button>
        </div>
        <div v-show="selectingEvidence" id="topic-evidence-controls" class="mb-3 flex flex-wrap items-center gap-3 text-sm">
          <span aria-live="polite">已选 {{ selectedEvents.length }} 条</span>
          <button type="button" class="text-accent hover:underline" @click="selectedEvents = topic.events.map(event => event.id)">全选</button>
          <button v-if="selectedEvents.length" type="button" class="text-accent hover:underline" @click="selectedEvents = []">清空</button>
          <button type="button" class="rounded-md bg-accent px-3 py-1.5 text-white disabled:opacity-50"
            :disabled="!selectedEvents.length" @click="exportEvidence">下载 Markdown</button>
        </div>
        <p v-if="!topic.events.length" class="text-sm text-stone-600 dark:text-stone-400">暂无进展</p>
        <ol v-else class="divide-y divide-stone-200 rounded-lg border border-stone-200 bg-white dark:divide-stone-800 dark:border-stone-800 dark:bg-stone-900">
          <li v-for="event in topic.events" :id="'topic-progress-' + event.id" :key="event.id" tabindex="-1"
            class="scroll-mt-4 p-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent sm:p-5">
            <p class="text-xs text-stone-600 dark:text-stone-400"><time :datetime="event.date">{{ event.date }}</time><span v-if="unreadIds.includes(event.id)" class="ml-2 font-semibold text-accent">新进展</span><span v-if="event.comparison_only" class="ml-2">研判成果</span></p>
            <label v-if="selectingEvidence" class="mt-2 inline-flex items-center gap-2 text-sm text-stone-700 dark:text-stone-300">
              <input v-model="selectedEvents" type="checkbox" :value="event.id" :aria-label="'导出：' + event.title">纳入导出
            </label>
            <h4 class="mt-1 break-words font-semibold">{{ event.title }}</h4>
            <div v-if="event.subjects?.length" class="mt-1 flex flex-wrap gap-2 text-sm">
              <template v-for="id in event.subjects" :key="id">
                <button v-if="findSubject(id)" type="button" class="text-accent hover:underline" @click="openSubject(id)">{{ findSubject(id)?.name }}</button>
              </template>
            </div>
            <p v-if="event.stage" class="mt-1 text-sm font-medium text-stone-700 dark:text-stone-300">{{ event.stage }}</p>
            <p v-if="event.summary" class="mt-2 text-sm leading-7 text-stone-700 dark:text-stone-300">{{ event.summary }}</p>
            <p v-if="event.boundary" class="mt-1 text-sm leading-6 text-stone-600 dark:text-stone-400">{{ event.boundary }}</p>
            <ol v-if="event.stage_changes?.length" aria-label="阶段变化" class="mt-3 space-y-3 border-l-2 border-accent pl-3">
              <li v-for="change in event.stage_changes" :key="change.id">
                <p class="text-xs text-stone-600 dark:text-stone-400"><time :datetime="change.date">{{ change.date }}</time> · {{ change.from_stage }} → {{ change.to_stage }}</p>
                <p v-if="change.summary" class="mt-1 text-sm leading-6">{{ change.summary }}</p>
                <p v-if="change.boundary" class="text-xs leading-5 text-stone-600 dark:text-stone-400">{{ change.boundary }}</p>
                <details class="mt-1 text-xs leading-5">
                  <summary class="w-fit cursor-pointer text-accent">查看阶段变化依据</summary>
                  <blockquote class="mt-1 break-words">{{ change.evidence }}</blockquote>
                  <a v-if="evidenceUrl(event, change.source_id)" :href="evidenceUrl(event, change.source_id)"
                    target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">打开来源 ↗</a>
                </details>
              </li>
            </ol>
            <ul class="mt-2 space-y-1 text-xs leading-5" aria-label="相关报道和文献">
              <li v-for="source in event.sources" :key="source.id">
                <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="break-words text-accent hover:underline">{{ source.title }} ↗</a>
                <span v-else>{{ source.title }}</span>
                <div v-if="source.organization || source.author || source.authors?.length || source.affiliations?.length" class="flex flex-wrap gap-x-2">
                  <SubjectName v-for="name in [...new Set([...(source.affiliations || []), ...(source.organization ? [source.organization] : [])])]"
                    :key="name" :name="name" :context="'material:' + source.id" />
                  <SubjectName v-for="name in [...new Set(source.authors || (source.author ? [source.author] : []))]"
                    :key="name" :name="name" :context="'material:' + source.id" kind="person" />
                </div>
                <span class="ml-2 text-stone-600 dark:text-stone-400">{{ source.source }}<template v-if="source.published_at"> · {{ source.published_at }}</template><template v-if="readingBasisLabel(source.reading_basis, source.content_type)"> · {{ readingBasisLabel(source.reading_basis, source.content_type) }}</template><template v-if="newsGenreLabel(source.news_genre)"> · {{ newsGenreLabel(source.news_genre) }}</template></span>
                <details v-if="source.verified_excerpt" class="mt-1">
                  <summary class="w-fit cursor-pointer text-accent">查看所引片段</summary>
                  <blockquote class="mt-1 break-words leading-5 text-stone-600 dark:text-stone-400">{{ source.verified_excerpt }}</blockquote>
                </details>
              </li>
            </ul>
          </li>
        </ol>
      </section>
    </template>
  </div>
</template>
