<script setup lang="ts">
import JudgmentSources from './JudgmentSources.vue'
import type { Benchmark } from '../ic-judgment'

defineProps<{ benchmarks: Benchmark[] }>()
</script>

<template>
  <details class="mt-2 rounded border border-stone-200 p-2 dark:border-stone-700">
    <summary class="cursor-pointer font-medium">测试条件与公开结果</summary>
    <div v-for="benchmark in benchmarks" :key="benchmark.title" class="mt-2 space-y-2">
      <p class="font-semibold">{{ benchmark.title }}</p>
      <dl class="grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
        <template v-for="(value, label) in benchmark.conditions" :key="label">
          <dt class="font-medium">{{ label }}</dt><dd>{{ value }}</dd>
        </template>
      </dl>
      <p>{{ benchmark.result }}</p>
      <p class="text-stone-600 dark:text-stone-300">{{ benchmark.boundary }}</p>
      <JudgmentSources :sources="[benchmark.source]" />
    </div>
  </details>
</template>
