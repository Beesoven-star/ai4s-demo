<script setup lang="ts">
import { computed, ref } from 'vue'
import { saveTable } from '../experiment-review'
import { safeExternalUrl } from '../api/discovery'
import RelatedStudies from './RelatedStudies.vue'
import { additionalColumns, additionalData, type CollectedWork } from '../work-evidence'
import PaperEvidence from './PaperEvidence.vue'

type Indicator = { id: string; label: string; limited: boolean }
type Material = {
  subject: string; name: string; url: string; indicators: Indicator[]
  state: 'pending' | 'ambiguous' | 'review' | 'full' | 'partial' | 'missing'
  record?: CollectedWork | null
}
const props = defineProps<{
  task: string
  records: { items: Material[]; unresolvedOffers: number }
}>()
const choose = defineEmits<{ (e: 'select', id: string): void }>()
const gapsOnly = ref(false)
const incomplete = computed(() => props.records.items.filter(v => v.state !== 'full'))
const missing = computed(() => props.records.items.filter(v => v.state === 'missing'))
const visible = computed(() => gapsOnly.value ? incomplete.value : props.records.items)
const labels: Record<Material['state'], string> = {
  pending: '待关联登记成果', ambiguous: '同一来源有多条成果', review: '材料待核对',
  full: '全文可读', partial: '只有部分正文', missing: '缺正文',
}
function nextCheck(v: Material) {
  if (v.state === 'pending') return '核对登记来源与最近的采集时间。'
  if (v.state === 'ambiguous') return '同一入口对应多个题名，需确认该项引用的具体成果。'
  if (v.state === 'review') return '来源或身份尚需复核，暂不采用。'
  if (v.state === 'partial') return '需补齐对应版本的缺页。'
  if (v.state === 'missing' && v.record?.projectPapers?.length) return '可先查项目引用的论文，再核实本项目的实际版本、交付物和责任人。'
  if (v.state === 'missing') return v.record?.identifiers.length
    ? '已核出版编号，可继续查公开稿或获授权的原文。'
    : '先核对原始题名或项目编号，再查报告与文件。'
  return v.record?.roles
    ? '核对作者职责是否涉及这项实验，以及是否对应当前队伍。'
    : '核实实验条件及实际执行者，署名不能代替具体分工。'
}
function download() {
  const rows = [['任务','队伍','引用成果','登记来源','材料状态','涉及指标数','涉及指标','其中仅供参考',
    '已核 DOI','正文来源','补充文件数','列明分工的人数','正式验收文件数','下一步核对', ...additionalColumns]]
  for (const v of visible.value) {
    const r = v.record
    rows.push([props.task, v.name, r?.title ?? '', safeExternalUrl(v.url) || '', labels[v.state],
      String(v.indicators.length), v.indicators.map(t => t.label).join(' ｜ '),
      v.indicators.filter(t => t.limited).map(t => t.label).join(' ｜ '),
      r?.identifiers.join('、') ?? '', safeExternalUrl(r?.articleUrl ?? '') || '',
      String(r?.files ?? ''), String(r?.roles ?? ''), String(r?.acceptance ?? ''), nextCheck(v), ...additionalData(r)])
  }
  saveTable('候选成果补证-'+props.task, rows)
}
</script>

<template>
  <details v-if="records.items.length || records.unresolvedOffers"
    class="material-review min-w-0 rounded-lg border border-stone-200 px-3 py-2 dark:border-stone-700">
    <summary class="cursor-pointer">
      <strong>本任务候选成果</strong>　{{ records.items.length }} 条
      <span class="ml-2 text-teal-800 dark:text-teal-300">全文可读 {{ records.items.length - incomplete.length }} 条</span>
      <span v-if="missing.length" class="ml-2 text-amber-800 dark:text-amber-300">缺正文 {{ missing.length }} 条</span>
      <span v-if="incomplete.length > missing.length" class="ml-2">其他待核 {{ incomplete.length - missing.length }} 条</span>
    </summary>
    <p class="mt-2 text-xs leading-5 text-stone-600 dark:text-stone-400">
      仅统计队伍建议引用的主要成果。相同队伍、相同登记链接合并展示，缺口优先，同组按涉及指标数排序。这里的顺序不改变推荐。
    </p>
    <p v-if="records.unresolvedOffers" class="mt-1 text-xs">另有 {{ records.unresolvedOffers }} 条建议缺少可识别的公开登记链接，未合并计数。</p>
    <div class="mt-3 flex flex-wrap items-center justify-between gap-2">
      <label v-if="incomplete.length" class="flex items-center gap-2">
        <input type="checkbox" v-model="gapsOnly">只看正文缺失或待核的成果
      </label>
      <button v-if="visible.length" type="button" class="font-medium text-teal-800 hover:underline dark:text-teal-300" @click="download">
        下载当前补证清单 · {{ visible.length }} 条
      </button>
    </div>
    <ol class="mt-1 divide-y divide-stone-200 dark:divide-stone-700">
      <li v-for="v in visible" :key="v.subject + ' ' + v.url" class="py-3">
        <div class="flex flex-wrap items-baseline justify-between gap-1">
          <b>{{ v.name }}</b>
          <span class="text-xs font-medium" :class="v.state === 'full' ? 'text-teal-800 dark:text-teal-300' : 'text-amber-800 dark:text-amber-300'">
            {{ labels[v.state] }} · 涉及 {{ v.indicators.length }} 项
          </span>
        </div>
        <a v-if="safeExternalUrl(v.url)" :href="safeExternalUrl(v.url)" target="_blank" rel="noopener noreferrer"
          class="text-teal-800 hover:underline dark:text-teal-300">{{ v.record?.title || '查看登记来源' }} ↗</a>
        <div v-if="v.record" class="flex flex-wrap gap-x-3 text-xs leading-6">
          <span>附件 {{ v.record.files }} 份　分工 {{ v.record.roles }} 人　验收 {{ v.record.acceptance }} 份</span>
          <a v-for="pid in v.record.identifiers" :key="pid" :href="safeExternalUrl('https://doi.org/'+pid)"
            class="text-teal-800 hover:underline dark:text-teal-300" target="_blank" rel="noopener noreferrer">{{ pid }} ↗</a>
          <PaperEvidence v-if="v.state === 'full' && v.record.document" :document-id="v.record.document">核对论文与分工 →</PaperEvidence>
        </div>
        <RelatedStudies v-if="v.record" :record="v.record" />
        <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">{{ nextCheck(v) }}</p>
        <button type="button" v-for="item in v.indicators" :key="item.id" @click="choose('select', item.id)"
          class="mt-1 block w-full rounded bg-stone-50 px-2 py-1 text-left text-xs leading-5 hover:bg-teal-50 dark:bg-stone-800 dark:hover:bg-teal-950">
          {{ item.label }} <span class="text-stone-500 dark:text-stone-300">{{ item.limited ? '· 仅供追问' : '' }} →</span>
        </button>
      </li>
    </ol>
  </details>
  <p v-else class="text-xs text-stone-600 dark:text-stone-400">本任务尚无可追问队伍。可以在队伍成果与附件中查看待核线索。</p>
</template>

<style scoped>
.material-review { overflow-wrap: anywhere; }
.material-review input { accent-color: #0f766e; }
</style>
