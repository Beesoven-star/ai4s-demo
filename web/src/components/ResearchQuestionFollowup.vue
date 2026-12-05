<script setup lang="ts">
import { computed } from 'vue'
import type { QuestionFollowup } from '../api/analysis'
import { safeExternalUrl } from '../api/discovery'

const props = defineProps<{ data?: QuestionFollowup; lookbackDays?: number; error: boolean }>()
const groups = computed(() => [
  { name: '收录后新增', items: props.data?.new || [] },
  { name: `收录前 ${props.lookbackDays} 天的补充资料`, items: props.data?.recent || [] },
].filter(group => group.items.length))
</script>

<template>
  <section class="mt-5 border-t border-stone-200 pt-4 dark:border-stone-700" aria-label="后续资料">
    <h2 class="font-semibold">后续资料</h2>
    <p v-if="error" class="mt-2 text-sm text-stone-600 dark:text-stone-300" role="status">
      {{ data ? '暂时无法检查新资料，当前显示上次匹配的结果。' : '暂时无法匹配后续资料，稍后自动重试。' }}
    </p>
    <p v-else-if="!data" class="mt-2 text-sm text-stone-600 dark:text-stone-300" role="status">正在匹配文献和新闻…</p>
    <template v-if="data">
      <p v-if="!data.new.length" class="mt-2 text-sm text-stone-600 dark:text-stone-300">
        {{ data.new_examined ? '收录这个问题之后，暂未匹配到新的文献或新闻。' : '收录这个问题之后，资料库还没有新的入库记录。' }}
      </p>
      <div v-for="group in groups" :key="group.name" class="mt-4">
        <h3 class="text-sm font-medium">{{ group.name }}</h3>
        <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="item in group.items" :key="item.id" class="py-3 text-sm">
            <router-link :to="{ name: 'discover-detail', params: { id: item.id } }" class="font-medium text-accent hover:underline">{{ item.title }}</router-link>
            <div class="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-stone-600 dark:text-stone-300">
              <span>{{ item.content_type === 'paper' ? '文献' : '新闻' }} · {{ item.source }}</span>
              <time :datetime="item.created_at">入库 {{ item.created_at.slice(0, 10) }}</time>
              <a v-if="safeExternalUrl(item.url)" :href="safeExternalUrl(item.url)" target="_blank" rel="noopener noreferrer" class="text-accent underline">原始出处 ↗</a>
            </div>
            <p class="mt-2 text-xs leading-6 text-stone-700 dark:text-stone-300">
              <span class="font-medium">匹配依据</span>
              <span v-for="(reason, index) in item.reasons" :key="index">
                {{ index ? '；' : ' · ' }}{{ reason.topic ? reason.topic + '，' : '' }}{{ reason.field }}含「{{ reason.term }}」
              </span>
            </p>
          </li>
        </ul>
      </div>
    </template>
  </section>
</template>
