<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { formatFigure, saveTable, type Passage, type Plan } from '../experiment-review'
import ExperimentPairs from './ExperimentPairs.vue'
import ReadingPassage from './ReadingPassage.vue'
import PaperEvidence from './PaperEvidence.vue'
import WorkAttribution from './WorkAttribution.vue'
import WorkCollection from './WorkCollection.vue'
import RelatedStudies from './RelatedStudies.vue'
import CandidateMaterials from './CandidateMaterials.vue'
import { amounts, locator, type PaperHit, type PaperStats } from '../paper-evidence'
import { safeExternalUrl } from '../api/discovery'
import { judgment, type WorkAttribution as Attribution } from '../ic-judgment'

type Status = 'record' | 'annotation' | 'partial' | 'attribution' | 'reference' | 'unlocated'
interface Source {
  attribution?: Attribution
  title: string; name: string; grade: string; ownerLabel: string; url: string
  text: string; boundary: string; basis: string; kind: string; relatedResult?: string
  readings: Passage[]; followUp: string; document?: string
}
interface EvidenceRow {
  id: string; label: string; status: Status; conditions: string[]; ask: string; sources: Source[]
  visitCount?: number; limitedVisits?: number
  plan: Plan; paperHits?: PaperHit[]; assignedDirect?: boolean; assignedPublication?: boolean; publicationOnly?: boolean; peerDirect?: boolean
}
interface Evidence {
  taskId: string; title: string; records: number; subjects: number; bylines: number; abstracts: number
  rows: EvidenceRow[]; origins: Source[]
  planKey: string; paperLibrary?: PaperStats
  candidateWorks?: InstanceType<typeof CandidateMaterials>['$props']['records']
}
const label: Record<Status, string> = {
  record: '有引用记录', annotation: '有定性摘要', partial: '国内部分线索',
  attribution: '分工待核', reference: '仅技术参考', unlocated: '未定位',
}
const explanation: Record<Status, string> = {
  record: '有对应的操作或读数。承担条件、个人分工和是否达标还需核实。',
  annotation: '已有针对这项分工的审核摘要。请回查原文，确认具体负责的部分。',
  partial: '国内候选有相关材料。下列记录只能说明部分操作，或实验口径与任务不同。',
  attribution: '可追到人员、署名或待核关联。请确认具体团队、实际分工与资料归属。',
  reference: '可用来设计对照。还需确认国内队伍、试验条件和可交付的材料。',
  unlocated: '本次未定位到足够具体的片段。可能缺少可读材料或存在术语差异，需再查全文或索取实验记录。',
}
const props = defineProps<{ taskId: string }>()
const route = useRoute()
const router = useRouter()
const report = ref<Evidence>()
const issue = ref('')
const selected = ref('')
const active = computed(() => report.value?.rows.find(r => r.id === selected.value))
const linkedMaterials = computed(() => report.value?.candidateWorks?.items.filter(v =>
  (v.record?.projectPapers?.length || v.record?.contributionIndex?.length) &&
  v.indicators.some(item => item.id === selected.value)) ?? [])
const directCount = computed(() => report.value?.rows.filter(row => ['record', 'annotation'].includes(row.status)).length || 0)
const visitCount = computed(() => report.value?.rows.filter(row => row.visitCount).length || 0)
const onlyFigures = ref(false)
const original = (s: Source) => s.readings.some(x=>!x.url)
const withFigures = computed(() => active.value?.sources.filter(original) || [])
const shown = computed(() => onlyFigures.value ? withFigures.value : active.value?.sources || [])
const plans = computed(() => report.value?.rows.map(r=>r.plan) || [])
watch(selected, () => { onlyFigures.value = false })
watch(() => route.query.indicator, value => {
  if (typeof value === 'string' && report.value?.rows.some(r=>r.id===value)) selected.value = value
})
function choose(id: string) {
  selected.value = id
  router.replace({ query: { ...route.query, indicator: id } })
}

const inspection = ref<HTMLElement>()
async function inspectCriterion(id: string) {
  if (!report.value?.rows.some(row => row.id === id)) return
  choose(id)
  await nextTick()
  inspection.value?.focus({ preventScroll: true })
  inspection.value?.scrollIntoView({ block: 'start' })
}

