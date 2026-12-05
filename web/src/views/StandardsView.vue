<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'

type Family = 'ucie' | 'pcie' | 'hbm' | 'ddr'
type Status = 'released' | 'draft' | 'announced' | 'development'
interface Milestone {
  id: string; family: Family; version: string; status: Status; revision: string
  date: string; title: string; url: string; source: string
  document?: string; series?: string; edition?: string
}
interface Standard {
  id: Family; name: string; released: Milestone | null; preview: Milestone | null
}
interface Feed {
  id: string; label: string; url: string
  checked_at?: string | null; success_at?: string | null; error?: string | null
}
interface Standards { families: Standard[]; events: Milestone[]; feeds: Feed[]; snapshot_date: string | null }

const statuses: Record<Status, string> = { released: '正式发布', draft: '草案', announced: '预告', development: '研发中' }
const names = { ucie: 'UCIe', pcie: 'PCIe', hbm: 'HBM', ddr: 'DDR' } satisfies Record<Family, string>
const filters = [{ id: 'all', name: '全部' } as const,
  ...(Object.keys(names) as Family[]).map(id => ({ id, name: names[id] }))]
const data = ref<Standards | null>(null)
const selected = ref<Family | 'all'>('all')
const requestError = ref(false)
const milestones = computed(() => data.value?.events.filter(event => selected.value === 'all' || event.family === selected.value) ?? [])
const sourceLabels = computed(() => new Map(data.value?.feeds.map(feed => [feed.id, feed.label]) || []))
const syncLabel = computed(() => {
  if (!data.value) return ''
  const feeds = data.value.feeds
  const successful = feeds.filter(feed => feed.success_at && !feed.error).length
  const errors = feeds.filter(feed => feed.error).length
  if (errors) return `${errors} 个来源本轮同步未完成`
  return successful === feeds.length ? '官方来源已同步' : '正在检查官方来源'
})
let timer: ReturnType<typeof setInterval> | undefined
let controller: AbortController | undefined

function isMemory(family: Family) {
  return family === 'hbm' || family === 'ddr'
}

function versionLabel(event: Milestone) {
  if (isMemory(event.family)) {
    return (event.series || names[event.family]) + event.version.replace(/e$/, 'E')
  }
  return `${names[event.family]} ${event.version}`
}

function documentLabel(event: Milestone) {
  return [event.document, event.edition && 'v' + event.edition].filter(Boolean).join(' · ')
}

function syncTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value))
}

async function refresh() {
  if (controller) return
  controller = new AbortController()
  try {
    const response = await fetch('/api/standards', { cache: 'no-store', signal: controller.signal })
    if (!response.ok) throw new Error('Standards are temporarily unavailable')
    data.value = await response.json() as Standards
    requestError.value = false
  } catch {
    if (!controller.signal.aborted) requestError.value = true
  } finally {
    controller = undefined
  }
}

onMounted(() => {
  void refresh()
  timer = setInterval(refresh, 30000)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  controller?.abort()
})
</script>

