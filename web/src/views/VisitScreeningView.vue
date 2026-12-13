<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import BenchmarkConditions from '../components/BenchmarkConditions.vue'
import JudgmentSources from '../components/JudgmentSources.vue'
import { safeExternalUrl } from '../api/discovery'
import { collaborationLabels, openSubject } from '../research-subjects'
import { contactLabels, downloadJudgmentPdf, evidenceMarkdown, judgment, markdown, unitTypes, visitShortlist,
  taskTiers, type Contact, type SurveyResult, type Visit, type VisitGroup } from '../ic-judgment'

const route = useRoute()
const router = useRouter()
const filters = reactive({ task: '', direction: '', keyword: '', regions: [] as string[], types: [] as string[],
  scopes: [] as string[], capability: '', subject: '', organization: '', material: '' })
const data = ref<SurveyResult>()
const error = ref('')
const exporting = ref(false)
const exportError = ref('')
const pending = ref(false)
const selected = visitShortlist
const editing = ref('')
const contact = reactive<Contact>({ status: 'unknown', date: '', contact: '' })
const contactBusy = ref(false)
const contactError = ref('')
const queryVersion = ref(0)
const requested = ref(false)
const filled = computed(() => Object.values(filters).some(value => typeof value === 'string' ? value.trim() : value.length))
const count = computed(() => Object.values(data.value?.groups || {}).reduce((sum, rows) => sum + rows.length, 0))
const shortlist = computed(() => Object.values(selected))
const groups: { id: VisitGroup; name: string }[] = [
  { id: 'priority', name: '有实质合作记录' }, { id: 'potential', name: '有相关成果的合作候选' }, { id: 'other', name: '待核实的署名或成果线索' },
]
const filterLabels: Record<string, string> = { task: '任务', direction: '专题或主线', keyword: '方向关键词', capability: '关注能力',
  types: '单位类型', regions: '地区', subject: '指定对象', organization: '归属机构', scopes: '对象层级', material: '限定资料' }
const scopeOptions = Object.entries(collaborationLabels).filter(([id]) => id !== 'parent')
const autoSelect = ref('')

watch([() => route.query.subject, () => route.query.topic, () => route.query.add,
  () => route.query.task, () => route.query.organization, () => route.query.material], ([value, topic, add, task, organization, material]) => {
  filters.task = typeof task === 'string' && /^(rtl|hbm|local-[0-9a-f]{12})$/.test(task) ? task : ''
  filters.organization = typeof organization === 'string' ? organization : ''
  filters.material = typeof material === 'string' ? material : ''
  if (typeof value === 'string' && value) {
    autoSelect.value = add === '1' ? value : ''
    filters.subject = value
    requested.value = true
  } else {
    filters.subject = ''
    filters.direction = typeof topic === 'string' ? topic : ''
    requested.value = Boolean(filled.value)
  }
  queryVersion.value++
}, { immediate: true })

watch(queryVersion, async (_, __, cleanup) => {
  const request = new AbortController()
  cleanup(() => request.abort())
  const query = structuredFilters()
  const id = autoSelect.value
  pending.value = true
  error.value = ''
  try {
    const result = await judgment<SurveyResult>('/survey', 'POST', query, request.signal)
    if (request.signal.aborted) return
    data.value = result
    for (const candidate of Object.values(result.groups).flat()) {
      if (selected[candidate.id] || id === candidate.id) selected[candidate.id] = candidate
    }
    autoSelect.value = ''
  } catch (cause) {
    if (!request.signal.aborted) { error.value = (cause as Error).message; data.value = undefined }
  } finally {
    if (!request.signal.aborted) pending.value = false
  }
}, { immediate: true })

function structuredFilters() {
  return { ...filters, regions: [...filters.regions], types: [...filters.types], scopes: [...filters.scopes] }
}

function submit() {
  requested.value = true
  queryVersion.value++
}

function useRecommendedTopic(id: string) {
  filters.direction = id
  submit()
}

