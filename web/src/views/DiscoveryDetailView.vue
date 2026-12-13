<script setup lang="ts">
import FormalTopicReview from '../components/FormalTopicReview.vue'
import { openSubject } from '../research-subjects'
import ICRelationPanel from '../components/ICRelationPanel.vue'
import PublicationPeriodBadge from '../components/PublicationPeriodBadge.vue'
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  dateKindLabel, getDiscoveryItem, localTimeLabel, newsGenreLabel,
  publicationLabel, readingBasisLabel, safeExternalUrl, venueLabel,
} from '../api/discovery'
import { readingNotesBasis, sameReadingText, sourceLinkLabel, sourceReading } from '../discovery-content'
import type { DiscoveryItem } from '../discovery-types'
import PersonalLibraryPanel from '../components/PersonalLibraryPanel.vue'
import PaperAuthorship from '../components/PaperAuthorship.vue'

const props = defineProps<{ id: string }>()
const route = useRoute()
const item = ref<DiscoveryItem | null>(null)
const loading = ref(true)
const error = ref('')
let requestNumber = 0
let controller: AbortController | undefined

const listPath = computed(() => {
  const from = route.query.from
  return typeof from === 'string' && /^\/(?:(?:discover|library|explore\/ic))?(?:\?|$)/.test(from)
    ? from : item.value?.content_type === 'news' ? '/discover?content_type=news' : '/discover?content_type=paper'
})
const relevanceLabels: Record<string, string> = {
  pending: '符合收录关键词',
  core: '核心相关', candidate_core: '核心相关候选',
  transferable_method: '方法可迁移', transferable_application: '相关应用',
  related_tool: '相关工具',
}
const relevance = computed(() => relevanceLabels[item.value?.relevance || ''] || '')
const isPaper = computed(() => item.value?.content_type === 'paper')
const externalUrl = computed(() => safeExternalUrl(item.value?.url))
const newsGenre = computed(() => {
  const entry = item.value
  if (!entry || isPaper.value) return ''
  const kind = newsGenreLabel(entry.news_genre)
  if (entry.verification_mode === 'original_page_review') return kind
  return newsGenreLabel(entry.published_source_check?.genre) || kind
})
const readingBasis = computed(() => {
  const entry = item.value
  if (!entry) return ''
  const notes = entry.reading_notes
  if (notes?.points.length) return readingNotesBasis(notes.basis)
  if (isPaper.value) {
    return sourceText.value?.text ? sourceText.value.title : '论文题录'
  }
  const status = entry.published_source_check?.status
  if (status) return readingBasisLabel(status, entry.content_type)
  return sourceText.value?.text ? sourceText.value.title : '标题与来源链接'
})
const sourceNote = computed(() => {
  const note = item.value?.verification_note || ''
  if (/^(公开来源自动采集|由 Crossref 公开元数据采集|题名、作者、摘要与日期读取自 arXiv|收录来源提供的标题和简介)/.test(note)) return ''
  if (note.startsWith('原站题名与日期核对，日期依据') || note.startsWith('题名和可用简介取自原站页面。')) return '题名和发表日期来自原站页面。'
  if (note.startsWith('历史补采；首次发布日期依据原站RSS')) return '首次发表日期取自原站订阅。'
  if (note.startsWith('采集自 imec 官方文章')) return '日期和简介来自 imec 的公开公告。文中进展和计划由 imec 披露。'
  if (note.startsWith('本次人工核对官方站点公开检索摘录或新闻列表')) {
    return note.includes('原始出处为官方列表') ? '题名和日期来自官方列表，出处链接指向该列表。' : '题名和日期来自官方检索摘要或新闻列表。'
  }
  return note
})
const sourceText = computed(() => item.value && sourceReading(item.value))
const intro = computed(() => item.value?.editorial_intro?.trim() || '')
const activeEvent = computed(() => {
  const events = item.value?.event_briefs
  return events?.find(event => event.event_id === route.query.event) || events?.[0]
})
const relatedSources = computed(() => activeEvent.value?.sources.filter(source => source.id !== props.id) || [])
const relatedTopics = computed(() => item.value?.observation_classification?.topics || [])
const quickRead = computed(() => {
  const notes = item.value?.reading_notes
  if (notes?.points.length) {
    const points = notes.points.filter(point => point.text.trim() && !sameReadingText(point.text, intro.value))
    return { title: isPaper.value ? '论文要点' : '报道要点', basis: readingNotesBasis(notes.basis), points }
  }
  const event = activeEvent.value
  if (event) return {
    title: '事件要点',
    basis: '同一事件的关联来源',
    points: [
      { label: '发生了什么', text: event.what_happened },
      { label: '技术看点', text: event.why_it_matters },
      { label: '证据与后续', text: `${event.evidence_stage}。${event.watch_next}` },
    ],
  }
  const review = item.value?.published_source_check
  if (review?.summary) return {
    title: '报道要点',
    basis: readingBasisLabel(review.status),
    points: [
      { label: '主要内容', text: review.summary },
      ...(review.boundary ? [{ label: '结论范围', text: review.boundary }] : []),
    ],
  }
})
const sourceTextRepeatsIntro = computed(() => Boolean(sourceText.value?.text && (
  sameReadingText(sourceText.value.text, intro.value)
  || quickRead.value?.points.some(point => sameReadingText(point.text, sourceText.value?.text || ''))
)))
const sourceLine = computed(() => {
  const entry = item.value
  if (!entry) return []
  const date = entry.published_at || entry.publication_month || entry.publication_year
  return [
    isPaper.value ? venueLabel(entry) || entry.source : entry.source,
    !isPaper.value && entry.verification_mode === 'original_page_review' ? entry.authors?.join('、') : '',
    date ? `${dateKindLabel(entry.date_kind)} ${publicationLabel(entry)}` : '',
    newsGenre.value,
  ].filter(Boolean)
})
const topics = computed(() => item.value?.ic_ai?.topics.length ? item.value.ic_ai.topics : item.value?.topics || [])
const referenceFields = computed(() => {
  const entry = item.value
  if (!entry) return []
  return [
    { label: '采集来源', value: entry.source },
    { label: '收录时间（北京时间）', value: entry.collected_at && localTimeLabel(entry.collected_at) },
    { label: '阅读依据', value: !quickRead.value?.points.length ? readingBasis.value : undefined },
    { label: '稿件类型', value: !isPaper.value && !newsGenre.value ? '来源类型未确认' : undefined },
    { label: '转载情况', value: !isPaper.value && entry.verification_mode !== 'original_page_review'
      && !entry.published_source_check?.genre && /^(硬件)?专业媒体报道$/.test(newsGenre.value) ? '未确认' : undefined },
    { label: '相关性', value: isPaper.value || !entry.observation_classification?.categories.length ? relevance.value : undefined },
    { label: '技术方向', value: entry.observation_classification?.categories.map(category => category.name).join(' · ') },
    { label: '会议年份', value: isPaper.value ? entry.conference_year : undefined },
    { label: '会议 Track', value: isPaper.value ? entry.track : undefined },
    { label: 'DOI', value: isPaper.value ? entry.doi : undefined },
    { label: 'arXiv 标识', value: isPaper.value ? entry.arxiv_id : undefined,
      url: isPaper.value && entry.arxiv_id
        ? `https://arxiv.org/abs/${entry.arxiv_id.split('/').map(encodeURIComponent).join('/')}`
        : undefined },
  ].filter(field => field.value)
})

