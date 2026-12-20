<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import BenchmarkConditions from './BenchmarkConditions.vue'
import JudgmentSources from './JudgmentSources.vue'
import VisitStudies from './VisitStudies.vue'
import { safeExternalUrl } from '../api/discovery'
import { collaborationLabels, openSubject } from '../research-subjects'
import { unitTypes, visitStudies, visitReferenceOnly, type SurveyResult, type Visit, type VisitGroup } from '../ic-judgment'

// The public, offline demo has no recommendation API. Its exported examples
// are the only results, independent of the local research workbench.
const props = defineProps<{ data: SurveyResult; selected: Record<string, Visit> }>()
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
  return [{ ...row, sources, matchedWorks: row.matchedWorks.filter(w => !w.studyId?.startsWith('arxiv:')) }]
}))
const priority = computed(() => hidePreprints.value ? withoutPreprints.value : allPriority.value)
const studies = computed(() => hidePreprints.value ? visitStudies(priority.value) : allStudies.value)
const groups: { id: VisitGroup; name: string; hint: string }[] = [
  { id: 'priority', name: '有相关 AI 合作', hint: '有论文、项目或应用记录可查。合作分工和能否达到所需指标，仍需向对方核实。' },
  { id: 'potential', name: '有相关成果', hint: '近三年有高水平成果、国家级项目或重要奖项，尚未查到与本次调研相关的 AI 合作记录。' },
  { id: 'other', name: '待核实线索', hint: '有相关署名、报道或其他成果，建议先核实参与情况和实际分工。' },
]
const pageSize = 5
const pages = reactive({ priority: 1, potential: 1, other: 1 })
const rowsFor = (id: VisitGroup) => id === 'priority' ? priority.value : (props.data.groups[id] || [])
const resultsFor = (id: VisitGroup) => rowsFor(id).slice((pages[id]-1) * pageSize, pages[id] * pageSize)
watch(hidePreprints, () => { pages.priority = 1 })
function changePage(id: VisitGroup, delta: number) {
  pages[id] += delta
  document.getElementById('visits-' + id)?.scrollIntoView({block:'start'})
}
const visibleGroups = computed(() => groups.filter(g => props.data.groups[g.id]?.length))
</script>