function exportPapers() {
  const current = report.value
  if (!current) return
  const rows = [['任务', '指标', '本项核查', '承担方成果归属', '另有对照队伍依据', '正文判读', '关联主体', '关联类别', '论文', '原文位置', '原文链接',
    '类型', '关键句', '条件线索', '数字与口径', '对象或设置位置', '对象或设置原句', '另页链接', '作者分工记录数（非本指标分工）', '同篇限制或反例，仅供核对', '限制或反例链接']]
  for (const row of current.rows) {
    const common = [current.title, row.label, label[row.status], row.assignedDirect ? '有独立关联' : row.assignedPublication ? '机构署名，分工待核' : '未核到', row.peerDirect ? '有' : '未核到']
    if (!row.paperHits?.length) rows.push([...common, '未定位到相关正文', ...Array(15).fill('')])
    for (const h of row.paperHits || []) {
      rows.push([...common, h.direct ? (h.publicationOnly ? '正文直接依据，机构署名，分工待核' : '正文直接依据') : '仅供核对', h.name, h.ownerLabel, h.title, locator(h), h.url, [h.mode, h.reviewNote].filter(Boolean).join(' · '),
        h.quote, h.settings.join('、'), amounts(h.values), h.scope ? locator(h.scope) : '', h.scope?.quote || '', h.scope?.url || '', String(h.roleCount),
        h.limitations?.map(r => r.quote).join('\n') || '', h.limitations?.map(r => r.url).join('\n') || ''])
    }
  }
  saveTable('正文对照-'+current.title, rows)
}

function exportEvidence() {
  const current = report.value
  if (!current) return
  const rows = [['任务','指标','本项核查','可追问队伍数','其中仅供参考','要求核实的条件','主体','关联类别','来源','链接','材料类型','本地摘录或摘要','数值来源',
    '数值所在原句','原句涉及','数字与换算','对照原文','样本','实验表述','原句未明确','仍需核实','补充论文链接','建议追问']]
  for (const row of current.rows) {
    const common = [current.title,row.label,label[row.status],String(row.visitCount ?? ''),String(row.limitedVisits ?? ''),row.plan.settings.join('、')]
    if (!row.sources.length) rows.push([...common,...Array(16).fill(''),row.ask])
    for (const s of row.sources) {
      for (const p of s.readings.length ? s.readings : [undefined]) {
        rows.push([...common,s.name,s.ownerLabel,s.title,s.url,s.basis,s.text,p?.basis||'',p?.quote||'',p?.metrics?.join('、')||'',
          p?.values.map(formatFigure).join('、')||'',p?.baselines.join('、')||'',p?.samples.join('、')||'',
          p?.modes.join('、')||'',p?.missing?.join('、')||'',
          [s.boundary,...(p?.checks||[])].filter(Boolean).join(' '),p?.url||'',s.followUp])
      }
    }
  }
  saveTable('原句与补证清单-'+current.title,rows)
}

const counts = computed(() => (Object.keys(label) as Status[]).map(key => ({
  key, count: report.value?.rows.filter(row => row.status === key).length ?? 0,
})).filter(item => item.count))

function summary(row: EvidenceRow) {
  const total = row.sources.length
  const direct = row.sources.filter(s => s.kind === 'record' || s.kind === 'annotation').length
  if (direct) return label[row.status] + ' · ' + direct + ' 个依据' + (total > direct ? '，另有 ' + (total - direct) + ' 条线索' : '')
  return label[row.status] + (total ? ' · ' + total + ' 个出处' : '')
}

let pending: AbortController | undefined
async function inspect() {
  pending?.abort()
  const controller = pending = new AbortController()
  issue.value = ''
  try {
    const next = await judgment<Evidence>('/comparison/' + encodeURIComponent(props.taskId) + '/evidence',
      'GET', undefined, controller.signal)
    if (controller.signal.aborted || next.taskId !== props.taskId) return
    report.value = next
    selected.value = (next.rows.find(r => r.id === route.query.indicator) ??
      next.rows.find(r => !['record', 'annotation'].includes(r.status)) ?? next.rows[0])?.id ?? ''
  } catch (err) {
    if (!controller.signal.aborted) issue.value = (err as Error).message
  }
}
onUnmounted(() => pending?.abort())
inspect()
</script>