async function load() {
  const currentRequest = ++requestNumber
  controller?.abort()
  controller = new AbortController()
  loading.value = true
  error.value = ''
  item.value = null
  try {
    const result = await getDiscoveryItem(props.id, controller.signal)
    if (currentRequest === requestNumber) item.value = result
  } catch (cause) {
    if (currentRequest === requestNumber) error.value = cause instanceof Error ? cause.message : '条目加载失败'
  } finally {
    if (currentRequest === requestNumber) loading.value = false
  }
}

watch(() => props.id, () => { void load() }, { immediate: true })
onBeforeUnmount(() => { ++requestNumber; controller?.abort() })
</script>

<template>
  <div>
    <RouterLink :to="listPath" class="inline-block text-sm text-stone-500 hover:text-accent dark:text-stone-400">← {{ listPath.startsWith('/explore/ic') ? '返回技术专题' : listPath==='/' || listPath.startsWith('/?') ? '返回技术观察' : listPath.startsWith('/library') ? '返回我的收藏' : '返回每日发现' }}</RouterLink>
    <p v-if="loading" role="status" class="py-20 text-center text-sm text-stone-400">正在加载资料…</p>
    <div v-else-if="error" role="alert" class="mt-8 border border-red-200 bg-red-50 p-6 dark:border-red-900 dark:bg-red-950/30"><h2 class="font-serif text-xl text-red-800 dark:text-red-300">暂时无法打开这条资料</h2><p class="mt-3 text-sm text-red-600 dark:text-red-400">{{ error }}</p><button type="button" class="mt-4 text-sm text-accent underline underline-offset-4" @click="load">重新读取</button></div>
    <article v-else-if="item" aria-labelledby="discovery-title" class="mt-5">
      <header class="border-b border-stone-200 pb-5 dark:border-stone-800">
        <p class="text-xs font-medium text-stone-600 dark:text-stone-400">{{ isPaper ? '文献' : '新闻' }}</p>
        <h2 id="discovery-title" class="mt-2 break-words font-serif text-2xl font-bold leading-snug text-stone-900 sm:text-3xl dark:text-stone-50">{{ item.title }}</h2>
        <p v-if="sourceLine.length" class="mt-3 break-words text-sm leading-6 text-stone-600 dark:text-stone-400">{{ sourceLine.join(' · ') }}</p>
        <PersonalLibraryPanel :key="item.id" :item="item" :initially-open="route.query.edit==='notes'">
          <a v-if="externalUrl" :href="externalUrl" target="_blank" rel="noopener noreferrer" class="font-medium text-accent underline-offset-4 hover:underline">{{ sourceLinkLabel(item) }} ↗</a>
        </PersonalLibraryPanel>
      </header>

      <p v-if="intro" class="mt-5 max-w-4xl break-words border-l-2 border-accent/50 pl-4 text-base leading-7 text-stone-800 dark:text-stone-200">{{ intro }}</p>

      <section v-if="quickRead?.points.length" class="mt-5" aria-labelledby="reading-notes-title">
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 id="reading-notes-title" class="font-serif text-xl font-bold">{{ quickRead.title }}</h3>
          <p class="text-xs text-stone-600 dark:text-stone-400">{{ quickRead.basis }}</p>
        </div>
        <div class="mt-3 divide-y divide-stone-200 rounded-lg border border-stone-200 bg-white px-4 sm:px-5 dark:divide-stone-800 dark:border-stone-800 dark:bg-stone-900">
          <section v-for="point in quickRead.points" :key="point.label" class="grid gap-1.5 py-3.5 sm:grid-cols-[7rem_minmax(0,1fr)] sm:gap-3">
            <h4 class="text-sm font-semibold leading-7">{{ point.label }}</h4>
            <p class="break-words text-sm leading-7" :class="isPaper && (point.label === '主要发现' || point.label === '作者报告的结果') ? 'font-medium text-stone-900 dark:text-stone-50' : 'text-stone-700 dark:text-stone-300'">{{ point.text }}</p>
          </section>
        </div>
      </section>

      <details v-if="(intro || quickRead?.points.length) && sourceText?.text && !sourceTextRepeatsIntro" class="mt-5 border-b border-stone-200 pb-3 dark:border-stone-800">
        <summary class="cursor-pointer text-sm font-medium">{{ sourceText.title }}</summary>
        <p class="mt-3 whitespace-pre-wrap break-words text-sm leading-7 text-stone-700 dark:text-stone-300">{{ sourceText.text }}</p>
      </details>
      <section v-else-if="!intro && !quickRead?.points.length" class="mt-5">
        <h3 v-if="sourceText?.text" class="font-serif text-xl font-bold">{{ sourceText.title }}</h3>
        <p class="whitespace-pre-wrap break-words text-sm leading-7 text-stone-700 dark:text-stone-300" :class="{ 'mt-3': sourceText?.text }">{{ sourceText?.text || (isPaper ? '当前仅有题录。' : '当前仅有标题和来源信息。') }}</p>
      </section>
      <details v-if="relatedSources.length" class="mt-4 border-b border-stone-200 pb-3 dark:border-stone-800">
        <summary class="cursor-pointer text-sm font-medium">同一事件的其他来源（{{ relatedSources.length }}）</summary>
        <ul class="mt-2 space-y-2 text-sm">
          <li v-for="source in relatedSources" :key="source.id">
            <RouterLink :to="{ name: 'discover-detail', params: { id: source.id }, query: { from: listPath, event: activeEvent?.event_id } }" class="text-accent hover:underline">{{ source.name }}</RouterLink>
          </li>
        </ul>
      </details>

      <div v-if="item.formal_topics" class="mt-5 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
        <span class="font-medium">正式技术专题</span>
        <RouterLink v-for="topic in item.formal_topics" :key="topic.id" :to="{ name: 'ic-technology-topic', params: { topicId: topic.id } }" class="text-accent hover:underline">{{ topic.name }}</RouterLink>
        <span v-if="!item.formal_topics.length">{{ item.formal_topic_review ? '已复核，无适用专题' : '待归类' }}</span>
        <span v-if="item.formal_topic_review" class="text-xs text-stone-600 dark:text-stone-400">{{ item.formal_topic_review.reason }}</span>
        <FormalTopicReview :key="item.id" :item-id="item.id" :selected="item.formal_topics.map(topic => topic.id)"
          :reason="item.formal_topic_review?.reason" @saved="load" />
      </div>
      <section v-if="item.formal_subjects?.length" class="mt-4 space-y-1 text-sm" aria-label="本资料对应主体">
        <h3 class="font-medium">本资料对应主体</h3>
        <RouterLink :to="{ name: 'visit-screening', query: { material: item.id } }"
          class="inline-block text-xs text-accent hover:underline">按这条资料筛选合作对象 →</RouterLink>
        <ul class="space-y-2">
          <li v-for="subject in item.formal_subjects" :key="subject.id">
            <button type="button" class="text-accent hover:underline" @click="openSubject(subject.id)">{{ subject.name }}</button>
            <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ subject.role }}</span>
            <template v-for="paper in subject.citedPapers ?? (subject.citedPaper ? [subject.citedPaper] : [])" :key="paper.url">
              <RouterLink v-if="paper.materialId" :to="{ name:'discover-detail', params:{ id:paper.materialId } }"
                class="ml-2 text-xs text-accent hover:underline">{{ paper.title }}</RouterLink>
              <a v-else :href="safeExternalUrl(paper.url)" target="_blank" rel="noopener noreferrer"
                class="ml-2 text-xs text-accent hover:underline">{{ paper.title }} ↗</a>
            </template>
            <a v-if="subject.evidenceUrl" :href="safeExternalUrl(subject.evidenceUrl)" target="_blank" rel="noopener noreferrer"
              class="ml-2 text-xs text-accent hover:underline">查看一手来源 ↗</a>
          </li>
        </ul>
      </section>
      <div v-if="relatedTopics.length || (topics.length && !item.ic_ai)" class="mt-5 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
        <span class="font-medium text-stone-700 dark:text-stone-300">相关专题</span>
        <template v-if="relatedTopics.length">
          <RouterLink v-for="topic in relatedTopics" :key="topic.id" :to="{ name: 'ic-technology-topic', params: { topicId: topic.id } }" class="text-accent underline-offset-4 hover:underline">{{ topic.name }}<template v-if="topic.status==='paused'">（历史）</template></RouterLink>
        </template>
        <span v-else class="text-stone-600 dark:text-stone-400">{{ topics.join(' · ') }}</span>
      </div>
      <details v-if="isPaper && item.ic_ai" class="mt-5 border-t border-stone-200 pt-3 dark:border-stone-800">
        <summary class="cursor-pointer text-sm font-medium">研究分类</summary>
        <ICRelationPanel :analysis="item.ic_ai" />
      </details>

      <PaperAuthorship v-if="isPaper" :item="item" />
      <details class="mt-5 border-y border-stone-200 py-3 dark:border-stone-800">
        <summary class="cursor-pointer text-sm font-medium">来源信息</summary>
        <p v-if="sourceNote" class="mt-3 whitespace-pre-wrap break-words text-sm leading-7 text-stone-600 dark:text-stone-400">{{ sourceNote }}</p>
        <div v-if="isPaper && item.publication_timing" class="mt-3"><PublicationPeriodBadge :item="item" /></div>
        <dl class="mt-3 grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
          <div v-for="field in referenceFields" :key="field.label">
            <dt class="text-xs text-stone-600 dark:text-stone-400">{{ field.label }}</dt>
            <dd class="mt-1 break-words">
              <a v-if="field.url" :href="field.url" class="text-accent hover:underline" target="_blank" rel="noopener noreferrer">{{ field.value }} ↗</a>
              <template v-else>{{ field.value }}</template>
            </dd>
          </div>
        </dl>
        <ul v-if="item.abstract_provenance?.length" class="mt-3 space-y-1 text-sm text-stone-600 dark:text-stone-400">
          <li v-for="(entry,index) in item.abstract_provenance" :key="index">摘要补充来源 · <a v-if="safeExternalUrl(entry.url)" :href="safeExternalUrl(entry.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ entry.source }}</a><span v-else>{{ entry.source }}</span></li>
        </ul>
      </details>
    </article>
  </div>
</template>