function clearScope(key: 'subject' | 'organization' | 'material') {
  if (key === 'material') {
    void router.replace({ query: { ...route.query, topic: filters.direction || undefined,
      task: filters.task || undefined, material: undefined } })
    return
  }
  filters[key] = ''
  requested.value = Boolean(filled.value)
  queryVersion.value++
}

function toggle(row: Visit) {
  if (selected[row.id]) delete selected[row.id]
  else selected[row.id] = row
}

function editContact(row: Visit) {
  editing.value = row.id
  contactError.value = ''
  Object.assign(contact, { status: row.contact.status, date: row.contact.date || '', contact: row.contact.contact })
}

async function saveContact(row: Visit) {
  contactBusy.value = true
  contactError.value = ''
  try {
    const saved = await judgment<Contact>('/contacts/' + encodeURIComponent(row.id), 'PUT',
      { status: contact.status, date: contact.date || null, contact: contact.contact })
    row.contact = saved
    if (selected[row.id]) selected[row.id] = { ...selected[row.id], contact: saved }
    editing.value = ''
  } catch (cause) {
    contactError.value = (cause as Error).message
  } finally { contactBusy.value = false }
}

function visitList() {
  return ['# 拜访清单', '', '> 内部使用 · ' + shortlist.value.length + ' 个对象', '',
    '| 拜访对象与归属 | 地区 | 公开关联人员 | 联系与经办 |',
    '| --- | --- | --- | --- |',
    ...shortlist.value.map(row => {
      const organization = row.unit && row.unit !== row.name ? row.unit : ''
      const people = row.people.map(person => person.name).join('、')
      const contactInfo = [contactLabels[row.contact.status],
        row.contact.date && '最近联系 ' + row.contact.date,
        row.contact.contact && '经办 ' + row.contact.contact].filter(Boolean).join(' · ')
      return '| ' + [[row.name, organization].filter(Boolean).join(' · '), row.city, people, contactInfo]
        .map(value => markdown(value || '未登记')).join(' | ') + ' |'
    })]
}

function meetingBrief() {
  return ['# 会见准备材料', '', '> 内部使用 · ' + shortlist.value.length + ' 个对象', '', ...shortlist.value.flatMap(row => {
    const workUrls = new Set(row.matchedWorks.flatMap(work => work.sources.map(source => source.url)))
    const otherSources = row.sources.filter(source => !workUrls.has(source.url))
    return [
      '## ' + markdown(row.name), '',
      '> ' + [row.unit !== row.name ? row.unit : '', collaborationLabels[row.scope], row.city].filter(Boolean).map(markdown).join(' · '),
      ...(row.publicationUnit && row.publicationUnit !== row.unit ? ['论文署名机构：' + markdown(row.publicationUnit)] : []),
      '', '对接价值：' + markdown(row.reason),
      ...(row.latest ? ['最近公开进展日期：' + markdown(row.latest)] : []),
      ...(row.matchedIndicators.length ? ['关联任务指标：' + row.matchedIndicators.map(markdown).join('、')] : []),
      ...(row.limitedIndicators.length ? ['有相关数据但口径不同：' + row.limitedIndicators.map(markdown).join('、')] : []),
      '', '### 建议议题', '',
      ...(row.issues.length ? row.issues.map(issue => '- ' + markdown(issue.text) + '（' + markdown(issue.origin) + '）' +
        (issue.url ? ' ' + evidenceMarkdown({ title: '议题依据', url: issue.url }) : '')) : ['暂无已整理的建议议题。']),
      '', '### 对接依据与验证条件', '',
      ...row.matchedWorks.flatMap(work => [
        markdown(work.title), markdown(work.reason),
        ...(work.role && work.role !== work.reason ? [markdown(work.role)] : []),
        '', ...work.sources.map(source => '- ' + evidenceMarkdown(source)), '',
        ...(work.benchmarks ?? []).flatMap(benchmark => [
          '> ' + markdown(benchmark.title),
          ...Object.entries(benchmark.conditions).map(([label, value]) => '> ' + markdown(label + '：' + value)),
          '> 公开结果：' + markdown(benchmark.result),
          '> 适用范围：' + markdown(benchmark.boundary),
          '> ' + evidenceMarkdown(benchmark.source), '',
        ]),
      ]),
      ...otherSources.map(source => '- ' + evidenceMarkdown(source)),
      ...(!row.matchedWorks.length && !otherSources.length ? ['暂无已关联的公开依据。'] : []),
      '', '### 会后记录', '',
      '可共享资料：________________　　下一步及负责人：________________', '',
    ]
  })]
}

