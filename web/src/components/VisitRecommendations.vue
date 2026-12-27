<script setup lang="ts">
import { computed } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import type { VisitAdvice } from '../ic-judgment'
import PaperReadings from './PaperReadings.vue'

const props = defineProps<{ result?: VisitAdvice; pending: boolean; analyzing: boolean; error: string }>()
defineEmits<{ run: [] }>()
const stats = computed(() => props.result?.retrieval)
const failure = computed(() => props.error || props.result?.error)
</script>

<template>
  <section aria-label="补充调研问题" class="space-y-4 [text-autospace:normal]">
    <p v-if="pending" role="status" class="py-2 text-sm leading-6 text-stone-600 dark:text-stone-300">
      {{ analyzing ? '正在检索论文和项目，并核对每个对象能回答的问题…' : '正在核对本地研究资料和已有建议…' }}
    </p>
    <div v-else-if="failure" role="alert" class="flex flex-wrap items-center gap-3 text-sm">
      <p class="text-red-700 dark:text-red-300">{{ failure }}</p>
      <button type="button" class="text-accent hover:underline" @click="$emit('run')">重新分析（可能产生费用）</button>
    </div>
    <template v-else-if="result">
      <p v-if="!stats?.reviewable" role="status" class="leading-7">
        暂时找不到能对应这个问题、且能核实归属的公开成果。可以换个关键词或放宽筛选条件。
      </p>
      <div v-else-if="!result.analyzed" class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0 flex-1 basis-80">
          <h3 class="font-serif text-xl font-bold">根据成果片段补充提问</h3>
          <p class="mt-1 text-sm leading-6 text-stone-600 dark:text-stone-300">
            生成建议会将调研问题、任务要求和公开成果片段发送给已配置的模型，可能产生费用。
          </p>
        </div>
        <button v-if="result.available" type="button" class="judgment-button" @click="$emit('run')">生成补充问题</button>
        <RouterLink v-else :to="{ name:'settings' }" class="text-sm text-accent hover:underline">配置模型接口 →</RouterLink>
      </div>
      <template v-else>
        <p role="status" class="text-sm leading-6">
          {{ result.rows.length ? '已为 ' + result.rows.length + ' 个对象补充提问与核实要点。合作分组仍依据公开记录。' : '没有可补充的问题，仍可查看下方的资料和议题。' }}
        </p>
        <p v-if="result.uncovered?.length" class="text-sm leading-6">
          <strong>还需另找线索　</strong>{{ result.uncovered.join('、') }}
        </p>
      </template>
    </template>
    <div v-if="!pending && result?.examples?.length" class="border-t border-stone-200 pt-4 dark:border-stone-700">
      <h3 class="font-serif text-lg font-bold">可先核对的公开材料</h3>
      <p class="mt-1 text-sm leading-6 text-stone-600 dark:text-stone-400">
        本机检索到 {{ stats?.reviewable }} 个相关对象。以下仅列出部分出处，实际分工和可提供的资料仍需核实。
      </p>
      <ul class="mt-2 divide-y divide-stone-200 text-sm leading-6 [overflow-wrap:anywhere] dark:divide-stone-700">
        <li v-for="entry in result.examples" :key="entry.name + entry.url" class="py-3">
          <h4 class="font-semibold">{{ entry.name }}</h4>
          <a :href="safeExternalUrl(entry.url)" class="text-accent hover:underline" target="_blank" rel="noopener noreferrer">{{ entry.title }} ↗</a>
          <p class="mt-1 text-stone-700 dark:text-stone-300"><span v-if="entry.summary">成果摘要　</span>{{ entry.excerpt }}</p>
          <p v-if="entry.boundary" class="mt-1 text-amber-800 dark:text-amber-300">{{ entry.boundary }}</p>
          <PaperReadings v-if="entry.paperId" :key="entry.paperId" :paper-id="entry.paperId" visit />
        </li>
      </ul>
    </div>
  </section>
</template>
