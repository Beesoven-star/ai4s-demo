<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { requestStandards, type Family, type Milestone, type Standards, type Status } from '../api/standards'
import { IS_STATIC } from '../static-mode'

const statuses: Record<Status, string> = {
  released: '正式发布', draft: '草案', announced: '预告', development: '研发中', generation: '技术代际',
}
const data = ref<Standards | null>(null)
const selected = ref<Family | 'all'>('all')
const section = ref<'updates' | 'events'>('updates')
const requestError = ref(false)
const pageSize = 10
const limit = ref(pageSize)
watch([selected, section], () => { limit.value = pageSize })
const names = computed(() => new Map(data.value?.families.map(family => [family.id, family.name])))
const filters = computed(() => [{ id: 'all' as const, name: '全部' }, ...(data.value?.families ?? [])])
const entries = computed(() => (data.value?.[section.value] ?? []).filter(
  entry => selected.value === 'all' || entry.family === selected.value))
const sourceLabels = computed(() => new Map(data.value?.feeds.map(feed => [feed.id, feed.label]) || []))
const syncLabel = computed(() => {
  if (!data.value) return ''
  if (IS_STATIC) return '公开快照'
  const feeds = data.value.feeds
  const errors = feeds.filter(feed => feed.error).length
  if (errors) return `${errors} 个来源同步异常`
  const complete = feeds.filter(feed => feed.success_at && feed.checked_at === feed.success_at).length
  return complete === feeds.length ? `${complete} 个来源已同步` : `正在检查来源（${complete}/${feeds.length}）`
})
let timer: ReturnType<typeof setInterval> | undefined
let controller: AbortController | undefined
const sources = ref<HTMLElement>()

function isMemory(family: Family) {
  return ['hbm', 'ddr', 'lpddr', 'gddr'].includes(family)
}

function versionLabel(event: Milestone) {
  const name = event.series || names.value.get(event.family)
  if (event.family === 'nvlink') return 'NVLink ' + event.version
  return name + (isMemory(event.family) ? '' : ' ') + event.version.toUpperCase()
}

function documentLabel(event: Milestone) {
  return [event.document, event.edition && 'v' + event.edition].filter(Boolean).join(' · ')
}

function syncTime(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit',
    day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(value))
}

async function refresh() {
  if (controller) return
  controller = new AbortController()
  try {
    data.value = await requestStandards(controller.signal)
    requestError.value = false
  } catch {
    if (!controller.signal.aborted) requestError.value = true
  } finally {
    controller = undefined
  }
}

