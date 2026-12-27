<script setup lang="ts">
import { onUnmounted, ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { judgment } from '../ic-judgment'
import { formatFigure, saveTable, type Proposal } from '../experiment-review'
import ExperimentPairs from './ExperimentPairs.vue'
import ReadingPassage from './ReadingPassage.vue'
import PaperTable from './PaperTable.vue'

const props = defineProps<{ days: number; version: string; proposalId: string; title: string; stale: boolean }>()
const data = ref<Proposal>()
const error = ref('')
const pending = ref(false)
const controller = new AbortController()
onUnmounted(()=>controller.abort())
async function load() {
  if (data.value || pending.value) return
  pending.value = true
  error.value = ''
  const query = new URLSearchParams({ days:String(props.days), version:props.version })
  try {
    data.value = await judgment<Proposal>('/planning/insights/'+encodeURIComponent(props.proposalId)+'/experiment?'+query,
      'GET',undefined,controller.signal)
  } catch (e) {
    if (!controller.signal.aborted) error.value = (e as Error).message
  } finally { pending.value = false }
}
function download() {
  const d = data.value
  if (!d) return
  const rows = [['研究问题','建议中的对照方案','论文题名','出处','材料状态','结果原句','原句涉及','原句数字','原文对照线索','样本线索','实验表述','还需核对']]
  for (const paper of d.papers) {
    const common = [props.title,d.baseline,paper.title,paper.url]
    if (!paper.readings.length) rows.push([...common, paper.state==='unverified'?'出处或引文待确认':'未提取到结果数字','','','','','','','回查论文原始实验记录'])
    for (const x of paper.readings)
      rows.push([...common,x.basis,x.quote,x.metrics?.join('、')||'',x.values.map(formatFigure).join('、'),x.baselines.join('、'),x.samples.join('、'),x.modes.join('、'),
        '原对照与本次方案是否只差指定因素？索取逐组原始数据及固定条件。'])
  }
  saveTable('论文与对照-'+props.title,rows)
}
</script>

<template>
  <details class="mt-4 min-w-0 rounded-lg border border-stone-200 p-4 dark:border-stone-700" @toggle="load">
    <summary class="cursor-pointer font-semibold text-teal-800 dark:text-teal-300">论文实际比较了什么？　查看读数与实验对照表</summary>
    <p v-if="pending" role="status" class="plan-muted mt-2">正在核对本地论文摘要…</p>
    <p v-else-if="error" role="alert" class="mt-2">{{ error }} <button type="button" class="plan-link" @click="load">重试</button></p>
    <div v-else-if="data" class="mt-3 space-y-4 text-sm leading-6 [overflow-wrap:anywhere]">
      <p v-if="stale" class="text-amber-800 dark:text-amber-200">材料已有变更，当前为历史方案。可试填历史对照表，更新研判后请重新下载，两版记录分开检查。</p>
      <div class="grid min-w-0 items-start gap-x-6 gap-y-3 lg:grid-cols-2">
        <div class="min-w-0 space-y-3">
          <h4 class="font-semibold">论文报告的结果</h4>
          <div v-for="paper in data.papers" :key="paper.url + paper.title" class="space-y-2">
            <a v-if="safeExternalUrl(paper.url)" :href="safeExternalUrl(paper.url)" target="_blank" rel="noreferrer" class="plan-link">{{ paper.title }} ↗</a>
            <p v-else>{{ paper.title }}</p>
            <p v-if="paper.state==='unverified'" class="plan-muted">当前无法复核来源或原引文，未引用读数。</p>
            <p v-else-if="paper.state==='noNumbers'" class="plan-muted">本地摘要未提取到明确的结果数字，请回查原文表格和实验设置。</p>
            <ReadingPassage v-for="(item,n) in paper.readings" :key="n" :item="item" show-quote />
            <p v-if="paper.more" class="plan-muted">另有 {{ paper.more }} 句，当前只展示前五句。</p>
            <PaperTable v-if="paper.state !== 'unverified' && paper.url" :title="paper.title" :url="paper.url" />
          </div>
          <p v-if="!data.papers.length" class="plan-muted">未找到可核查的论文。新闻只提供选题线索。</p>
          <button v-else type="button" class="plan-link" @click="download">下载论文读数与出处</button>
        </div>
        <div class="min-w-0 space-y-3">
          <h4 class="font-semibold">这次需要的对照</h4>
          <p>{{ data.baseline }}</p>
          <p v-if="data.control && data.control!==data.baseline">{{ data.control }}</p>
          <p class="border-l-2 border-amber-500 pl-3">先查两组的输入、工具和预算是否一致。若论文同时替换多个环节，需另做单项对照才能解释这一步的作用。</p>
          <p class="plan-muted">这里列出本地摘要中的数字和对照线索。每个数对应哪一组、是否适用于本次任务，仍需核对原句和实验表格。</p>
        </div>
      </div>
      <ExperimentPairs :plan-key="stale ? 'history-' + data.key : data.key"
        :title="(stale ? '历史方案-' : '') + title" :plans="data.targets" />
    </div>
  </details>
</template>