async function exportVisit(prepare: boolean) {
  if (exporting.value) return
  const lines = prepare ? meetingBrief() : visitList()
  exporting.value = true
  exportError.value = ''
  try {
    await downloadJudgmentPdf(prepare ? '会见准备材料' : '拜访清单', lines.join('\n'), prepare ? 'meeting-brief' : 'visit-list')
  } catch {
    exportError.value = 'PDF 下载失败，请重试。'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div class="space-y-6">
    <header>
      <h2 class="font-serif text-3xl font-bold">调研对象筛选</h2>
      <p class="mt-2 text-sm">按任务、专题或具体能力筛选国内可对接的个人、课题组、院系与机构。</p>
    </header>

    <form class="grid gap-3 rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700 sm:grid-cols-2" @submit.prevent="submit">
      <div v-if="filters.material" class="flex flex-wrap items-baseline gap-x-3 gap-y-1 sm:col-span-2">
        <p><strong>限定资料</strong> {{ data?.options.material || '当前来源' }}</p>
        <button type="button" class="text-accent hover:underline" @click="clearScope('material')">清除资料限制</button>
      </div>
      <label>任务需求<select v-model="filters.task" class="judgment-field block w-full">
        <option value="">不限任务</option>
        <option v-for="task in data?.options.tasks" :key="task.id" :value="task.id">{{ task.title }}</option>
      </select></label>
      <label>专题或研究主线<select v-model="filters.direction" class="judgment-field block w-full">
        <option value="">不限方向</option><option value="ai-for-ic">AI for IC</option><option value="ic-for-ai">IC for AI</option>
        <option v-for="topic in data?.options.topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
      </select></label>
      <label>方向关键词<input v-model="filters.keyword" maxlength="160" class="judgment-field block w-full" placeholder="如 RISC-V"></label>
      <fieldset>
        <legend>所在地区（可多选）</legend>
        <div class="mt-2 flex flex-wrap gap-x-3 gap-y-1">
          <label v-for="region in data?.options.regions" :key="region"><input v-model="filters.regions" type="checkbox" :value="region"> {{ region }}</label>
        </div>
      </fieldset>
      <fieldset>
        <legend>单位类型（可多选）</legend>
        <div class="mt-2 flex flex-wrap gap-3">
          <label v-for="(label, id) in unitTypes" :key="id"><input v-model="filters.types" type="checkbox" :value="id"> {{ label }}</label>
        </div>
      </fieldset>
      <fieldset>
        <legend>对象层级（可多选）</legend>
        <div class="mt-2 flex flex-wrap gap-3">
          <label v-for="[id, label] in scopeOptions" :key="id"><input v-model="filters.scopes" type="checkbox" :value="id"> {{ label }}</label>
        </div>
      </fieldset>
      <label>关注能力<input v-model="filters.capability" maxlength="160" class="judgment-field block w-full" placeholder="如流片验证、先进封装"></label>
      <div class="flex flex-wrap items-end gap-3">
        <button v-if="filters.subject" type="button" class="text-accent hover:underline" @click="clearScope('subject')">清除指定对象</button>
        <button v-if="filters.organization" type="button" class="text-accent hover:underline" @click="clearScope('organization')">
          清除归属筛选 {{ data?.options.organization }}</button>
        <button type="submit" class="judgment-button" :disabled="!filled || pending">筛选对象</button>
      </div>
    </form>

    <section v-if="data?.recommendations?.length" aria-label="推荐专题" class="space-y-2 text-sm">
      <h3 class="font-medium">推荐专题</h3>
      <ul class="space-y-2">
        <li v-for="topic in data.recommendations" :key="topic.id" class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <button type="button" class="judgment-button" :disabled="pending || filters.direction === topic.id"
            @click="useRecommendedTopic(topic.id)">{{ filters.direction === topic.id ? '已使用' : '用此专题筛选' }} · {{ topic.name }}</button>
          <RouterLink :to="{ name: 'ic-technology-topic', params: { topicId: topic.id } }" class="text-accent hover:underline">
            查阅 {{ topic.materials }} 条资料</RouterLink>
          <span v-if="topic.terms.length" class="text-stone-600 dark:text-stone-300">{{ topic.terms.join('、') }}</span>
        </li>
      </ul>
    </section>
    <p v-if="pending" role="status" class="text-sm">正在读取研判资料…</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }} <button type="button" class="underline" @click="queryVersion++">重试</button></p>
    <p v-else-if="requested && data && !count && !pending" role="status" class="text-sm">
      <template v-if="data.taskAnalysis && filters.task">
        已按任务指标核对公开材料。当前条件下暂无有对应依据的国内合作对象。
        <RouterLink :to="{name:'task-matching',params:{taskId:filters.task},hash:'#peer-comparison'}" class="text-accent hover:underline">查看任务分析</RouterLink>
      </template>
      <template v-else>本库中暂无匹配对象。可放宽{{ data.relax.map(key => filterLabels[key]).join('、') || '当前筛选条件' }}。</template>
    </p>

    <aside v-if="shortlist.length" class="rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700" aria-label="拜访清单">
      <h3 class="font-semibold">拜访清单（{{ shortlist.length }}）</h3>
      <ul class="mt-2 flex flex-wrap gap-3">
        <li v-for="row in shortlist" :key="row.id">{{ row.name }} <button type="button" :aria-label="'移除' + row.name" class="text-accent underline" @click="toggle(row)">移除</button></li>
      </ul>
      <div class="mt-3 flex flex-wrap gap-3">
        <button type="button" class="judgment-button" :disabled="exporting" @click="exportVisit(false)">导出拜访清单 PDF</button>
        <button type="button" class="judgment-button" :disabled="exporting" @click="exportVisit(true)">导出会见准备材料 PDF</button>
        <span v-if="exporting" role="status">正在生成 PDF…</span>
        <p v-if="exportError" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ exportError }}</p>
      </div>
    </aside>

    <template v-if="data && count">
      <details v-for="group in (data.taskAnalysis ? taskTiers : groups)" :key="group.id" :open="!!data.taskAnalysis || group.id !== 'other'" class="rounded-lg border border-stone-200 p-4 dark:border-stone-700">
        <summary class="cursor-pointer font-serif text-xl font-bold">{{ group.name }}（{{ data.groups[group.id]?.length || 0 }}）</summary>
        <p v-if="!data.groups[group.id]?.length" class="mt-2 text-sm">当前条件下暂无符合该组依据要求的对象。</p>
        <ul v-else class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="row in data.groups[group.id]" :key="row.id" class="space-y-2 py-3 text-sm">
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <h4 class="font-semibold"><button type="button" class="text-accent hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
                <span class="ml-2 text-xs font-normal">{{ [collaborationLabels[row.scope], row.unit, row.city, unitTypes[row.unitType]].filter(Boolean).join(' · ') }}</span></h4>
              <label><input type="checkbox" :checked="!!selected[row.id]" @change="toggle(row)"> 加入拜访清单</label>
            </div>
            <p v-if="row.publicationUnit && row.publicationUnit !== row.unit">论文署名机构 {{ row.publicationUnit }}</p>
            <p v-if="row.people.length">公开关联人员
              <button v-for="person in row.people" :key="person.id" type="button" class="ml-2 text-accent hover:underline" @click="openSubject(person.id)">{{ person.name }}</button>
            </p>
            <p v-if="row.publicationPeople?.length">论文署名人员
              <button v-for="person in row.publicationPeople" :key="person.id" type="button" class="ml-2 text-accent hover:underline"
                @click="openSubject(person.id)">{{ person.name }}</button>
            </p>
            <p>{{ row.reason }}</p>
            <p v-if="row.matchedIndicators.length"><strong>关联任务指标</strong> {{ row.matchedIndicators.join('、') }}</p>
            <p v-if="row.limitedIndicators.length"><strong>有相关数据但口径不同</strong> {{ row.limitedIndicators.join('、') }}</p>
            <details class="rounded border border-stone-200 px-3 py-2 dark:border-stone-700">
              <summary class="cursor-pointer font-medium">对接依据</summary>
              <JudgmentSources class="mt-2" :sources="row.sources" />
              <div v-for="work in row.matchedWorks" :key="work.title" class="mt-2">
                <RouterLink v-if="work.materialId" :to="{ name:'discover-detail', params: { id: work.materialId }, query: { from: route.fullPath } }"
                  class="font-medium text-accent hover:underline">{{ work.title }}</RouterLink>
                <p v-else class="font-medium">{{ work.title }}</p>
                <p>{{ work.reason }}</p>
                <p v-if="work.role && work.role !== work.reason">{{ work.role }}</p>
                <BenchmarkConditions v-if="work.benchmarks?.length" :benchmarks="work.benchmarks" />
                <JudgmentSources :sources="work.sources" />
              </div>
            </details>
            <ul v-if="row.issues.length" class="ml-4 list-disc space-y-1">
              <li v-for="issue in row.issues" :key="issue.text">{{ issue.text }}
                <RouterLink v-if="issue.topic" :to="{ name: 'ic-technology-topic', params: { topicId: issue.topic } }" class="text-accent hover:underline">{{ issue.origin }}</RouterLink>
                <RouterLink v-else-if="issue.taskId" :to="{ name: 'task-matching', params: { taskId: issue.taskId }, hash: '#peer-comparison' }" class="text-accent hover:underline">{{ issue.origin }}</RouterLink>
                <a v-else-if="safeExternalUrl(issue.url)" :href="safeExternalUrl(issue.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ issue.origin }} ↗</a>
                <span v-else>{{ issue.origin }}</span>
              </li>
            </ul>
            <p v-else>建议议题待补充依据。</p>
            <div v-if="!IS_STATIC" class="flex flex-wrap items-center gap-3">
              <span>{{ [contactLabels[row.contact.status], row.contact.date, row.contact.contact].filter(Boolean).join(' · ') }}</span>
              <button type="button" class="text-accent hover:underline" @click="editing === row.id ? editing = '' : editContact(row)">登记联系状态</button>
            </div>
            <form v-if="editing === row.id" class="flex flex-wrap items-end gap-2 rounded border p-3 dark:border-stone-700" @submit.prevent="saveContact(row)">
              <label>联系状态<select v-model="contact.status" class="judgment-field block">
                <option v-for="(label, id) in contactLabels" :key="id" :value="id">{{ label }}</option>
              </select></label>
              <label v-if="contact.status === 'contacted'">最近联系<input v-model="contact.date" required type="date" class="judgment-field block"></label>
              <label v-if="contact.status !== 'unknown'">内部经办人<input v-model="contact.contact" maxlength="80" class="judgment-field block"></label>
              <button type="submit" class="judgment-button" :disabled="contactBusy">保存联系记录</button>
              <p v-if="contactError" role="alert" class="w-full text-red-700 dark:text-red-400">{{ contactError }}</p>
            </form>
          </li>
        </ul>
      </details>
    </template>
  </div>
</template>