onMounted(() => {
  void refresh()
  timer = setInterval(() => { if (!IS_STATIC || requestError.value) void refresh() }, 30000)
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
        <div v-if="data" class="muted mt-2 flex flex-wrap gap-x-5 gap-y-1 text-sm tabular-nums">
          <span>最近检查　{{ data.last_checked_at ? syncTime(data.last_checked_at) : '暂无记录' }}</span>
          <span title="首次收录版本或动态的时间">最近新增　{{ data.last_added_at ? syncTime(data.last_added_at) : '暂无记录' }}</span>
        </div>
      </div>
      <button v-if="data" type="button" class="sync-note" @click="sources?.scrollIntoView()">{{ syncLabel }} <span aria-hidden="true">↓</span></button>
    </header>

    <p v-if="requestError" role="status" class="rounded-lg border border-amber-200 px-4 py-3 text-sm dark:border-amber-900">
      暂时无法读取标准进展，页面会自动重试。<template v-if="data">当前显示上次读到的记录。</template>
    </p>
    <p v-else-if="!data" role="status" class="muted py-12 text-center text-sm">正在读取标准进展…</p>

    <template v-if="data">
      <section class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4" aria-label="当前版本">
        <article v-for="standard in data.families" :key="standard.id" class="panel min-w-0 p-4">
          <div class="flex items-center justify-between gap-2">
            <h2 class="text-lg font-semibold">{{ standard.name }}</h2>
            <span v-if="isMemory(standard.id) || standard.id === 'nvlink'" class="muted text-xs">
              {{ standard.id === 'nvlink' ? 'NVIDIA' : 'JEDEC' }}
            </span>
          </div>
          <template v-if="standard.released">
            <div class="mt-2 flex flex-wrap items-center gap-2">
              <a :href="safeExternalUrl(standard.released.url)" class="text-xl font-semibold hover:text-accent hover:underline"
                :aria-label="versionLabel(standard.released) + ' 官方资料'" target="_blank" rel="noopener noreferrer">
                {{ standard.id === 'nvlink' ? '第 ' + standard.released.version + ' 代' : isMemory(standard.id) ? versionLabel(standard.released) : standard.released.version }}
                <span class="text-sm text-accent" aria-hidden="true">↗</span>
              </a>
              <span class="state" :class="standard.released.status">{{ statuses[standard.released.status] }}</span>
            </div>
            <p class="muted mt-1 text-xs leading-5">
              {{ [documentLabel(standard.released), standard.released.date].filter(Boolean).join(' · ') || '厂商互连技术' }}
            </p>
          </template>
          <p v-else class="muted mt-3 text-sm">暂无版本记录</p>
          <a v-if="standard.preview" :href="safeExternalUrl(standard.preview.url)" target="_blank" rel="noopener noreferrer"
            class="source-link mt-3 flex flex-wrap items-center gap-2 border-t border-stone-200 pt-3 text-sm dark:border-stone-700">
            {{ versionLabel(standard.preview) }}
            <span class="state" :class="standard.preview.status">{{ statuses[standard.preview.status] }} {{ standard.preview.revision }}</span>
            <span class="muted text-xs">{{ standard.preview.date }}</span>
          </a>
        </article>
      </section>

      <section class="panel px-4 py-4 sm:px-6" aria-label="标准进展列表">
        <div class="flex flex-wrap items-center justify-between gap-x-5 gap-y-3 border-b border-stone-200 pb-3 dark:border-stone-700">
          <div class="flex gap-5 text-base font-semibold" role="group" aria-label="进展类型">
            <button type="button" :aria-pressed="section === 'updates'" class="tab" @click="section = 'updates'">相关动态</button>
            <button type="button" :aria-pressed="section === 'events'" class="tab" @click="section = 'events'">版本历程</button>
          </div>
          <div class="flex flex-wrap gap-1" role="group" aria-label="标准系列">
            <button v-for="filter in filters" :key="filter.id" type="button" :aria-pressed="selected === filter.id"
              :class="{ 'filter-selected': selected === filter.id }" class="filter" @click="selected = filter.id">{{ filter.name }}</button>
          </div>
        </div>
        <p v-if="!entries.length" class="muted py-5 text-sm">{{ section === 'updates' ? '暂无相关动态。' : '暂无版本记录。' }}</p>
        <ol v-else class="divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="entry in entries.slice(0, limit)" :key="entry.id" class="grid gap-1.5 py-3.5 sm:grid-cols-[6.3rem_minmax(0,1fr)] sm:gap-4">
            <time v-if="entry.date" :datetime="entry.date" class="muted pt-0.5 text-sm tabular-nums">{{ entry.date }}</time>
            <span v-else class="muted pt-0.5 text-sm">日期未公布</span>
            <div class="min-w-0">
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm">
                <template v-if="'status' in entry">
                  <span class="font-semibold">{{ versionLabel(entry) }}</span>
                  <span class="state" :class="entry.status">{{ statuses[entry.status] }} {{ entry.revision }}</span>
                  <span v-if="entry.document" class="muted text-xs">{{ documentLabel(entry) }}</span>
                </template>
                <template v-else>
                  <span class="font-semibold">{{ names.get(entry.family) }}</span>
                  <span class="state development">{{ entry.kind }}</span>
                  <span v-if="entry.document" class="muted text-xs">{{ entry.document }}</span>
                </template>
                <span class="muted text-xs">{{ sourceLabels.get(entry.source) }}</span>
              </div>
              <a :href="safeExternalUrl(entry.url)" target="_blank" rel="noopener noreferrer" class="source-link mt-1 block break-words text-sm leading-6">{{ entry.title }} ↗</a>
            </div>
          </li>
        </ol>
        <button v-if="entries.length > limit" type="button" class="source-link mt-2 text-sm" @click="limit += pageSize">
          查看更多（剩余 {{ entries.length - limit }} 条）
        </button>
      </section>

      <section ref="sources" id="standard-sources" class="panel scroll-mt-4 p-4 sm:p-6" aria-labelledby="standard-source-heading">
        <h2 id="standard-source-heading" class="font-serif text-xl font-bold">官方来源</h2>
        <p v-if="IS_STATIC" class="muted mt-2 text-sm">公开版随数据快照更新。可通过下列链接查看官方公告和规范目录。</p>
        <p v-else class="muted mt-2 text-sm">正常情况下每 6 小时自动核对。来源暂时无法访问时，页面继续展示已收录记录。</p>
        <p v-if="data.snapshot_date && !data.feeds.some(feed => feed.success_at)" class="muted mt-2 text-xs">初始官方快照 · {{ data.snapshot_date }}</p>
        <ul class="mt-3 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="feed in data.feeds" :key="feed.id" class="flex flex-wrap items-start justify-between gap-x-3 gap-y-1 py-3 text-sm">
            <a :href="safeExternalUrl(feed.url)" target="_blank" rel="noopener noreferrer" class="source-link">{{ feed.label }} ↗</a>
            <div class="text-xs">
              <span v-if="feed.error" class="mr-2 text-amber-800 dark:text-amber-200">{{ feed.error }}</span>
              <span v-if="feed.success_at" class="muted">最近同步 {{ syncTime(feed.success_at) }}</span>
              <span v-else class="muted">{{ IS_STATIC ? '暂无同步记录' : '等待首次同步' }}</span>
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
.announced, .development, .generation { @apply bg-stone-100 text-stone-700 dark:bg-stone-700 dark:text-stone-100; }
.tab { @apply border-b-2 border-transparent py-1 text-stone-500 hover:text-accent dark:text-stone-400; }
.tab[aria-pressed="true"] { @apply border-accent text-accent; }
.filter { @apply rounded-md px-2.5 py-1.5 text-sm text-stone-600 hover:bg-stone-100 dark:text-stone-300 dark:hover:bg-stone-700; }
.filter-selected { @apply bg-orange-50 font-semibold text-accent dark:bg-orange-950/40 dark:text-orange-300; }
</style>
