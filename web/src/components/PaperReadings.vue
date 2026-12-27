<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { formatFigure, saveTable, type Passage } from '../experiment-review'
import { judgment } from '../ic-judgment'
import ReadingPassage from './ReadingPassage.vue'
import PaperTable from './PaperTable.vue'
import PaperEvidence from './PaperEvidence.vue'

interface Paper { id: string; title: string; url: string; readings: Passage[] }
const props = defineProps<{ paperId: string; visit?: boolean }>()
const paper = ref<Paper | null>()
const error = ref('')
const loading = ref(false)
const controller = new AbortController()
onUnmounted(() => controller.abort())

async function load() {
  if (loading.value || paper.value !== undefined) return
  loading.value = true
  error.value = ''
  try {
    const url = '/papers/' + encodeURIComponent(props.paperId) + '/experiment'
    const reply = await judgment<{ paper: Paper | null }>(url, 'GET', undefined, controller.signal)
    paper.value = reply.paper?.id === props.paperId ? reply.paper : null
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message
  } finally { loading.value = false }
}

function question(r: Passage) {
  const values = r.values.filter(v => v.kind !== 'context').slice(0, 3).map(formatFigure)
  const parameters = r.values.filter(v => v.kind === 'context').map(formatFigure)
  const setup = parameters.length ? '其中' + parameters.join('、') + '各自起什么作用？' : '两组哪些条件保持不变？'
  return '原文的' + values.join('、') + '分别对应哪组、哪个观测项？' + setup +
    '能否提供同一输入下的配置、成对读数和异常记录？'
}
function download(p: Paper) {
  saveTable('论文追问-' + p.title, [
    ['题名', '出处', '摘要原句', '原句涉及', '原句数字', '对照原文', '样本线索', '待核实的问题', '现场记录'],
    ...p.readings.map(r => [p.title, p.url, r.quote, r.metrics?.join('、') || '',
      r.values.map(formatFigure).join('、'), r.baselines.join('、'), r.samples.join('、'), question(r), '']),
  ])
}
</script>

<template>
  <details class="mt-3 min-w-0 rounded-lg border border-stone-200 p-3 text-sm leading-6 [overflow-wrap:anywhere] dark:border-stone-700"
    @toggle="load">
    <summary class="w-fit cursor-pointer font-medium text-teal-800 dark:text-teal-300">
      {{ visit ? '带着原文核对实验设置与读数' : '查看摘要中的实验数字与原句' }}
    </summary>
    <PaperEvidence :paper-id="paperId" class="mt-2">查看论文正文、机构与个人分工 →</PaperEvidence>
    <p v-if="loading" role="status">正在读取本地摘要…</p>
    <p v-else-if="error" role="alert">{{ error }} <button type="button" class="text-accent" @click="load">重试</button></p>
    <div v-else-if="paper" class="mt-2 space-y-3">
      <a :href="safeExternalUrl(paper.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ paper.title }} ↗</a>
      <p v-if="!paper.readings.length">摘要没有提取到明确的实验数字，仍需查看正文和实验表格。</p>
      <template v-else>
        <p>数字来自本地摘要。请向作者另核分工和原始记录。相同单位或相似名称不能证明实验条件相同。</p>
        <div v-for="(r, n) in paper.readings" :key="n" class="space-y-1">
          <ReadingPassage :item="r" show-quote />
          <p v-if="visit"><strong>核对时可问　</strong>{{ question(r) }}</p>
        </div>
        <button type="button" class="text-accent hover:underline" @click="download(paper)">下载原句与追问表</button>
      </template>
      <PaperTable :title="paper.title" :url="paper.url" />
    </div>
    <p v-else-if="paper === null">暂时没有可核对的公开论文摘要。</p>
  </details>
</template>
