<script setup lang="ts">
import { safeExternalUrl } from '../api/discovery'
import { figureKind, formatFigure, type Passage } from '../experiment-review'
defineProps<{ item: Passage; showQuote?: boolean }>()
</script>

<template>
  <div class="space-y-2 rounded-md bg-stone-50 px-3 py-3 text-sm leading-6 [overflow-wrap:anywhere] dark:bg-stone-800">
    <p class="text-xs font-semibold leading-5 text-stone-600 dark:text-stone-300">
      {{ item.basis }}<span v-if="item.modes.length"> · {{ item.modes.join('、') }}</span>
    </p>
    <p v-if="item.url" class="text-amber-800 dark:text-amber-200">仅供追查，尚未确认与本项的关系。</p>
    <p v-if="item.metrics?.length">原句涉及　{{ item.metrics.join(' · ') }}<span v-if="item.metrics.length > 1 || item.values.length > 1" class="text-xs">（对应关系请核原文）</span></p>
    <ul class="flex flex-wrap gap-2">
      <li v-for="(v,n) in item.values" :key="n"
        class="inline-flex max-w-full flex-wrap items-baseline gap-x-1.5 rounded border border-stone-200 bg-white px-2 py-1 dark:border-stone-600 dark:bg-stone-900">
        <span class="text-xs text-stone-600 dark:text-stone-300">{{ figureKind[v.kind] }}</span>
        <span class="font-semibold tabular-nums text-teal-900 dark:text-teal-200">{{ formatFigure(v) }}</span>
      </li>
    </ul>
    <p v-if="item.more" class="plan-muted">原句另有 {{ item.more }} 个数字，请展开原文核对。</p>
    <p v-if="item.samples.length">样本线索　{{ item.samples.join(' · ') }}</p>
    <p v-if="item.baselines.length">对照原文　{{ item.baselines.join(' · ') }}</p>
    <p v-for="note in item.checks" :key="note" class="text-amber-800 dark:text-amber-200">{{ note }}</p>
    <p v-if="item.missing?.length">原句待核　{{ item.missing.join('、') }}</p>
    <details v-if="showQuote">
      <summary class="plan-link w-fit cursor-pointer">查看数值所在原句</summary>
      <blockquote class="mt-2 border-l-2 border-stone-300 pl-3 dark:border-stone-600">{{ item.quote }}</blockquote>
    </details>
    <a v-if="item.url && safeExternalUrl(item.url)" :href="safeExternalUrl(item.url)" target="_blank" rel="noreferrer" class="plan-link">查看对应论文 ↗</a>
  </div>
</template>
