<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ObservationPeriod, PublicationVersion } from '../api/observation-archive'

const props = defineProps<{
  editions: ObservationPeriod[]
  versions?: Pick<PublicationVersion, 'id' | 'title' | 'published_at'>[]
  selectedDay: string
  selectedVersion?: string | null
  latestDay?: string
  weekly?: boolean
}>()

const today = computed(() => !props.weekly && props.selectedDay === props.latestDay)
const periods = computed(() => props.weekly ? props.editions : props.editions.filter(edition => edition.date !== props.latestDay))
const DAILY_PAGE_SIZE = 7
const page = ref(1)
const pageCount = computed(() => props.weekly ? 1 : Math.max(1, Math.ceil(periods.value.length / DAILY_PAGE_SIZE)))
const selectedPage = computed(() => {
  if (props.weekly || today.value) return 1
  const index = periods.value.findIndex(edition => edition.date === props.selectedDay)
  return index < 0 ? 1 : Math.floor(index / DAILY_PAGE_SIZE) + 1
})
const visiblePeriods = computed(() => {
  if (pageCount.value === 1) return periods.value
  const start = (page.value - 1) * DAILY_PAGE_SIZE
  return periods.value.slice(start, start + DAILY_PAGE_SIZE)
})

// A background refresh replaces the editions array. Keep the page the reader
// is browsing unless the selected report changes or moves to another page.
watch([() => props.selectedDay, selectedPage], ([, target]) => { page.value = target }, { immediate: true })
watch(pageCount, count => { page.value = Math.min(page.value, count) })

function reportLink(day?: string, version?: string) {
  return {
    name: 'home',
    query: props.weekly ? { day } : { view: 'daily', day, version },
  }
}
</script>

<template>
  <nav class="min-w-0 border-t-2 border-accent pt-3" aria-labelledby="observation-archive-title">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 id="observation-archive-title" class="font-serif text-xl font-bold">{{ weekly ? '往期周报' : '往期每日观察' }}</h3>
      <div v-if="pageCount > 1" role="group" aria-label="往期日报分页"
        class="inline-flex items-center rounded-md border border-stone-200 bg-white text-xs dark:border-stone-700 dark:bg-stone-900">
        <button type="button" :disabled="page === 1" class="h-8 rounded-l-md px-2 enabled:hover:text-accent disabled:opacity-40"
          @click="page--">上一页</button>
        <select v-model.number="page" aria-label="往期日报页码"
          class="h-8 cursor-pointer border-x border-stone-200 bg-white pl-1.5 text-center tabular-nums dark:border-stone-700 dark:bg-stone-900">
          <option v-for="number in pageCount" :key="number" :value="number">{{ number }} / {{ pageCount }}</option>
        </select>
        <button type="button" :disabled="page === pageCount" class="h-8 rounded-r-md px-2 enabled:hover:text-accent disabled:opacity-40"
          @click="page++">下一页</button>
        <span class="sr-only" aria-live="polite">第 {{ page }} 页，共 {{ pageCount }} 页，{{ periods.length }} 期</span>
      </div>
    </div>
    <RouterLink v-if="latestDay && selectedDay !== latestDay" :to="reportLink()" class="mt-2 inline-block text-sm text-accent hover:underline">
      {{ weekly ? '返回最新一期 →' : '返回今日 →' }}
    </RouterLink>
    <ul v-if="periods.length" class="mt-2 divide-y divide-stone-200 dark:divide-stone-800">
      <li v-for="edition in visiblePeriods" :key="edition.date">
        <RouterLink :to="reportLink(edition.date)" :aria-current="edition.date===selectedDay ? 'page' : undefined"
          class="block py-3 hover:text-accent" :class="edition.date===selectedDay ? 'text-accent' : ''">
          <span class="block text-xs tabular-nums text-stone-600 dark:text-stone-400">{{ edition.date_from && edition.date_from !== edition.date ? edition.date_from + ' 至 ' + edition.date : edition.date }}</span>
          <span class="mt-1 block break-words text-sm font-medium leading-6">{{ edition.title }}</span>
        </RouterLink>
      </li>
    </ul>
    <p v-else class="mt-2 text-sm text-stone-500">暂无往期记录</p>
    <details v-if="today && versions?.length" :key="selectedDay" open class="mt-4 border-t border-stone-200 pt-3 text-sm dark:border-stone-800">
      <summary class="cursor-pointer font-medium">今日发布（{{ versions.length }}）</summary>
      <ul class="mt-1 space-y-2">
        <li v-for="(row, index) in versions" :key="row.id">
          <RouterLink :to="reportLink(selectedDay, row.id)" :aria-current="selectedVersion===row.id ? 'page' : undefined"
            class="block break-words leading-6 text-accent hover:underline">
            <span class="block">{{ row.title }}</span>
            <span class="block text-xs tabular-nums text-stone-600 dark:text-stone-400">{{ row.published_at ? row.published_at.slice(0,16).replace('T',' ') : '原始版本' }}<template v-if="index===0"> · 最新版</template></span>
          </RouterLink>
        </li>
      </ul>
    </details>
  </nav>
</template>