<template>
  <div class="space-y-6">
    <header class="flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 class="font-serif text-3xl font-bold tracking-tight sm:text-4xl">标准进展</h1>
        <p class="muted mt-2 text-sm">UCIe、PCIe 和 JEDEC HBM、DDR 的正式规范、公开草案及历史进展。</p>
      </div>
      <a v-if="data" href="#standard-sources" class="sync-note">{{ syncLabel }} <span aria-hidden="true">↓</span></a>
    </header>

    <p v-if="requestError" role="status" class="rounded-lg border border-amber-200 px-4 py-3 text-sm dark:border-amber-900">
      暂时无法读取同步状态，页面会自动重试。<template v-if="data">当前显示上次读到的记录。</template>
    </p>
    <p v-else-if="!data" role="status" class="muted py-12 text-center text-sm">正在读取标准进展…</p>

    <template v-if="data">
      <div class="grid gap-4 sm:grid-cols-2" aria-label="当前版本">
        <article v-for="standard in data.families" :key="standard.id" class="panel flex min-w-0 flex-col p-5 sm:p-6">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex items-baseline gap-2">
              <h2 class="font-serif text-2xl font-bold">{{ standard.name }}</h2>
              <span v-if="isMemory(standard.id)" class="muted text-xs">JEDEC</span>
            </div>
            <span v-if="standard.released" class="state released">正式发布</span>
          </div>
          <template v-if="standard.released">
            <p class="muted mt-4 text-xs">最新正式版</p>
            <p class="mt-1 text-4xl font-semibold tracking-tight tabular-nums">{{ isMemory(standard.id) ? versionLabel(standard.released) : standard.released.version }}</p>
            <p v-if="standard.released.document" class="muted mt-2 text-sm">{{ documentLabel(standard.released) }}</p>
            <div class="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
              <time :datetime="standard.released.date" class="muted">{{ standard.released.date }}</time>
              <a :href="safeExternalUrl(standard.released.url)" target="_blank" rel="noopener noreferrer" class="source-link">查看官方发布 ↗</a>
            </div>
          </template>
          <p v-else class="muted mt-4 text-sm">暂未收录正式版本。</p>
          <div v-if="standard.preview" class="mt-5 rounded-lg border border-stone-200 bg-stone-50 p-4 dark:border-stone-700 dark:bg-stone-900">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="font-semibold">{{ versionLabel(standard.preview) }}</h3>
              <span class="state" :class="standard.preview.status">{{ statuses[standard.preview.status] }}{{ standard.preview.revision ? ' ' + standard.preview.revision : '' }}</span>
            </div>
            <div class="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs">
              <time v-if="standard.preview.date" :datetime="standard.preview.date" class="muted">{{ standard.preview.date }}</time>
              <span v-else class="muted">官网未标注日期</span>
              <a :href="safeExternalUrl(standard.preview.url)" target="_blank" rel="noopener noreferrer" class="source-link">查看官方进展 ↗</a>
            </div>
          </div>
        </article>
      </div>

      <section class="panel p-4 sm:p-6" aria-labelledby="standard-timeline">
        <div class="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 id="standard-timeline" class="font-serif text-xl font-bold">历史进展</h2>
          <div class="flex flex-wrap gap-1 rounded-lg bg-stone-100 p-1 dark:bg-stone-900" aria-label="标准系列">
            <button v-for="filter in filters" :key="filter.id" type="button" :aria-pressed="selected === filter.id"
              :class="{ 'filter-selected': selected === filter.id }" class="filter" @click="selected = filter.id">{{ filter.name }}</button>
          </div>
        </div>
        <p v-if="!milestones.length" class="muted py-5 text-sm">暂无官方版本记录。</p>
        <ol v-else class="divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="event in milestones" :key="event.id" class="grid gap-1.5 py-3.5 sm:grid-cols-[6.3rem_minmax(0,1fr)] sm:gap-4">
            <time v-if="event.date" :datetime="event.date" class="muted pt-0.5 text-sm tabular-nums">{{ event.date }}</time>
            <span v-else class="muted pt-0.5 text-sm">日期未公布</span>
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-semibold">{{ versionLabel(event) }}</span>
                <span class="state" :class="event.status">{{ statuses[event.status] }}{{ event.revision ? ' ' + event.revision : '' }}</span>
                <span v-if="event.document" class="muted text-xs">{{ documentLabel(event) }}</span>
              </div>
              <a :href="safeExternalUrl(event.url)" target="_blank" rel="noopener noreferrer" class="source-link mt-1 block break-words text-sm">{{ event.title }} ↗</a>
              <p class="muted mt-1 text-xs">{{ sourceLabels.get(event.source) }}</p>
            </div>
          </li>
        </ol>
      </section>

      <section id="standard-sources" class="panel scroll-mt-4 p-4 sm:p-6" aria-labelledby="standard-source-heading">
        <h2 id="standard-source-heading" class="font-serif text-xl font-bold">官方来源</h2>
        <p class="muted mt-2 text-sm">正常情况下每 6 小时自动核对。来源暂时无法访问时，页面继续展示已收录记录。</p>
        <p v-if="data.snapshot_date && !data.feeds.some(feed => feed.success_at)" class="muted mt-2 text-xs">初始官方快照 · {{ data.snapshot_date }}</p>
        <ul class="mt-3 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="feed in data.feeds" :key="feed.id" class="flex flex-wrap items-start justify-between gap-x-3 gap-y-1 py-3 text-sm">
            <a :href="safeExternalUrl(feed.url)" target="_blank" rel="noopener noreferrer" class="source-link">{{ feed.label }} ↗</a>
            <div class="text-xs">
              <span v-if="feed.error" class="mr-2 text-amber-800 dark:text-amber-200">{{ feed.error }}</span>
              <span class="muted">{{ feed.success_at ? `最近同步 ${syncTime(feed.success_at)}` : '等待首次自动同步' }}</span>
            </div>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>

<style scoped>
.panel { @apply rounded-xl border border-stone-200 bg-white shadow-sm dark:border-stone-700 dark:bg-stone-800; }
.muted { @apply text-stone-600 dark:text-stone-300; }
.source-link { @apply text-accent underline-offset-4 hover:underline; }
.sync-note { @apply rounded-md border border-stone-200 px-3 py-1.5 text-xs text-stone-600 hover:bg-stone-100 dark:border-stone-700 dark:text-stone-300 dark:hover:bg-stone-800; }
.state { @apply inline-flex rounded-md px-2 py-0.5 text-xs font-medium; }
.released { @apply bg-emerald-50 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-200; }
.draft { @apply bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-100; }
.announced, .development { @apply bg-stone-100 text-stone-700 dark:bg-stone-700 dark:text-stone-100; }
.filter { @apply rounded-md px-3 py-1.5 text-sm text-stone-600 hover:text-stone-900 dark:text-stone-300 dark:hover:text-white; }
.filter-selected { @apply bg-white font-semibold text-stone-900 shadow-sm dark:bg-stone-700 dark:text-white; }
</style>
