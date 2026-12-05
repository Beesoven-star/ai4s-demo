<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { analysisRequest, evidenceQualityLabels, type QuestionFollowupResponse, type SavedResearchQuestion } from '../api/analysis'
import { localTimeLabel, safeExternalUrl } from '../api/discovery'
import ResearchQuestionFollowup from '../components/ResearchQuestionFollowup.vue'
import { IS_STATIC } from '../static-mode'

const route = useRoute()
const questions = ref<SavedResearchQuestion[]>([])
const loading = ref(true)
const error = ref('')
const followup = ref<QuestionFollowupResponse>()
const followupError = ref(false)
let polling: ReturnType<typeof setInterval> | undefined
let alive = true
let checking = false

async function load() {
  loading.value = true
  error.value = ''
  try {
    questions.value = await analysisRequest<SavedResearchQuestion[]>('/questions')
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '暂时无法读取在研问题'
  } finally {
    loading.value = false
  }
}

async function refreshFollowup() {
  if (checking) return
  checking = true
  try {
    const response = await analysisRequest<QuestionFollowupResponse>('/questions/follow-up')
    if (alive) {
      followup.value = response
      followupError.value = false
    }
  } catch {
    if (alive) followupError.value = true
  } finally {
    checking = false
  }
}

function refreshVisibleFollowup() {
  if (!document.hidden) void refreshFollowup()
}

function sourceQuotes(question: SavedResearchQuestion, ref: string) {
  return [...new Set([...question.question.evidence, ...question.motivation.evidence]
    .filter(evidence => evidence.source_id === ref && evidence.quote)
    .map(evidence => evidence.quote))]
}

function sourceLabel(source: SavedResearchQuestion['sources'][number]) {
  const kind = source.content_type === 'news' ? '新闻' : source.content_type === 'paper'
    ? (source.venue_type === 'preprint' ? '预印本' : '文献') : ''
  const quality = source.evidence_quality ? evidenceQualityLabels[source.evidence_quality] : ''
  return [kind, source.source, source.published_at, quality].filter(Boolean).join(' · ')
}

watch([questions, () => route.query.question], ([, id]) => {
  if (typeof id === 'string') document.getElementById(`research-question-${id}`)?.scrollIntoView({ block: 'nearest' })
}, { flush: 'post' })

onMounted(() => {
  void load()
  void refreshFollowup()
  polling = setInterval(refreshVisibleFollowup, 60000)
  document.addEventListener('visibilitychange', refreshVisibleFollowup)
})
onBeforeUnmount(() => {
  alive = false
  clearInterval(polling)
  document.removeEventListener('visibilitychange', refreshVisibleFollowup)
})
</script>

<template>
  <div class="space-y-6">
    <header>
      <h1 class="font-serif text-3xl font-bold tracking-tight sm:text-4xl">在研问题</h1>
      <p class="mt-2 text-sm text-stone-600 dark:text-stone-300">从相关性分析中收录的问题。新颖性与可行性待验证。</p>
      <p v-if="IS_STATIC" class="mt-2 text-sm text-stone-600 dark:text-stone-300">问题保存在当前浏览器。后续资料随公开文献和新闻快照更新。</p>
    </header>

    <p v-if="loading" class="py-10 text-sm text-stone-600 dark:text-stone-300" role="status">正在读取在研问题…</p>
    <div v-else-if="error" class="rounded-lg border border-stone-200 p-5 dark:border-stone-800" role="alert">
      <p class="text-sm">{{ error }}</p>
      <button type="button" class="mt-3 text-sm text-accent underline" @click="load">重新加载</button>
    </div>
    <div v-else-if="!questions.length" class="rounded-lg border border-stone-200 p-6 dark:border-stone-800">
      <p class="text-sm text-stone-600 dark:text-stone-300">尚未收录在研问题。可在已完成的分析报告里选择「加入在研问题」。</p>
      <router-link to="/analysis" class="mt-3 inline-block text-sm text-accent underline">前往相关性分析</router-link>
    </div>

    <ol v-else class="space-y-4">
      <li v-for="item in questions" :id="`research-question-${item.run_id}`" :key="item.run_id" class="scroll-mt-5">
        <details :open="item.run_id === route.query.question || questions.length === 1"
          class="rounded-xl border border-stone-200 bg-white p-5 dark:border-stone-700 dark:bg-stone-800 sm:p-6">
          <summary class="cursor-pointer font-serif text-lg font-semibold leading-relaxed">{{ item.question.text }}</summary>
          <div class="mt-4 flex flex-wrap items-baseline gap-x-4 gap-y-1 text-xs">
            <time :datetime="item.saved_at" class="text-stone-600 dark:text-stone-300">收录于 {{ localTimeLabel(item.saved_at) }}</time>
            <router-link :to="{ name: 'research-analysis', query: { run: item.run_id } }" class="text-accent underline">
              原报告 · {{ item.report_title }}
            </router-link>
          </div>
          <section class="mt-5">
            <h2 class="font-semibold">为什么值得探索</h2>
            <p class="mt-2 whitespace-pre-wrap text-sm leading-7">{{ item.motivation.text }}</p>
          </section>
          <div class="mt-5 grid gap-5 sm:grid-cols-2">
            <section>
              <h2 class="font-semibold">探索路径</h2>
              <ol class="mt-2 list-decimal space-y-1 pl-5 text-sm leading-7">
                <li v-for="(step, index) in item.approach" :key="index">{{ step }}</li>
              </ol>
            </section>
            <section>
              <h2 class="font-semibold">如何验证</h2>
              <ol class="mt-2 list-decimal space-y-1 pl-5 text-sm leading-7">
                <li v-for="(step, index) in item.validation" :key="index">{{ step }}</li>
              </ol>
            </section>
          </div>
          <section v-if="item.sources.length" class="mt-5 border-t border-stone-200 pt-4 dark:border-stone-700">
            <h2 class="font-semibold">引用资料</h2>
            <ul class="mt-3 space-y-4">
              <li v-for="source in item.sources" :key="source.ref" class="text-sm">
                <p><span class="mr-2 text-xs text-accent">{{ source.ref }}</span>{{ source.title }}</p>
                <div class="mt-1 flex flex-wrap gap-3 text-xs">
                  <span class="text-stone-600 dark:text-stone-300">{{ sourceLabel(source) }}</span>
                  <router-link :to="{ name: 'discover-detail', params: { id: source.id } }" class="text-accent underline">资料详情</router-link>
                  <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="text-accent underline">原始出处 ↗</a>
                </div>
                <blockquote v-for="quote in sourceQuotes(item, source.ref)" :key="quote" class="mt-2 border-l-2 border-stone-200 pl-3 text-xs leading-6 dark:border-stone-700">{{ quote }}</blockquote>
              </li>
            </ul>
          </section>
          <details v-if="item.limitations?.length" class="mt-4 text-sm text-stone-600 dark:text-stone-300">
            <summary class="cursor-pointer font-medium">原报告的分析局限</summary>
            <ul class="mt-2 list-disc space-y-1 pl-5 leading-6">
              <li v-for="(limitation, index) in item.limitations" :key="index">{{ limitation }}</li>
            </ul>
          </details>
          <ResearchQuestionFollowup :data="followup?.questions[item.run_id]" :lookback-days="followup?.lookback_days" :error="followupError" />
        </details>
      </li>
    </ol>
  </div>
</template>