<template>
  <p v-if="!visibleGroups.length" role="status" class="text-sm">当前条件下没有找到有相关依据的对象。可以调整关键词或研究方向。</p>
  <section v-else class="space-y-4" aria-label="公开筛选结果">
    <details v-for="(group, index) in visibleGroups" :key="group.id" :id="'visits-' + group.id"
      :open="index === 0" class="rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-700 dark:bg-stone-900">
      <summary class="cursor-pointer font-serif text-lg font-bold">{{ group.name }}（{{ rowsFor(group.id).length }}）</summary>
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
      <VisitStudies v-else-if="group.id === 'priority' && byStudy" :key="String(hidePreprints)" :studies="studies" :selected="selected" @toggle="emit('toggle', $event)" />
      <template v-else>
      <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="row in resultsFor(group.id)" :key="row.id" class="space-y-2 break-words py-4 text-sm leading-6">
          <div class="flex flex-wrap items-baseline justify-between gap-2">
            <h4 class="font-semibold"><button type="button" class="text-accent hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
              <span class="ml-2 text-xs font-normal">{{ [collaborationLabels[row.scope], row.unit, row.city, unitTypes[row.unitType]].filter(Boolean).join(' · ') }}</span></h4>
            <label><input type="checkbox" :checked="!!selected[row.id]" :aria-label="'将' + row.name + '加入拜访清单'" @change="emit('toggle', row)"> {{ selected[row.id] ? '已在清单' : '加入拜访清单' }}</label>
          </div>
          <p v-if="row.matchedIndicators.length"><strong>关联指标　</strong>{{ row.matchedIndicators.join('、') }}</p>
          <p v-if="row.limitedIndicators.length"><strong>需核对测试条件　</strong>{{ row.limitedIndicators.join('、') }}</p>
          <p v-if="visitReferenceOnly(row)" class="text-stone-600 dark:text-stone-400">同方向参考，暂无当前任务指标的直接依据。</p>
          <p><strong>{{ group.id === 'other' ? '相关线索' : '相关工作' }}　</strong>{{ group.id === 'priority' ? row.reason : row.matchedWorks[0]?.title || row.reason }}
            <a v-if="row.sources[0]" :href="safeExternalUrl(row.sources[0].url)" target="_blank" rel="noopener noreferrer" class="whitespace-nowrap text-accent hover:underline">查看来源 ↗</a>
          </p>
          <p v-if="row.taskFit && !visitReferenceOnly(row)">{{ row.taskFit }}</p>
          <p v-if="row.issues[0]" class="border-l-2 border-teal-700 pl-3 dark:border-teal-400"><strong>本次想核实　</strong>{{ row.issues[0].text }}</p>
          <details class="text-sm">
            <summary class="cursor-pointer text-stone-600 hover:underline dark:text-stone-300">查看依据和更多问题</summary>
            <div class="mt-2 space-y-2">
              <p v-if="group.id !== 'priority'">{{ row.reason }}</p>
              <p v-if="row.taskFit && visitReferenceOnly(row)">{{ row.taskFit }}</p>
              <p v-if="!row.sources[0]?.studyId && row.publicationUnit && row.publicationUnit !== row.unit">论文署名机构 {{ row.publicationUnit }}</p>
              <p v-if="!row.sources[0]?.studyId && row.people.length">公开关联人员
                <button v-for="person in row.people" :key="person.id" type="button" class="ml-2 text-accent hover:underline" @click="openSubject(person.id)">{{ person.name }}</button>
              </p>
              <p v-if="row.sources[0]?.parties?.length" class="text-xs text-teal-700 dark:text-teal-300">
                {{ row.sources[0].trackName }} · {{ row.sources[0].studyId?.startsWith('arxiv:') ? '预印本' : '已发表论文' }} ·
                本方署名 {{ row.sources[0].parties.find(p => p.id === row.id)?.author }}
                <span v-if="row.sources.length > 1"> · 共 {{ row.sources.length }} 项合作依据</span>
              </p>
              <p v-else-if="row.publicationPeople?.length">论文署名人员
                <button v-for="person in row.publicationPeople" :key="person.id" type="button" class="ml-2 text-accent hover:underline"
                  @click="openSubject(person.id)">{{ person.name }}</button>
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
              <ul v-if="row.issues.length" class="ml-4 list-disc space-y-1 leading-6">
                <li v-for="(issue, i) in row.issues" :key="issue.text">{{ i === 0 ? '问题依据　' : issue.text }}
                  <RouterLink v-if="issue.topic" :to="{ name: 'ic-technology-topic', params: { topicId: issue.topic }, query:{progress:issue.progress} }" class="text-accent hover:underline">{{ issue.origin }}</RouterLink>
                  <RouterLink v-else-if="issue.taskId" :to="{ name: 'task-matching', params: { taskId: issue.taskId }, query:{indicator: issue.indicator}, hash: '#peer-comparison' }" class="text-accent hover:underline">{{ issue.origin }}</RouterLink>
                  <a v-else-if="safeExternalUrl(issue.url)" :href="safeExternalUrl(issue.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ issue.origin }} ↗</a>
                  <span v-else>{{ issue.origin }}</span>
                  <a v-if="issue.taskId && issue.url && issue.url !== issue.source?.url" class="ml-2 text-accent hover:underline" :href="safeExternalUrl(issue.url)" target="_blank" rel="noopener noreferrer">缺口依据 ↗</a>
                  <p v-if="issue.hint">{{ issue.hint }}</p>
                  <JudgmentSources v-if="issue.source" :sources="[issue.source]" />
                </li>
              </ul>
              <p v-else>建议议题待补充依据。</p>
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