<template>
  <section aria-label="本地证据核查" class="min-w-0 space-y-4 text-sm leading-6">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="font-serif text-xl font-bold">{{ report?.title || '本地证据核查' }}</h3>
      <RouterLink :to="{name:'task-matching', params:{taskId}}" class="text-accent hover:underline">
        查看队伍建议（可能调用模型）→
      </RouterLink>
    </div>
    <p v-if="issue" role="alert">{{ issue }} <button class="text-accent underline" @click="inspect">重试</button></p>
    <p v-else-if="!report" role="status">正在按指标核查本地材料…</p>
    <template v-else>
      <header class="space-y-2 border-l-2 border-teal-600 pl-4">
        <div v-if="report.rows.some(r => r.visitCount !== undefined)" class="grid gap-2 sm:grid-cols-2">
          <div class="rounded bg-teal-50 px-3 py-2 dark:bg-teal-950">
            <strong>有直接成果依据　{{ directCount }} / {{ report.rows.length }} 项</strong>
            <p class="text-xs leading-5">含已审机构关联与定性摘要，需另核实验分工和达标条件。
              <span v-if="report.rows.some(r => r.publicationOnly)">其中 {{ report.rows.filter(r => r.publicationOnly).length }} 项仅有机构署名关联。</span>
              <span v-if="report.rows.some(r => r.peerDirect !== undefined)">其中 {{ report.rows.filter(r => r.peerDirect).length }} 项有承担方以外的直接对照。</span>
            </p>
          </div>
          <div class="rounded bg-stone-100 px-3 py-2 dark:bg-stone-800">
            <strong>有可追问队伍　{{ visitCount }} / {{ report.rows.length }} 项</strong>
            <p class="text-xs leading-5">包括仅能提供方法或实验条件的队伍。两项统计可能重叠。</p>
          </div>
        </div>
        <p class="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <strong>本地证据核查 · {{ report.rows.length }} 项</strong>
          <span v-for="n in counts" :key="n.key" class="whitespace-nowrap">
            {{ label[n.key] }} <b class="tabular-nums">{{ n.count }}</b>
          </span>
        </p>
        <p class="text-stone-600 dark:text-stone-400">
          在 {{ report.subjects }} 个国内主体的 {{ report.records }} 条 A/B 级成果中核查分工依据，其中 {{ report.bylines }} 条仅有署名。
          另查 {{ report.abstracts }} 篇公开摘要、已关联成果和审核记录。仅查本地，不调用模型。分工依据不代表已达标。
        </p>
        <div v-if="report.paperLibrary?.documents" class="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-sm">
          <PaperEvidence class="font-medium">查论文证据库 →</PaperEvidence>
          <WorkCollection />
          <span>共 {{ report.paperLibrary.documents }} 篇 · 全文可读 {{ report.paperLibrary.coverage.full || 0 }} 篇 ·
            识别到个人分工 {{ report.paperLibrary.fields.roles || 0 }} 篇</span>
        </div>
        <p v-else-if="report.paperLibrary" class="text-xs text-amber-800 dark:text-amber-300">正文证据库暂不可用。本次按已有成果和摘要核查。 <WorkCollection /></p>
      </header>
      <div class="flex flex-wrap items-center gap-x-5 gap-y-1">
        <button type="button" class="plan-link" @click="exportEvidence">下载本任务原句与补证清单</button>
        <button v-if="report.rows.some(row => row.paperHits?.length)" type="button" class="plan-link" @click="exportPapers">下载逐项正文对照</button>
        <span class="plan-muted text-xs">读数只供复核，未自动认定分工或达标。</span>
      </div>
      <CandidateMaterials v-if="report.candidateWorks" :task="report.title" :records="report.candidateWorks"
        @select="inspectCriterion" />
      <ExperimentPairs :key="report.planKey" :plan-key="report.planKey" :title="report.title" :plans="plans" />
      <div v-if="active" class="grid min-w-0 items-start gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <nav class="space-y-1" aria-label="逐项查看证据">
          <button v-for="row in report.rows" :key="row.id" type="button" :aria-pressed="selected === row.id"
            class="block w-full border-l-2 px-3 py-3 text-left hover:bg-stone-50 dark:hover:bg-stone-800"
            :class="selected === row.id ? 'border-teal-600 bg-teal-50 dark:bg-teal-950' : 'border-transparent'"
            @click="choose(row.id)">
            <span class="block" :class="selected === row.id ? 'font-semibold' : 'font-medium'">{{ row.label }}</span>
            <span class="text-xs" :class="['annotation','record'].includes(row.status)
              ? 'text-teal-800 dark:text-teal-300' : 'text-stone-600 dark:text-stone-400'">
              {{ summary(row) }}
              <span v-if="row.visitCount"> · 可追问 {{ row.visitCount }} 支</span>
              <span v-if="row.sources.some(original)"> · 有读数</span>
            </span>
          </button>
        </nav>
        <article :key="active.id" ref="inspection" tabindex="-1" class="min-w-0 scroll-mt-16 space-y-3" aria-live="polite">
          <h4 class="font-semibold">{{ active.label }}</h4>
          <p v-if="active.plan.settings.length">需核对　{{ active.plan.settings.join(' · ') }}</p>
          <p>{{ explanation[active.status] }}</p>
          <p v-if="active.visitCount !== undefined" class="text-sm">
            <template v-if="active.visitCount">
              可向 {{ active.visitCount }} 支队伍追问<span v-if="active.limitedVisits">，其中 {{ active.limitedVisits }} 支仅有参考依据</span>。
            </template>
            <template v-else>
              当前对照中暂无可按此指标追问的队伍。
            </template>
          </p>
          <div class="rounded-md bg-stone-100 px-3 py-2 dark:bg-stone-800">
            <strong>下一步核对</strong>
            <p>{{ active.ask }}</p>
            <p v-if="active.plan.factors.length > 1" class="mt-1 font-medium">分别改变{{ active.plan.factors.join('、') }}，其余因素逐项固定。</p>
          </div>
          <p v-if="active.publicationOnly" class="rounded-md bg-amber-50 px-3 py-2 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-100">
            论文支持该项成果。{{ active.assignedPublication ? '论文作者署名单位包含任务承担方。' : '' }}只有机构署名关联，还不能确认由哪支队伍实际完成。
          </p>
          <p v-else-if="active.assignedDirect && !active.peerDirect" class="text-xs text-teal-800 dark:text-teal-300">
            直接依据来自任务承担方。其他队伍仍需单独核实。
          </p>
          <section v-if="linkedMaterials.length" class="linked-materials rounded-md border border-teal-700/25 px-3 py-2" :key="active.id">
            <strong>本项候选队伍的补充材料</strong>
            <p class="mt-1 text-xs text-stone-600 dark:text-stone-400">按候选成果关联，供核对实验条件与分工。未计入本项直接依据。</p>
            <div v-for="v in linkedMaterials" :key="v.subject + ' ' + v.url" class="mt-2">
              <span class="text-sm">{{ v.name }}</span>
              <RelatedStudies v-if="v.record" :record="v.record" />
            </div>
          </section>
          <details v-if="active.paperHits?.length" class="space-y-2 rounded-md border border-teal-700/25 px-3 py-2"
            :key="'paper-' + active.id" :open="active.paperHits.some(p => p.direct)">
            <summary class="cursor-pointer font-medium">定位到正文 · {{ active.paperHits.length }} 篇</summary>
            <p class="text-xs text-stone-600 dark:text-stone-400">相关片段供回查原文。成果依据按已审关联与指标核对。仅署名时不计入队伍直接分工。</p>
            <div v-for="hit in active.paperHits" :key="hit.document" class="space-y-1 border-t border-stone-200 pt-2 dark:border-stone-700">
              <div class="flex flex-wrap items-center gap-x-3 text-xs">
                <b class="text-teal-800 dark:text-teal-300">{{ hit.direct ? (hit.publicationOnly ? '论文直接依据 · 分工待核' : '直接依据') : '待核线索' }}</b>
                <span>{{ hit.mode }}</span>
                <a v-if="safeExternalUrl(hit.url)" :href="safeExternalUrl(hit.url)" class="plan-link" target="_blank" rel="noopener noreferrer">{{ locator(hit) }} ↗</a>
              </div>
              <b class="block">{{ hit.title }}</b>
              <span class="text-xs text-stone-600 dark:text-stone-400">{{ hit.name }} {{ hit.ownerLabel }}</span>
              <blockquote class="border-l-2 border-stone-300 pl-3 dark:border-stone-600">{{ hit.quote }}</blockquote>
              <p v-if="hit.reviewNote" class="text-xs text-amber-800 dark:text-amber-200">{{ hit.reviewNote }}</p>
              <details v-if="hit.scope" class="text-xs leading-relaxed">
                <summary class="cursor-pointer">实验对象与设置见{{ locator(hit.scope) }}，仅用于核对适用范围</summary>
                <p class="my-1">{{ hit.scope.quote }}</p>
                <a v-if="safeExternalUrl(hit.scope.url)" :href="safeExternalUrl(hit.scope.url)" class="plan-link" target="_blank" rel="noopener noreferrer">查看{{ locator(hit.scope) }} ↗</a>
              </details>
              <details v-if="hit.limitations?.length" class="rounded bg-amber-50 p-2 text-xs leading-relaxed dark:bg-amber-950">
                <summary class="cursor-pointer font-medium">同篇另有限制或反例，请核对适用范围</summary>
                <p v-for="r in hit.limitations" :key="r.quote" class="mt-2">
                  <b>{{ r.label }}　</b><a v-if="safeExternalUrl(r.url)" :href="safeExternalUrl(r.url)" target="_blank" rel="noopener noreferrer" class="plan-link">{{ locator(r) }} ↗</a>
                  <span class="block">{{ r.quote }}</span>
                </p>
              </details>
              <p v-if="hit.settings.length" class="text-xs">条件线索　{{ hit.settings.join('、') }}</p>
              <p v-if="hit.values.length" class="text-xs">原句数字　{{ amounts(hit.values) }}</p>
              <PaperEvidence :document-id="hit.document" :fact-id="hit.fact">
                {{ hit.roleCount ? '查看原文分工与条件' : '查看实验条件与署名' }} →
              </PaperEvidence>
            </div>
          </details>
          <label v-if="withFigures.length && active.sources.length > withFigures.length" class="flex w-fit cursor-pointer items-center gap-2">
            <input v-model="onlyFigures" type="checkbox" class="accent-teal-700">
            只看摘录里有数字的 {{ withFigures.length }} 条材料
          </label>
          <details v-for="(item, index) in shown" :key="item.url + String(onlyFigures)" :open="index === 0"
            class="border-t border-stone-200 pt-2 dark:border-stone-700">
            <summary class="cursor-pointer">
              <span class="font-medium">{{ item.name || item.ownerLabel }}</span>
              <span class="ml-2 text-xs text-stone-600 dark:text-stone-400">{{ item.name ? item.ownerLabel + ' · ' : '' }}{{ item.basis }}</span>
              <span v-if="item.readings.length" class="ml-2 text-xs font-medium text-teal-800 dark:text-teal-300">{{ original(item) ? '有读数' : '同篇另有数字' }}</span>
              <span class="block pl-4">{{ item.title }}</span>
            </summary>
            <div class="mt-2 space-y-2 pl-4">
              <blockquote class="border-l-2 border-stone-300 pl-3 dark:border-stone-600">{{ item.text }}</blockquote>
              <WorkAttribution v-if="item.attribution" :proof="item.attribution" :subject="item.name" />
              <template v-if="item.relatedResult">
                <p class="text-xs text-stone-600 dark:text-stone-400">同一来源报告的结果，需另核与本指标的对应关系</p>
                <blockquote class="border-l-2 border-stone-300 pl-3 dark:border-stone-600">{{ item.relatedResult }}</blockquote>
              </template>
              <ReadingPassage v-for="(p,n) in item.readings" :key="n" :item="p"
                :show-quote="p.quote!==item.text && p.quote!==item.relatedResult" />
              <p v-if="item.boundary" class="text-stone-600 dark:text-stone-300">{{ item.boundary }}</p>
              <details v-if="item.followUp!==active.ask">
                <summary class="plan-link w-fit cursor-pointer">针对这份材料怎么问</summary>
                <p class="mt-1 select-all">{{ item.followUp }}</p>
              </details>
              <PaperEvidence v-if="item.document" :document-id="item.document" class="mr-4">查同篇正文与分工</PaperEvidence>
              <a v-if="safeExternalUrl(item.url)" :href="safeExternalUrl(item.url)" rel="noopener noreferrer"
                class="text-accent hover:underline" target="_blank">查看出处 ↗</a>
            </div>
          </details>
        </article>
      </div>
      <details v-if="report.origins.length" class="border-t border-stone-200 pt-3 dark:border-stone-700">
        <summary class="cursor-pointer font-medium">建项论文的归属 · {{ report.origins.length }} 篇</summary>
        <article v-for="entry in report.origins" :key="entry.url" class="mt-3 space-y-1">
          <p class="font-medium">{{ entry.ownerLabel }} {{ entry.name }} {{ entry.grade }}</p>
          <a v-if="safeExternalUrl(entry.url)" :href="safeExternalUrl(entry.url)"
            rel="noopener noreferrer" class="text-accent hover:underline" target="_blank">{{ entry.title }} ↗</a>
          <p>{{ entry.text }}</p>
        </article>
      </details>
    </template>
  </section>
</template>
