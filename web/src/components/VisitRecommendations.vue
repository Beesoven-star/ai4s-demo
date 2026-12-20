<script setup lang="ts">
import { computed } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { openSubject } from '../research-subjects'
import type { Visit, VisitAdvice } from '../ic-judgment'

const props = defineProps<{
  result?: VisitAdvice; pending: boolean; analyzing: boolean; error: string; selected: Record<string, Visit>
}>()
defineEmits<{ run: []; toggle: [row: Visit] }>()
const stats = computed(() => props.result?.retrieval)
const failure = computed(() => props.error || props.result?.error)
const direct = computed(() => props.result?.rows.filter(row => !row.advice.partial) ?? [])
const groups = computed(() => [
  { partial: false, rows: direct.value },
  { partial: true, rows: props.result?.rows.filter(row => row.advice.partial) ?? [] },
].filter(group => group.rows.length))
</script>

<template>
  <section aria-label="拜访建议" class="space-y-4 [text-autospace:normal]">
    <p v-if="pending" role="status" class="py-2 text-sm leading-6 text-stone-600 dark:text-stone-300">
      {{ analyzing ? '正在检索论文和项目，并核对每个对象能回答的问题…' : '正在核对本地研究资料和已有建议…' }}
    </p>
    <div v-else-if="failure" role="alert" class="flex flex-wrap items-center gap-3 text-sm">
      <p class="text-red-700 dark:text-red-300">{{ failure }}</p>
      <button type="button" class="text-accent hover:underline" @click="$emit('run')">重新分析</button>
    </div>
    <template v-else-if="result">
      <p v-if="!stats?.reviewable" role="status" class="leading-7">
        暂时找不到能对应这个问题、且能核实归属的公开成果。可以换个关键词或放宽筛选条件。
      </p>
      <div v-else-if="!result.analyzed" class="flex flex-wrap items-center justify-between gap-3">
        <div class="min-w-0 flex-1 basis-80">
          <h3 class="font-serif text-xl font-bold">哪些人值得先联系？</h3>
          <p class="mt-1 text-sm leading-6 text-stone-600 dark:text-stone-300">
            生成建议会将调研问题、任务要求和公开成果片段发送给已配置的模型，可能产生费用。
          </p>
        </div>
        <button v-if="result.available" type="button" class="judgment-button" @click="$emit('run')">生成拜访建议</button>
        <RouterLink v-else :to="{ name:'settings' }" class="text-sm text-accent hover:underline">配置模型接口 →</RouterLink>
      </div>
      <template v-else>
        <div v-if="direct.length" class="space-y-1">
          <h3 class="font-serif text-xl font-bold">建议先联系（{{ direct.length }}）</h3>
          <p class="text-sm leading-6 text-stone-600 dark:text-stone-400">{{ direct[0].advice.indicator ? '按本次问题筛选。能否达到任务指标，仍需核实。' : '根据公开成果选择。个人分工和可提供的资料需向对方核实。' }}</p>
        </div>
        <p v-else-if="result.rows.length" role="status" class="leading-7">目前只找到部分做法可以借鉴的对象，建议先核实适用条件。</p>
        <p v-else role="status" class="leading-7">现有资料与调研问题的联系还不够具体，暂不建议安排拜访。</p>
        <component v-for="group in groups" :key="String(group.partial)" :is="group.partial ? 'details' : 'div'">
          <summary v-if="group.partial" class="mb-2 cursor-pointer text-sm font-medium">只匹配部分条件，可作方法参考（{{ group.rows.length }}）</summary>
          <ol class="divide-y divide-stone-200 border-y border-stone-200 dark:divide-stone-700 dark:border-stone-700">
            <li v-for="row in group.rows" :key="row.id" class="space-y-3 break-words py-5 text-sm leading-6">
              <div class="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                <div class="min-w-0 flex-1 basis-64">
                  <h4 class="text-lg font-semibold leading-7">
                    <button type="button" class="text-left hover:text-accent hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
                    <span v-if="row.unit && !row.name.includes(row.unit)" class="ml-2 text-sm font-normal text-stone-600 dark:text-stone-400">{{ row.unit }}</span>
                  </h4>
                  <p class="mt-1 font-medium text-teal-800 dark:text-teal-300">{{ row.advice.focus }}</p>
                </div>
                <label class="inline-flex cursor-pointer items-center gap-2 pt-1">
                  <input type="checkbox" :checked="!!selected[row.id]" :aria-label="'将' + row.name + '加入拜访清单'" @change="$emit('toggle', row)">
                  {{ selected[row.id] ? '已在清单' : '加入拜访清单' }}
                </label>
              </div>
              <dl class="grid gap-x-5 gap-y-1.5 sm:grid-cols-[auto_minmax(0,1fr)]">
                <dt class="font-semibold">为什么去</dt><dd>{{ row.reason }}</dd>
                <dt class="font-semibold">现场问</dt><dd>{{ row.issues[0].text }}</dd>
                <dt class="font-semibold">希望带回</dt><dd>{{ row.advice.takeaway }}</dd>
              </dl>
              <details class="text-stone-600 dark:text-stone-300">
                <summary class="cursor-pointer hover:underline">依据与待核实条件</summary>
                <div class="mt-2 space-y-2 border-l-2 border-stone-200 pl-4 dark:border-stone-700">
                  <p v-if="row.advice.label">关联问题　{{ row.advice.label }}</p>
                  <p>{{ row.advice.limit }}</p>
                  <p v-if="row.advice.byline">论文署名可以核实，个人分工和资源条件需向对方了解。</p>
                  <p v-else-if="row.advice.boundary">{{ row.advice.boundary }}</p>
                  <a :href="safeExternalUrl(row.sources[0].url)" target="_blank" rel="noopener noreferrer" class="block text-accent hover:underline">
                    {{ row.advice.kind === 'project' ? '项目' : '成果' }}　{{ row.sources[0].title }} ↗
                  </a>
                  <p v-for="fact in row.advice.facts" :key="fact" class="text-xs leading-5">{{ fact }}</p>
                  <template v-for="source in row.sources.slice(1)" :key="source.url">
                    <p>同一对象的相关{{ source.projectRole ? '项目' : '成果' }}　
                      <a :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ source.title }} ↗</a>
                    </p>
                    <p v-if="source.projectRole" class="text-xs leading-5">{{ source.projectRole }} · {{ source.date }}。项目记录只用于核实研究经历。</p>
                  </template>
                  <slot name="contact" :row="row" />
                </div>
              </details>
            </li>
          </ol>
        </component>
        <p v-if="result.uncovered?.length && result.rows.length" class="text-sm leading-6">
          <strong>还需另找线索　</strong>{{ result.uncovered.join('、') }}
        </p>
      </template>
    </template>
  </section>
</template>
