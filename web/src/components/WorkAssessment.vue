<script setup lang="ts">
import { computed } from 'vue'
import { evaluationLabels, type Work } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'

const props = defineProps<{ work: Work }>()
const prompts: Record<string, string> = {
  bottleneck: '解决了什么瓶颈？与哪项基线对比？',
  breadth: '已验证哪些场景、对象和测试条件？',
  enablement: '哪些工具、数据或工艺可供其他队伍复用？',
}
const rows = computed(() => Object.entries(evaluationLabels).map(([id, label]) => ({
  id, label, text: props.work.evaluation?.[id]?.trim(), hint: props.work.readingAids?.[id],
})))
const missing = computed(() => rows.value.filter(r => !r.text).length)
</script>

<template>
  <div class="mt-2 text-sm leading-6">
    <p v-if="missing" class="text-xs text-stone-600 dark:text-stone-300">三维评价有 {{ missing }} 项待核实。原文和实验记录仅供复核。</p>
    <dl class="mt-1 grid gap-2">
      <div v-for="row in rows" :key="row.id">
        <dt class="inline font-medium">{{ row.label }}　</dt>
        <dd v-if="row.text" class="inline">{{ row.text }}</dd>
        <dd v-else class="inline text-stone-600 dark:text-stone-300">
          <span>{{ prompts[row.id] }}</span>
          <details v-if="row.hint && safeExternalUrl(row.hint.url)" class="mt-1 border-l-2 border-stone-200 pl-2 text-xs leading-5 dark:border-stone-600">
            <summary class="cursor-pointer text-accent">查看{{ row.hint.kind }}</summary>
            <p class="break-words">{{ row.hint.text }}</p>
            <a class="text-accent hover:underline" :href="safeExternalUrl(row.hint.url)" target="_blank" rel="noopener noreferrer">核对出处 ↗</a>
          </details>
        </dd>
      </div>
    </dl>
  </div>
</template>
