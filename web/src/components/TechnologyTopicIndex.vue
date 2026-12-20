<script setup lang="ts">
import { computed } from 'vue'
import type { TechnologyTopics } from '../api/ic-editor'

const props = defineProps<{ directory: TechnologyTopics }>()
const active = computed(() => props.directory.topics.filter(topic => topic.status === 'active' && !topic.in_directory))
const past = computed(() => props.directory.topics.filter(topic => topic.status === 'history'))
const lastRun = computed(() => props.directory.runs[0])

function topicLink(id: string) {
  return { name: 'ic-technology-topic', params: { topicId: id } }
}
</script>

<template>
  <section id="tracked-topics" class="mt-8 space-y-4 border-t border-stone-200 pt-5 dark:border-stone-800" aria-labelledby="tracked-topic-heading">
    <h3 id="tracked-topic-heading" class="font-serif text-xl font-semibold">跟踪线索（{{ active.length }}）</h3>
    <p v-if="!active.length" class="text-sm text-stone-600 dark:text-stone-300">暂无跟踪专题。</p>
    <p v-if="lastRun?.status === 'failed'" class="text-xs text-stone-600 dark:text-stone-400">最近一次专题整理失败。{{ lastRun.error }}</p>
    <ul v-if="active.length" class="grid gap-3 sm:grid-cols-2">
      <li v-for="topic in active" :key="topic.id" class="min-w-0 rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-800 dark:bg-stone-900">
        <h4 class="font-semibold">{{ topic.name }}</h4>
        <div v-if="topic.latest_event" class="mt-2 min-w-0">
          <p class="text-xs text-stone-600 dark:text-stone-400">{{ topic.latest_event.date }}<template v-if="topic.latest_event.sources[0]"> · {{ topic.latest_event.sources[0] }}</template></p>
          <p class="mt-1 break-words text-sm font-medium leading-6">{{ topic.latest_event.title }}</p>
          <p v-if="topic.latest_event.summary" class="mt-1 line-clamp-2 break-words text-sm leading-6 text-stone-700 dark:text-stone-300">{{ topic.latest_event.summary }}</p>
        </div>
        <p v-if="topic.follow_up" class="mt-2 line-clamp-2 break-words text-sm leading-6 text-stone-600 dark:text-stone-400">{{ topic.follow_up }}</p>
        <p v-if="topic.parent_topics?.length" class="mt-2 flex flex-wrap gap-2 text-xs">
          <span>相关正式专题</span>
          <RouterLink v-for="parent in topic.parent_topics" :key="parent.id" :to="topicLink(parent.id)" class="text-accent hover:underline">{{ parent.name }}</RouterLink>
        </p>
        <RouterLink :to="topicLink(topic.id)" class="mt-2 inline-block text-sm font-medium text-accent hover:underline">{{ topic.evaluation_status === 'partial' ? '查看进展与初步评价 →' : '查看进展记录与出处 →' }}</RouterLink>
      </li>
    </ul>
    <details v-if="past.length" class="rounded-lg border border-stone-200 px-4 py-3 dark:border-stone-800">
      <summary class="cursor-pointer text-sm font-semibold">历史专题（{{ past.length }}）</summary>
      <ul class="mt-2 space-y-2 text-sm">
        <li v-for="topic in past" :key="topic.id">
          <RouterLink :to="topicLink(topic.id)" class="text-accent hover:underline">{{ topic.name }} →</RouterLink>
          <span class="ml-2 text-xs text-stone-600 dark:text-stone-400">最近进展 {{ topic.latest_progress }}</span>
        </li>
      </ul>
    </details>
  </section>
</template>
