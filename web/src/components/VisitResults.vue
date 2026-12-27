<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BenchmarkConditions from './BenchmarkConditions.vue'
import JudgmentSources from './JudgmentSources.vue'
import WorkAttribution from './WorkAttribution.vue'
import PaperReadings from './PaperReadings.vue'
import VisitStudies from './VisitStudies.vue'
import { groupLabels, namedPeople, screeningReason } from '../visit-screening'
import { IS_STATIC } from '../static-mode'
import { safeExternalUrl } from '../api/discovery'
import { collaborationLabels, openSubject } from '../research-subjects'
import { gradeLabel, unitTypes, visitForStudy, visitStudies, visitReferenceOnly, type SurveyResult, type Visit, type VisitGroup } from '../ic-judgment'

const props = defineProps<{ data: SurveyResult; checked: (row: Visit) => boolean; saving: boolean }>()
const emit = defineEmits<{ toggle: [row: Visit] }>()
const route = useRoute()
const byStudy = ref(false)
const hidePreprints = ref(false)
const allPriority = computed(() => props.data.groups.priority || [])
const allStudies = computed(() => visitStudies(allPriority.value))
const preprints = computed(() => allStudies.value.filter(s => s.key.startsWith('arxiv:')).length)
const withoutPreprints = computed(() => allPriority.value.flatMap(row => {
  const sources = row.sources.filter(s => !s.studyId?.startsWith('arxiv:'))
  if (!sources.length) return []
  if (sources.length === row.sources.length) return [row]
  const lead = visitForStudy(row, sources[0])
  return [{ ...lead, sources, matchedWorks: row.matchedWorks.filter(w => !w.studyId?.startsWith('arxiv:')) }]
}))
const priority = computed(() => hidePreprints.value ? withoutPreprints.value : allPriority.value)
const studies = computed(() => hidePreprints.value ? visitStudies(priority.value) : allStudies.value)
const groups: { id: VisitGroup; hint: string }[] = [
  { id: 'priority', hint: '已有 A/B 级依据证明联合发表论文、共同承担项目、共建平台或落地应用。仅有预印本、签约或意向的对象不进入本组。' },
  { id: 'potential', hint: '近三年有高水平成果、国家级项目或重要奖项，本次未见实质 AI 合作依据。' },
  { id: 'other', hint: '包括仅有预印本、报道或方向相关的线索。请先确认研究内容和参与情况。' },
]
const pageSize = 5
const pages = reactive({ priority: 1, potential: 1, other: 1 })
const baseRows = (id: VisitGroup) => id === 'priority' ? priority.value : (props.data.groups[id] || [])
const rowsFor = (id: VisitGroup) => onlyAnalyzed.value ? baseRows(id).filter(row => row.advice) : baseRows(id)
const resultsFor = (id: VisitGroup) => rowsFor(id).slice((pages[id]-1) * pageSize, pages[id] * pageSize)
watch(hidePreprints, () => { pages.priority = 1 })
function changePage(id: VisitGroup, delta: number) {
  pages[id] += delta
  document.getElementById('visits-' + id)?.scrollIntoView({block:'start'})
}
const total = computed(() => groups.reduce((n, g) => n + rowsFor(g.id).length, 0))
const topicOnly = computed(() => rowsFor('other').filter(row => row.topicOnly).length)
const selectedGroup = ref<VisitGroup>()
const onlyAnalyzed = ref(false)
const analysisCount = computed(() => groups.reduce((n, g) => n + baseRows(g.id).filter(row => row.advice).length, 0))
watch([onlyAnalyzed, () => props.data], () => {
  pages.priority = pages.potential = pages.other = 1
  selectedGroup.value = undefined
  if (!analysisCount.value) onlyAnalyzed.value = false
})
function focusGroup(id: VisitGroup) {
  selectedGroup.value = id
  const section = document.getElementById('visits-' + id) as HTMLDetailsElement | null
  if (section) { section.open = true; section.scrollIntoView({ block: 'start' }) }
}
</script>

<template>
  <section aria-label="调研筛选结果" class="space-y-4">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="font-serif text-xl font-bold">找到 {{ total }} 个对象</h3>
      <label v-if="analysisCount || onlyAnalyzed" class="text-sm"><input v-model="onlyAnalyzed" type="checkbox"> 只看有补充提问的对象（{{ analysisCount }}）</label>
    </div>
    <nav aria-label="调研对象分组" class="grid grid-cols-3 gap-2">
      <button v-for="group in groups" type="button" :key="group.id" :disabled="!rowsFor(group.id).length"
        class="rounded-lg border border-stone-200 px-2 py-3 text-left text-sm enabled:hover:border-teal-600 disabled:opacity-60 dark:border-stone-700 sm:px-4"
        :class="selectedGroup === group.id ? 'border-teal-700 bg-teal-50 dark:bg-teal-950' : 'bg-white dark:bg-stone-900'"
        @click="focusGroup(group.id)">
        <span class="block text-xl font-bold tabular-nums text-teal-800 dark:text-teal-300">{{ rowsFor(group.id).length }}</span>
        {{ groupLabels[group.id] }}
      </button>
    </nav>
    <p v-if="topicOnly" class="rounded-md bg-amber-50 p-3 text-sm leading-6 text-amber-950 dark:bg-amber-950 dark:text-amber-100">
      {{ topicOnly === total ? '当前只找到同专题的线索。' : '' }}有 {{ topicOnly }} 个对象仅与专题相关，尚无材料对应所问问题，已归入“了解即可”。
      <button type="button" class="font-medium underline" @click="focusGroup('other')">查看线索</button>
    </p>
    <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">按合作和科研证据分组，组内优先展示依据更强、进展较新的对象。任务指标匹配情况单列。{{ IS_STATIC ? '公开演示仅含快照收录的样例。' : '' }}</p>
    <details v-for="group in groups.filter(g => rowsFor(g.id).length || (g.id === 'priority' && hidePreprints))"
      :key="group.id" :id="'visits-' + group.id" :open="group.id !== 'other' || rowsFor(group.id).length === total"
      class="scroll-mt-4 rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-700 dark:bg-stone-900">
      <summary class="cursor-pointer font-serif text-lg font-bold">{{ groupLabels[group.id] }}（{{ rowsFor(group.id).length }}）</summary>
      <p class="mt-1 text-sm text-stone-600 dark:text-stone-400">{{ group.hint }}</p>
      <div v-if="group.id === 'priority'" class="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm" role="group" aria-label="合作依据显示方式">
        <button type="button" class="border-b-2 py-1" :class="byStudy ? 'border-transparent' : 'border-accent font-semibold text-accent'"
          :aria-pressed="!byStudy" @click="byStudy = false">按对象看 · {{ priority.length }}</button>
        <button type="button" class="border-b-2 py-1" :class="!byStudy ? 'border-transparent' : 'border-accent font-semibold text-accent'"
          :aria-pressed="byStudy" @click="byStudy = true">按合作研究合并 · {{ studies.length }}</button>
        <label v-if="preprints" class="text-xs sm:ml-auto">
          <input type="checkbox" v-model="hidePreprints"> 隐藏预印本（剩 {{ withoutPreprints.length }} 个对象）
        </label>
      </div>
      <p v-if="group.id === 'priority' && !priority.length" class="my-3 text-sm">当前条件下只查到预印本，可取消隐藏后查看。</p>
      <VisitStudies v-else-if="group.id === 'priority' && byStudy" :key="String(hidePreprints) + onlyAnalyzed" :studies="onlyAnalyzed ? visitStudies(rowsFor('priority')) : studies" :checked="checked" :saving="saving" @toggle="emit('toggle', $event)" />
      <template v-else>
      <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="row in resultsFor(group.id)" :key="row.id" class="space-y-2 break-words py-4 text-sm leading-6">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h4 class="font-semibold"><button type="button" class="text-accent hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
              <span class="ml-2 text-xs font-normal">{{ [collaborationLabels[row.scope], row.unit, row.city, unitTypes[row.unitType]].filter(Boolean).join(' · ') }}</span></h4>
            <label><input type="checkbox" :checked="checked(row)" :disabled="saving" :aria-label="'将' + row.name + '加入拜访清单'" @click.prevent="emit('toggle', row)"> {{ checked(row) ? '已在清单' : '加入拜访清单' }}</label>
          </div>
          <p><strong>调研理由　</strong>{{ screeningReason(row, data.visitPlan) }}</p>
          <WorkAttribution v-if="row.matchedWorks[0]?.attribution" :proof="row.matchedWorks[0].attribution" :subject="row.name" />
          <p v-if="row.sources[0]" class="text-xs leading-5 text-stone-600 dark:text-stone-400">
            <a v-if="safeExternalUrl(row.sources[0].url)" :href="safeExternalUrl(row.sources[0].url)" target="_blank" rel="noopener noreferrer"
              class="text-accent hover:underline">{{ row.sources[0].title }} ↗</a>
            <span v-else>{{ row.sources[0].title }}</span>
            <span class="ml-2">{{ [gradeLabel(row.sources[0].grade), row.sources[0].date].filter(Boolean).join(' · ') }}</span>
          </p>
          <p v-if="row.matchedIndicators.length"><strong>关联指标　</strong>{{ row.matchedIndicators.join('、') }}</p>
          <p v-if="row.limitedIndicators.length"><strong>需核对测试条件　</strong>{{ row.limitedIndicators.join('、') }}</p>
          <p v-if="visitReferenceOnly(row)" class="text-stone-600 dark:text-stone-400">同方向参考，暂无当前任务指标的直接依据。</p>
          <p v-if="row.taskFit && !visitReferenceOnly(row)">{{ row.taskFit }}</p>
          <div v-if="row.advice" class="space-y-1 border-l-2 border-teal-600 pl-3">
            <p><strong>{{ row.advice.partial ? '部分条件匹配' : '本次关注' }}　</strong>{{ row.advice.focus }}</p>
            <p>{{ row.adviceReason }}</p>
            <p><strong>希望带回　</strong>{{ row.advice.takeaway }}</p>
            <p><strong>还需核实　</strong>{{ row.advice.limit }} {{ row.advice.gap }}</p>
          </div>
          <p v-if="row.issues.length" class="font-semibold">具体问题</p>
          <ol v-if="row.issues.length" class="list-decimal space-y-1 pl-5" aria-label="具体问题">
            <li v-for="issue in row.issues" :key="JSON.stringify([issue.taskId,issue.indicator,issue.text])">
              {{ issue.text }}
              <RouterLink v-if="issue.topic" :to="{ name: 'ic-technology-topic', params:{ topicId:issue.topic }, query:{ progress:issue.progress } }"
                class="text-xs text-accent hover:underline">{{ issue.origin }}</RouterLink>
              <RouterLink v-else-if="issue.taskId" :to="{ name:'task-matching', params:{taskId:issue.taskId},query:{indicator:issue.indicator},hash:'#peer-comparison' }"
                class="text-xs text-accent hover:underline">{{ issue.origin }}</RouterLink>
              <a v-if="safeExternalUrl(issue.url || issue.source?.url)" :href="safeExternalUrl(issue.url || issue.source?.url)"
                class="ml-1 text-xs text-accent hover:underline" target="_blank" rel="noopener noreferrer">{{ issue.taskId || issue.topic ? '依据' : issue.origin }} ↗</a>
              <a v-if="issue.source?.url && issue.source.url !== issue.url && safeExternalUrl(issue.source.url)" :href="safeExternalUrl(issue.source.url)"
                class="ml-1 text-xs text-accent hover:underline" target="_blank" rel="noopener noreferrer">借力依据 ↗</a>
            </li>
          </ol>
          <p v-if="!row.issues.length" class="text-xs text-stone-600 dark:text-stone-400">现有资料还不足以提出有依据的具体问题。</p>
          <details class="text-sm">
            <summary class="cursor-pointer text-stone-600 hover:underline dark:text-stone-300">查看成果、分工和核实条件</summary>
            <div class="mt-2 space-y-2">
              <p v-if="screeningReason(row, data.visitPlan) !== row.reason">分组依据　{{ row.reason }}</p>
              <p v-if="row.publicationUnit && row.unit !== row.publicationUnit" class="text-xs">论文署名单位　{{ row.publicationUnit }}</p>
              <p v-if="row.scope !== 'person'" class="text-xs">
                关联人员　
                <template v-if="namedPeople(row).length">
                  <template v-for="p in namedPeople(row)" :key="p.id + p.name">
                    <button v-if="p.id" type="button" class="text-accent hover:underline" @click="openSubject(p.id)">{{ p.name }}</button>
                    <span v-else>{{ p.name }}</span>
                    <span class="mr-2">（{{ p.role }}）</span>
                  </template>
                </template>
                <span v-else>具体负责人待核实</span>
              </p>
              <template v-if="row.advice">
                <p v-if="row.advice.excerpt">所引片段　{{ row.advice.excerpt }}</p>
                <p v-if="row.advice.byline">论文署名可以核实，个人分工与资源仍需确认。</p>
                <p v-else-if="row.advice.boundary">{{ row.advice.boundary }}</p>
                <JudgmentSources v-if="row.adviceSource" :sources="[row.adviceSource]" />
                <PaperReadings v-if="!IS_STATIC && row.paperId" :key="row.paperId" :paper-id="row.paperId" visit />
              </template>
              <p v-if="row.taskFit && visitReferenceOnly(row)">{{ row.taskFit }}</p>
              <p v-if="row.sources[0]?.parties?.length" class="text-xs text-teal-700 dark:text-teal-300">
                {{ row.sources[0].trackName }} · {{ row.sources[0].studyId?.startsWith('arxiv:') ? '预印本' : '已发表论文' }} ·
                本方署名 {{ row.sources[0].parties.find(p => p.id === row.id)?.author }}
                <span v-if="row.sources.length > 1"> · 共 {{ row.sources.length }} 项合作依据</span>
              </p>
              <JudgmentSources class="mt-2" :sources="row.sources" />
              <div v-for="work in row.matchedWorks.filter(w => !w.studyId || w.benchmarks?.length || w.materialId)" :key="work.title" class="mt-2">
                <RouterLink v-if="work.materialId" :to="{ name:'discover-detail', params: { id: work.materialId }, query: { from: route.fullPath } }"
                  class="font-medium text-accent hover:underline">{{ work.studyId ? '查看站内资料 · ' + work.title.slice(0, 30) : work.title }}</RouterLink>
                <p v-else class="font-medium">{{ work.title }}</p>
                <p v-if="!work.studyId">{{ work.reason }}</p>
                <p v-if="!work.studyId && work.role && work.role !== work.reason">{{ work.role }}</p>
                <BenchmarkConditions v-if="work.benchmarks?.length" :benchmarks="work.benchmarks" />
                <JudgmentSources v-if="!work.studyId" :sources="work.sources" />
              </div>
              <p v-for="issue in row.issues.filter(i => i.hint)" :key="JSON.stringify([issue.taskId,issue.indicator,issue.text])">可借力点　{{ issue.hint }}</p>
            </div>
          </details>
        </li>
      </ul>
      <nav v-if="rowsFor(group.id).length > pageSize" class="flex items-center justify-end gap-3 text-sm">
        <button class="judgment-button" type="button" :disabled="pages[group.id] === 1" @click="changePage(group.id, -1)">上一页</button>
        第 {{ pages[group.id] }} / {{ Math.ceil(rowsFor(group.id).length / pageSize) }} 页
        <button class="judgment-button" type="button" :disabled="pages[group.id] * pageSize >= rowsFor(group.id).length" @click="changePage(group.id, 1)">下一页</button>
      </nav>
      </template>
    </details>
  </section>
</template>
