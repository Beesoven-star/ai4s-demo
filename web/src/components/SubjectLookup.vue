<script setup lang="ts">
import { computed, defineAsyncComponent, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { START_LOCATION, useRoute, useRouter } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import { IS_STATIC } from '../static-mode'
import BenchmarkConditions from './BenchmarkConditions.vue'
import WorkAssessment from './WorkAssessment.vue'
import JudgmentSources from './JudgmentSources.vue'
import PaperReadings from './PaperReadings.vue'
import { contactLabels, downloadJudgmentPdf, evidenceMarkdown, evaluationLabels, gradeLabel, judgment, markdown, visitShortlist,
  type Capability, type Contact, type SurveyResult, type Visit, type Work } from '../ic-judgment'
import { emptyFilters } from '../visit-screening'
import { livePeople, refreshBook, saveExploratory } from '../visit-book'
import { useSubjectFollow } from '../composables/useSubjectFollow'
import {
  closeSubject, findSubject, formalTopicNames, openSubject, openSubjectLead, openSubjectName, searchSubjects, selectedSubject, subjectLeadForReview as lead,
  collaborationLabels, namedCandidates, namedSubject, refreshSubjectAffiliations, refreshSubjects, searchSubjectLeads, subjectDescriptor, subjectKindLabels,
  leadStatusLabel, subjectSources, subjectTopics, subjectsReviewedOn,
  type SubjectLead,
} from '../research-subjects'

const SubjectLeadReview = defineAsyncComponent(() => import('./SubjectLeadReview.vue'))
const SubjectPublicProfile = defineAsyncComponent(() => import('./SubjectPublicProfile.vue'))
defineProps<{ showSearch: boolean }>()
const route = useRoute()
const query = ref('')
const expanded = ref(false)
const drawer = ref<HTMLDialogElement>()
let startedOnBackdrop = false
const leads = ref<SubjectLead[]>([])
const searchState = ref<'idle' | 'loading' | 'done' | 'error'>('idle')
const catalogError = ref('')
const drawerOpen = computed(() => Boolean(selectedSubject.value || lead.value || namedSubject.value))
const results = computed(() => searchSubjects(query.value))
const parent = computed(() => findSubject(selectedSubject.value?.parentId ?? ''))
const publicationInstitution = computed(() => findSubject(selectedSubject.value?.publicationInstitutionId ?? ''))
const nameOptions = computed(() => namedSubject.value ? namedCandidates(namedSubject.value.name, namedSubject.value.kind) : [])
const capability = ref<Capability>()
const { follows, following, unread, count: updateCount, error: followError, checking,
  refresh: refreshFollows, save: saveFollow, markViewed } = useSubjectFollow(computed(() => selectedSubject.value?.id || ''), capability)
const showFollows = ref(false)
const adding = ref('')
const visitError = ref('')
const listed = computed(() => !!selectedSubject.value && (IS_STATIC
  ? !!visitShortlist[selectedSubject.value.id] : livePeople.value.has(selectedSubject.value.id)))
watch(() => selectedSubject.value?.id, id => { if (id && !IS_STATIC) void refreshBook() }, {immediate:true})
const visitListRoute = computed(() => IS_STATIC ? { name: 'visit-screening', hash: '#visit-list',
  query: route.name === 'visit-screening' ? route.query : {} } : { name:'visit-screening', query:{view:'book', person:selectedSubject.value?.id} })
const selectedEvidenceTopic = ref('')
const evidenceLimit = ref(3)
const partnerLimit = ref(5)
const topics = computed(() => {
  if (!capability.value?.formalTopics) return subjectTopics.filter(topic => selectedSubject.value?.topics.includes(topic.id))
  const names = capability.value.formalTopics
  const ids = new Set(capability.value.results.flatMap(result => result.formalTopics || []))
  return [...ids].flatMap(id => names[id] ? [{ id, name: names[id] }] : [])
})
const contact = ref<Contact>()
const cardError = ref('')
const exporting = ref(false)
const visitSubject = selectedSubject
const taskChoice = ref('')
const taskId = computed(() => {
  const task = capability.value?.tasks?.find(t => t.id === taskChoice.value) || capability.value?.tasks?.[0]
  if (task) return task.id
  if (!IS_STATIC) return ''
  const ids = selectedSubject.value?.topics || []
  return ids.includes('rtl') ? 'rtl' : ids.some(id => ['hbm', 'pim', 'chiplet'].includes(id)) ? 'hbm' : ''
})
const allCardResults = computed<Work[]>(() => {
  const subject = selectedSubject.value
  if (!subject) return []
  if (capability.value) return capability.value.results
  return subject.results.map(result => ({ ...result, date: String(result.year), reason: result.role,
    grade: '待核定', evaluation: {}, sources: subjectSources(result.sources, subject.sources) }))
})
const filteredCardResults = computed(() => allCardResults.value.filter(result =>
  !selectedEvidenceTopic.value || result.formalTopics?.includes(selectedEvidenceTopic.value)))
const cardResults = computed(() => filteredCardResults.value.slice(0, evidenceLimit.value))
const verified = computed(() => filteredCardResults.value.filter(work => ['A', 'B'].includes(work.grade)))
const mainWork = computed(() => verified.value.find(w => w.level || w.stage) || verified.value[0])
const reviewedThrough = computed(() => [selectedSubject.value?.reviewedOn,
  ...allCardResults.value.flatMap(w => [w.reviewedOn, ...(w.sources?.map(s => s.reviewedOn) || [])])]
  .filter((v): v is string => !!v).sort().pop())
const workReviewDate = (work: Work) => [work.reviewedOn, ...(work.sources?.map(s => s.reviewedOn) || [])]
  .filter((v): v is string => !!v).sort().pop()
const positioning = computed(() => {
  const work = mainWork.value
  if (!work && selectedSubject.value?.publicProfile?.projects.some(p => p.awardKey)) {
    return '已核对科研项目的承担记录。具体成果和指标完成情况仍需单独核实。'
  }
  if (!work) return allCardResults.value.length ? '目前只有署名或报道线索，具体分工和成果阶段待核实。' : '尚未收录可核实的成果，阶段待确认。'
  const stage = work.level && capability.value?.stages?.[work.level]
    ? '第 ' + work.level + ' 级' + capability.value.stages[work.level] : work.stage || '阶段待核实'
  const direction = work.route || work.evaluation?.bottleneck || work.formalTopics?.map(key => capability.value?.formalTopics?.[key]).find(Boolean)
  return (direction ? direction.replace(/[。.]$/, '') + '，' : '') + '该项公开成果为' + stage + '。'
})
const ambiguity = computed(() => results.value.filter(row => row.exact).length > 1)

async function addVisit() {
  const subject = selectedSubject.value
  if (!subject || adding.value || listed.value) return
  const id = subject.id
  adding.value = id
  visitError.value = ''
  try {
    const response = await judgment<SurveyResult>('/survey', 'POST', { ...emptyFilters(), subject: id })
    if (selectedSubject.value?.id !== id || listed.value) return
    const row = Object.values(response.groups).flat().find(r => r.id === id)
    const purpose = '从能力卡加入 · 调研方向待补'
    if (row) {
      if (!IS_STATIC) await saveExploratory(row, purpose)
      else visitShortlist[id] = { ...row, fromCard: true, purpose }
      return
    }
    // Manual choices outside the recommendation pool do not gain a group or a score.
    const works = cardResults.value.flatMap(w => {
      const sources = (w.sources || []).filter(s => s.grade !== 'internal' && safeExternalUrl(s.url))
      return !sources.length || w.grade === 'internal' ? [] : [{ ...w, role: w.role || '', sources }]
    })
    const choice: Visit = { id, name: subject.name, scope: subject.collaborationScope || subject.kind,
      purpose, fromCard: true, city: subject.city, unitType: '', unit: subject.affiliation || parent.value?.name || '',
      publicationUnit: publicationInstitution.value?.name || '', people: [], matchedWorks: works,
      matchedIndicators: [], limitedIndicators: [], latest: works.map(w => w.date).sort().pop() || '',
      reason: '人工暂存，具体团队、调研目标及参与条件待核实。', sources: works.flatMap(w => w.sources),
      issues: [], contact: contact.value || { status: 'unknown', date: '', contact: '' } }
    if (!IS_STATIC) await saveExploratory(choice, purpose)
    else visitShortlist[id] = choice
  } catch {
    if (selectedSubject.value?.id === id) visitError.value = '暂时无法核对调研依据，未加入清单，请重试。'
  } finally { adding.value = '' }
}

function headingMaterial(result: Work) {
  const link = result.materialLinks?.find(item => item.id === result.materialId)
  return link?.kind === 'news' && link.title !== result.title ? undefined : result.materialId
}

watch(selectedEvidenceTopic, () => { evidenceLimit.value = 3 })

let pending: AbortController | undefined

onMounted(async () => {
  if (!IS_STATIC) void judgment<{topics:Record<string,string>}>('/tasks').then(data => { formalTopicNames.value = data.topics }).catch(() => {})
  try {
    await refreshSubjects(true)
    if (!IS_STATIC) void refreshSubjectAffiliations().catch(() => { catalogError.value = '已加载主体库，部分论文署名机构暂未加载。' })
  } catch (cause) {
    catalogError.value = cause instanceof Error ? cause.message : '暂时无法读取正式主体库'
  }
})

watch(drawerOpen, (open) => {
  const dialog = drawer.value
  if (!dialog) return
  if (open && !dialog.open) dialog.showModal()
  if (!open && dialog.open) dialog.close()
}, { flush: 'post' })

watch(selectedSubject, async (subject, previous, cleanup) => {
  visitError.value = ''
  showFollows.value = false
  capability.value = undefined
  selectedEvidenceTopic.value = ''
  taskChoice.value = ''
  if (drawer.value && subject?.id !== previous?.id) drawer.value.scrollTop = 0
  evidenceLimit.value = 3
  partnerLimit.value = 5
  contact.value = undefined
  cardError.value = ''
  if (!subject) return
  if (IS_STATIC) {
    const { publicData } = await import('../api/public-judgment')
    const data = await publicData()
    if (selectedSubject.value?.id === subject.id && data.cards[subject.id]) capability.value = { ...data.cards[subject.id],
      formalTopics: Object.values(data.comparisons)[0]?.formalTopics, stages: Object.values(data.comparisons)[0]?.stages }
    return
  }
  const request = new AbortController()
  cleanup(() => request.abort())
  const results = await Promise.allSettled([
    judgment<Capability>('/cards/' + encodeURIComponent(subject.id), 'GET', undefined, request.signal),
    judgment<Contact>('/contacts/' + encodeURIComponent(visitSubject.value?.id || subject.id), 'GET', undefined, request.signal),
  ])
  if (request.signal.aborted) return
  if (results[0].status === 'fulfilled') capability.value = results[0].value
  if (results[1].status === 'fulfilled') contact.value = results[1].value
  if (results.some(result => result.status === 'rejected')) cardError.value = '部分研判详情暂时无法读取。'
}, { flush: 'sync' })

async function chooseName(id: string) {
  const lookup = namedSubject.value
  if (!lookup) return
  if (!IS_STATIC && lookup.remember !== false) {
    try {
      await judgment('/name-choice', 'PUT', { name: lookup.name, context: lookup.context, subjectId: id })
    } catch {
      if (lookup !== namedSubject.value) return
      choose(id)
      cardError.value = '已打开主体，当前名称确认未能保存。'
      return
    }
  }
  if (lookup === namedSubject.value) choose(id)
}

async function exportCard() {
  const subject = selectedSubject.value
  if (!subject || exporting.value) return
  const works = (verified.value.length ? verified.value : filteredCardResults.value).slice(0, 3)
  const partners = capability.value?.partners.slice(0, 3) ?? []
  const trim = (value: string, length = 56) => {
    const text = value.replace(/\s+/g, ' ').trim()
    return markdown(text.length > length ? text.slice(0, length - 1) + '…' : text)
  }
  const profile = [collaborationLabels[subject.collaborationScope || subject.kind], subject.city,
    subject.affiliation || parent.value?.name || publicationInstitution.value?.name]
    .filter(Boolean).map(value => trim(value!, 48)).join(' · ')
  const reviewed = subject.recordBasis === 'bibliographic' && subject.indexedThrough ? '论文署名索引截至 ' + subject.indexedThrough :
    reviewedThrough.value ? '档案最近核对 ' + reviewedThrough.value : '档案核对日期待补'
  const rows = ['# ' + trim(subject.name, 88), '', '> ' + profile,
    ...(parent.value && subject.affiliation && parent.value.name !== subject.affiliation ? ['> 上级机构　' + trim(parent.value.name)] : []),
    '', trim(positioning.value, 98), '',
    ...(topics.value.length ? ['方向　' + topics.value.slice(0, 3).map(topic => trim(topic.name, 24)).join('、'), ''] : []),
    '## 代表成果与依据', '',
    ...works.flatMap(work => [
      '### ' + trim(work.title, 92), '',
      '> ' + [work.date, work.stage || '阶段待核实'].filter(Boolean).map(value => trim(value, 26)).join(' · ') + '　' +
      (work.sources?.length ? evidenceMarkdown({ ...work.sources[0], title: '原始依据', grade:work.grade }) : gradeLabel(work.grade)), '',
      trim(work.reason, 76),
      ...(Object.keys(work.evaluation).length ? [Object.entries(work.evaluation).map(([key, value]) =>
        evaluationLabels[key] + '　' + trim(value, 36)).join('　')] : ['三维评价待核实。']), '',
    ]),
    ...(works.length ? [] : ['暂无已核实的代表成果。', '']),
    '## 合作伙伴与署名线索', '',
    ...partners.map(row => '- ' + trim(row.name, 30) + ' · ' + markdown(row.form) + ' · ' + row.sources.length + ' 条依据　' +
      (row.sources[0] ? evidenceMarkdown({ ...row.sources[0], title:'核对出处' }) : '')),
    ...(partners.length ? [] : ['本库暂无合作记录。']),
    '', '> ' + markdown(reviewed) + ' · 仅列本库部分公开记录，署名不代表当前任职。']
  exporting.value = true
  try {
    await downloadJudgmentPdf(subject.name + ' - 能力卡', rows.join('\n'), 'capability')
  } catch {
    cardError.value = '能力卡 PDF 下载失败，请重试。'
  } finally {
    exporting.value = false
  }
}

function printCard() {
  document.body.classList.add('printing-capability-card')
  window.addEventListener('afterprint', () => document.body.classList.remove('printing-capability-card'), { once: true })
  window.print()
}

watch(useRouter().currentRoute, (next, previous) => {
  // The global lookup is usable before the first lazy view finishes loading.
  if (previous === START_LOCATION || previous.fullPath === next.fullPath) return
  expanded.value = false
  closeDrawer()
})

watch(query, () => {
  pending?.abort()
  leads.value = []
  searchState.value = 'idle'
}, { flush: 'sync' })
onBeforeUnmount(() => {
  pending?.abort()
})

function leaveSearch(event: FocusEvent) {
  const area = event.currentTarget
  if (area instanceof HTMLElement && event.relatedTarget instanceof Node && area.contains(event.relatedTarget)) return
  expanded.value = false
}

function choose(id: string) {
  expanded.value = false
  openSubject(id)
}

async function chooseSearch(id: string) {
  const remember = ambiguity.value && results.value.some(hit => hit.exact && hit.subject.id === id)
  choose(id)
  if (!remember || IS_STATIC) return
  try {
    await judgment('/name-choice', 'PUT', { name: query.value.trim(), context: 'quick-lookup', subjectId: id })
  } catch {
    if (selectedSubject.value?.id === id) cardError.value = '本次已打开，未能保存快查选择。'
  }
}

function review(candidate: SubjectLead) {
  expanded.value = false
  openSubjectLead(candidate)
}

function closeDrawer() {
  closeSubject()
}

function onBackdrop(event: MouseEvent) {
  const dialog = drawer.value
  if (!dialog || event.target !== dialog) return false
  const { left, right, top, bottom } = dialog.getBoundingClientRect()
  return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom
}

function dismissFromBackdrop(event: MouseEvent) {
  if (selectedSubject.value && startedOnBackdrop && onBackdrop(event)) closeDrawer()
  startedOnBackdrop = false
}

function saved(id: string) {
  leads.value = leads.value.filter(candidate => candidate.id !== lead.value?.id)
  choose(id)
}

function submit() {
  const [first] = results.value
  if (ambiguity.value) {
    expanded.value = false
    void openSubjectName(query.value.trim(), 'quick-lookup')
    return
  }
  if (first?.exact || (first?.qualified && results.value.filter(hit => hit.qualified).length === 1)) {
    choose(first.subject.id)
    return
  }
  void lookupLeads()
}

async function lookupLeads() {
  expanded.value = true
  const term = query.value.trim()
  if (IS_STATIC || term.length < 2 || term.length > 160) return
  pending?.abort()
  const request = new AbortController()
  pending = request
  searchState.value = 'loading'
  leads.value = []
  try {
    const candidates = await searchSubjectLeads(term, request.signal)
    if (request.signal.aborted) return
    leads.value = candidates
    searchState.value = 'done'
  } catch {
    if (!request.signal.aborted) searchState.value = 'error'
  }
}
</script>

<template>
  <div v-if="showSearch" class="relative z-20 mb-5 max-w-xl text-sm" @focusout="leaveSearch" @keydown.esc="expanded = false">
    <form role="search" aria-label="人和机构快查" @submit.prevent="submit">
      <div class="mb-1.5 flex flex-wrap items-center justify-between gap-2">
        <label for="subject-search" class="font-medium">人和机构快查</label>
        <button v-if="!IS_STATIC && follows.length" type="button" class="text-accent hover:underline"
          :aria-expanded="showFollows" @click="showFollows = !showFollows; expanded = false">
          已关注 {{ follows.length }} 个对象<span v-if="updateCount" class="ml-1 rounded bg-teal-700 px-2 py-0.5 text-xs text-white" aria-live="polite">{{ updateCount }} 条新进展</span>
        </button>
      </div>
      <div class="flex gap-2">
        <input id="subject-search" v-model="query" type="search" autocomplete="off" maxlength="160" placeholder="姓名、团队或机构，可在姓名后加单位"
          class="min-w-0 flex-1 rounded-md border border-stone-300 bg-white px-3 py-2 dark:border-stone-700 dark:bg-stone-900"
          @focus="expanded = true" @input="expanded = true" />
        <button type="submit" class="rounded-md border border-stone-300 px-3 py-2 font-medium text-accent hover:underline dark:border-stone-700">查询</button>
      </div>
    </form>
    <section v-if="showFollows && follows.length" aria-label="关注的对象" class="mt-2 rounded-md border border-stone-200 p-3 dark:border-stone-700">
      <div class="flex flex-wrap items-center justify-between gap-1 text-xs">
        <p>关注保存在本浏览器。重新打开或切回页面时检查公开材料。</p>
        <button type="button" :disabled="checking" class="text-accent hover:underline" @click="refreshFollows">{{ checking ? '检查中…' : '检查新进展' }}</button>
      </div>
      <div v-for="item in follows" :key="item.id" class="mt-2 flex items-baseline justify-between gap-3">
        <button v-if="findSubject(item.id)" type="button" class="min-w-0 break-words text-left text-accent hover:underline" @click="openSubject(item.id)">
          {{ findSubject(item.id)?.name }} · {{ item.unread.length ? item.unread.length + ' 条新进展' : '暂无新增' }}
        </button>
        <span v-else>档案暂不可用</span>
        <button type="button" class="shrink-0 text-xs hover:underline" @click="saveFollow(item.id)">取消关注</button>
      </div>
    </section>
    <p v-if="followError && !drawerOpen" role="status" class="mt-1 text-xs text-amber-800 dark:text-amber-200">{{ followError }}</p>
    <p v-if="catalogError" role="status" class="mt-1 text-xs text-red-700 dark:text-red-400">{{ catalogError }}</p>
    <div v-if="expanded && query.trim()" id="subject-lookup-results"
      class="absolute inset-x-0 top-full mt-1 max-h-80 overflow-auto rounded-md border border-stone-200 bg-white shadow-lg dark:border-stone-700 dark:bg-stone-900">
      <p v-if="IS_STATIC && !results.length" role="status" class="px-3 py-3 text-stone-600 dark:text-stone-300">
        未收录。待核对线索与建档功能可在本地完整版使用。
      </p>
      <ul v-if="results.length" class="divide-y divide-stone-200 dark:divide-stone-700" aria-label="快查候选">
        <li v-if="results.filter(row => row.exact || row.qualified).length > 1" class="px-3 py-2 text-xs">可能为同一人或同名对象，待确认。请核对单位、方向、代表作和年份。<template v-if="ambiguity && !IS_STATIC">本机将记住快查选择，可重新点选。</template></li>
        <li v-for="{ subject, publicationAffiliation } in results" :key="subject.id">
          <button type="button" class="block w-full px-3 py-2 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="chooseSearch(subject.id)">
            <span class="font-medium">{{ subject.name }}</span>
            <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ collaborationLabels[subject.collaborationScope || subject.kind] }}</span>
            <span class="mt-1 block text-xs text-stone-600 dark:text-stone-300">
              {{ subjectDescriptor(subject) }}
            </span>
            <span v-if="publicationAffiliation" class="mt-1 block text-xs text-stone-600 dark:text-stone-300">
              论文署名 {{ publicationAffiliation }}
            </span>
          </button>
        </li>
      </ul>
      <template v-if="!IS_STATIC">
        <button v-if="results.length" type="button"
          class="block w-full border-t border-stone-200 px-3 py-2 text-left text-accent hover:underline dark:border-stone-700"
          @click="lookupLeads()">同时查找论文署名</button>
        <p v-if="searchState === 'loading'" role="status" class="px-3 py-2">正在查找论文署名…</p>
        <p v-else-if="searchState === 'error'" role="alert" class="px-3 py-2">读取论文线索失败，请重试。</p>
        <p v-else-if="searchState === 'idle' && !results.length" class="px-3 py-2">
          {{ query.trim().length < 2 ? '至少输入两个字符可查找论文署名。' : '点击查询或按回车查找论文署名。' }}
        </p>
        <p v-else-if="searchState === 'done' && !results.length && !leads.length" role="status" class="px-3 py-2">
          暂未找到对应的档案或论文署名，可尝试作者的英文名或机构全称。
        </p>
        <p v-else-if="searchState === 'done' && results.length && !leads.length" role="status" class="px-3 py-2">没有其他论文线索。</p>
        <section v-if="leads.length" aria-label="论文线索">
          <h3 class="border-t border-stone-200 px-3 py-2 text-xs font-semibold dark:border-stone-700">论文线索</h3>
          <p v-if="leads.length === 12" class="px-3 pb-2 text-xs text-stone-600 dark:text-stone-300">
            最多显示 12 条，可输入更完整的名称缩小范围。
          </p>
          <ul class="divide-y divide-stone-200 dark:divide-stone-700">
            <li v-for="candidate in leads" :key="candidate.id">
              <button type="button" class="block w-full px-3 py-2 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="review(candidate)">
                <span class="font-medium">{{ candidate.name }}</span>
                <span class="ml-2 text-xs">{{ subjectKindLabels[candidate.kind] }}</span>
                <span class="ml-2 text-xs" :class="candidate.status === 'pending' ? 'text-amber-800 dark:text-amber-300' : 'text-teal-800 dark:text-teal-300'">{{ leadStatusLabel(candidate) }}</span>
                <span v-if="candidate.evidence[0]" class="mt-1 block text-xs text-stone-600 dark:text-stone-300">
                  {{ candidate.evidence[0].affiliations.join('、') }} · {{ candidate.evidence[0].venue }} · {{ candidate.evidence[0].date }}
                </span>
              </button>
            </li>
          </ul>
        </section>
      </template>
    </div>
  </div>

  <dialog ref="drawer" aria-labelledby="subject-card-title"
    class="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-lg overflow-y-auto bg-white text-stone-900 shadow-xl backdrop:bg-black/40 dark:bg-stone-900 dark:text-stone-100"
    @pointerdown="startedOnBackdrop = onBackdrop($event)" @click="dismissFromBackdrop"
    @close="closeDrawer">
    <SubjectLeadReview v-if="lead" :key="lead.id" :lead="lead" @saved="saved" @close="closeDrawer" />
    <div v-else-if="namedSubject" class="space-y-4 p-5 sm:p-7">
      <header class="flex items-start justify-between gap-3">
        <h2 id="subject-card-title" class="break-words font-serif text-2xl font-bold">{{ namedSubject.name }}</h2>
        <form method="dialog"><button type="submit" class="judgment-button">关闭</button></form>
      </header>
      <p v-if="namedSubject.affiliations?.length" class="text-sm">论文署名机构 {{ namedSubject.affiliations.join('、') }}</p>
      <template v-if="nameOptions.length">
        <p class="text-sm">{{ namedSubject.confirm ? '该署名与主体档案的对应关系待核实。请核对单位和成果后选择。' : '可能为同一人或同名对象，待确认。' }}
          <template v-if="namedSubject.remember !== false">选定后，工作台会记住当前出处对应的主体。</template>
        </p>
        <ul class="space-y-3">
          <li v-for="{ subject } in nameOptions" :key="subject.id">
            <button type="button" class="text-left text-accent hover:underline" @click="chooseName(subject.id)">
              {{ subject.name }}<span class="block text-xs">{{ subjectDescriptor(subject) }}</span>
            </button>
          </li>
        </ul>
      </template>
      <p v-else class="text-sm">未收录。可按公开署名查询待核对线索。</p>
      <RouterLink v-if="!IS_STATIC" :to="{name: 'subject-directory', query: {view: 'leads', q: namedSubject.name} }"
        class="text-sm text-accent hover:underline" @click="closeSubject">按此名称查询待核对线索</RouterLink>
    </div>
    <div v-else-if="selectedSubject" class="capability-card space-y-6 p-5 sm:p-7">
      <header class="border-b border-stone-200 pb-4 dark:border-stone-700">
        <div class="flex items-start justify-between gap-3">
          <div>
            <p class="text-xs text-stone-600 dark:text-stone-300">{{ selectedSubject.recordBasis === 'bibliographic' ? '论文署名建档' : '已建档' }} · {{ collaborationLabels[selectedSubject.collaborationScope || selectedSubject.kind] }} · {{ selectedSubject.city || '城市待核实' }}
              <template v-if="!selectedSubject.city && parent?.city">（上级机构位于{{ parent.city }}）</template>
            </p>
            <h2 id="subject-card-title" class="mt-1 break-words font-serif text-2xl font-bold">{{ selectedSubject.name }}</h2>
          </div>
          <form method="dialog">
            <button type="submit" autofocus class="rounded-md border border-stone-300 px-3 py-1 text-sm dark:border-stone-700">关闭</button>
          </form>
        </div>
        <p v-if="parent || selectedSubject.affiliation" class="mt-2 text-sm">
          归属
          <span v-if="selectedSubject.affiliation">{{ selectedSubject.affiliation }}</span>
          <button v-if="parent" type="button" class="ml-1 text-accent hover:underline" @click="openSubject(parent.id)">{{ selectedSubject.affiliation ? '查看上级 ' + parent.name : parent.name }}</button>
        </p>
        <p v-if="publicationInstitution" class="mt-2 text-sm">
          论文署名机构
          <button type="button" class="text-accent hover:underline" @click="openSubject(publicationInstitution.id)">{{ publicationInstitution.name }}</button>
        </p>
        <p v-if="selectedSubject.kind !== 'institution' && !parent && !selectedSubject.affiliation" class="mt-1 text-xs text-stone-600 dark:text-stone-300">所属单位待核实。</p>
        <p v-if="selectedSubject.recordBasis === 'bibliographic'" class="mt-2 text-xs text-stone-600 dark:text-stone-300">
          <template v-if="selectedSubject.publicProfile?.projects.some(p => p.awardKey)">
            {{ selectedSubject.kind === 'person' ? '项目角色以所列时期为准，现任单位和职务仍需核实。' : '项目按公开记录中的承担单位归档，具体分工请核对项目负责人。' }}
          </template>
          <template v-else>仅按论文署名建档。{{ selectedSubject.kind === 'person' ? '署名单位以发表时为准，现任单位和职务待核实。' : '机构署名不代表具体团队的攻关能力。' }}</template>
        </p>
        <p v-if="selectedSubject.leadReview?.issue" class="mt-2 text-xs leading-5 text-amber-800 dark:text-amber-300">
          关联线索仍有疑点（{{ selectedSubject.leadReview.issue }}），请以具体论文的原始署名为准。
        </p>
        <p v-if="selectedSubject.aliases.length" class="mt-2 text-sm text-stone-600 dark:text-stone-300">别名 {{ selectedSubject.aliases.join('、') }}</p>
        <p v-if="selectedSubject.summary" class="mt-3 text-sm leading-6">{{ selectedSubject.summary }}</p>
        <div v-if="capability" class="mt-3 rounded bg-teal-50 p-3 text-sm leading-6 dark:bg-teal-950">
          <p class="font-medium">{{ positioning }}</p>
          <p class="text-xs">{{ verified.length }} 项有 A/B 级依据，共 {{ filteredCardResults.length }} 条相关记录。阶段仅指所列成果。</p>
          <JudgmentSources v-if="mainWork?.sources?.length" :sources="mainWork.sources.slice(0, 1)" />
        </div>
        <p v-else-if="!cardError" class="mt-2 text-sm" role="status">正在核对公开成果…</p>
      </header>

      <section v-if="unread.length" aria-label="对象新进展" class="rounded bg-teal-50 p-3 text-sm dark:bg-teal-950">
        <h3 class="font-semibold">{{ unread.length }} 条新进展</h3>
        <p class="mb-1 text-xs">包含新增公开材料和已核实的阶段变化。署名或报道仅作线索。</p>
        <JudgmentSources :sources="unread" />
        <button type="button" class="mt-2 text-accent hover:underline" @click="markViewed">全部标为已读</button>
      </section>
      <SubjectPublicProfile :key="selectedSubject.id" />
      <section v-if="topics.length">
        <h3 class="font-semibold">相关专题</h3>
        <ul class="mt-2 space-y-1 text-sm">
          <li v-for="topic in topics" :key="topic.id">
            <RouterLink :to="{ name: 'ic-technology-topic', params: { topicId: topic.id } }" class="text-accent hover:underline" @click="closeSubject">
              {{ topic.name }}
            </RouterLink>
          </li>
        </ul>
      </section>

      <section>
        <h3 class="font-semibold">代表成果</h3>
        <div v-if="allCardResults.length" class="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm">
          <label v-if="capability && topics.length">按专题查看
            <select v-model="selectedEvidenceTopic" class="judgment-field">
              <option value="">全部专题</option>
              <option v-for="topic in topics" :key="topic.id" :value="topic.id">{{ topic.name }}</option>
            </select>
          </label>
          <span>{{ filteredCardResults.length }} 条成果依据</span>
        </div>
        <p v-if="!cardResults.length" class="mt-2 text-sm">暂无已核实的代表成果。</p>
        <ul v-else class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="result in cardResults" :key="result.id || result.title + result.sources?.[0]?.url" class="py-2 text-sm">
            <RouterLink v-if="headingMaterial(result)" :to="{ name:'discover-detail', params:{ id:headingMaterial(result) } }"
              class="font-medium text-accent hover:underline" @click="closeSubject">{{ result.title }}</RouterLink>
            <RouterLink v-else-if="result.topic && result.id && !result.evidenceOnly && !IS_STATIC" :to="{ name:'ic-technology-topic', params:{topicId:result.topic},query:{progress:result.progress || 'comparison-' + result.id} }"
              class="font-medium text-accent hover:underline" @click="closeSubject">{{ result.title }}</RouterLink>
            <p v-else class="font-medium">{{ result.title }}</p>
            <p class="mt-1 text-stone-600 dark:text-stone-300">{{ result.date || result.year ? '公开于 ' + (result.date || result.year) : '公开日期待补' }} · {{ result.stage || '阶段待核实' }} · {{ gradeLabel(result.grade) }}</p>
            <p class="text-xs text-stone-600 dark:text-stone-300">{{ workReviewDate(result) ? '该项依据最近核对 ' + workReviewDate(result) : '该项依据核对日期待补' }}</p>
            <p class="mt-1">{{ result.reason }}</p>
            <p v-if="result.role && result.role !== result.reason" class="mt-1 text-stone-600 dark:text-stone-300">{{ result.role }}</p>
            <WorkAssessment :work="result" />
            <ul v-if="result.materialLinks?.some(material => material.id !== headingMaterial(result))" class="mt-2 space-y-1 text-xs">
              <li v-for="material in result.materialLinks.filter(item => item.id !== headingMaterial(result))" :key="material.id">
                <RouterLink :to="{ name:'discover-detail', params:{ id:material.id } }" class="text-accent hover:underline" @click="closeSubject">
                  {{ material.kind === 'news' ? '相关报道' : '相关文献' }} · {{ material.title }}
                </RouterLink>
              </li>
            </ul>
            <BenchmarkConditions v-if="result.benchmarks?.length" :benchmarks="result.benchmarks" />
            <JudgmentSources class="mt-2" :sources="result.sources || []" />
            <PaperReadings v-if="!IS_STATIC && headingMaterial(result) && result.materialLinks?.some(link=>link.id===result.materialId && link.kind==='paper')"
              :key="result.materialId" :paper-id="result.materialId!" />
          </li>
        </ul>
        <button v-if="filteredCardResults.length > evidenceLimit" type="button" class="mt-2 text-sm text-accent hover:underline"
          @click="evidenceLimit += 10">查看更多成果</button>
      </section>

      <section>
        <h3 class="font-semibold">主要合作伙伴</h3>
        <p v-if="!capability?.partners.length" class="mt-1 text-sm">本库暂无已核实的合作记录。</p>
        <ul v-else class="mt-2 space-y-3 text-sm">
          <li v-for="partner in capability.partners.slice(0, partnerLimit)" :key="partner.id + partner.form">
            <button type="button" class="text-accent hover:underline" @click="openSubject(partner.id)">{{ partner.name }}</button>
            <span class="ml-2">{{ partner.form }} · {{ partner.sources.length }} 条依据</span>
            <JudgmentSources :sources="partner.sources" />
          </li>
        </ul>
        <button v-if="capability && capability.partners.length > partnerLimit" type="button"
          class="mt-2 text-sm text-accent hover:underline" @click="partnerLimit += 10">查看更多合作伙伴</button>
      </section>

      <section>
        <h3 class="font-semibold">身份与方向依据</h3>
        <ul v-if="selectedSubject.identitySources.length" class="mt-2 space-y-1 text-sm">
          <li v-for="source in subjectSources(selectedSubject.identitySources, selectedSubject.sources)" :key="source.id">
            <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ source.title }} ↗</a>
          </li>
        </ul>
        <p v-else class="mt-2 text-sm">独立身份依据待补充，可先核对已收录的成果出处。</p>
        <p v-if="selectedSubject.recordBasis === 'bibliographic' && selectedSubject.indexedThrough" class="mt-2 text-xs leading-5 text-stone-600 dark:text-stone-300">
          论文索引截至 <time :datetime="selectedSubject.indexedThrough">{{ selectedSubject.indexedThrough }}</time>。
        </p>
        <p class="mt-2 text-xs leading-5 text-stone-600 dark:text-stone-300">
          <template v-if="reviewedThrough">档案或所列材料最近核对 <time :datetime="reviewedThrough">{{ reviewedThrough }}</time>。</template>
          <template v-else>档案核对日期待补。</template>
          <template v-if="subjectsReviewedOn">主体库版本 {{ subjectsReviewedOn }}。</template>
          本库收录可能不全，索引截至日与单项成果的核验日期分别列示。
        </p>
      </section>
      <section v-if="!IS_STATIC && contact" class="capability-private text-sm">
        <h3 class="font-semibold">内部联系</h3>
        <p class="mt-1">{{ [contactLabels[contact.status], contact.date, contact.contact].filter(Boolean).join(' · ') }}</p>
        <p v-if="contact.updated && contact.status === 'unknown'" class="text-xs">上次登记已超过六个月，请重新确认。</p>
      </section>
      <footer class="capability-actions sticky -bottom-px flex flex-wrap items-center gap-x-3 gap-y-2 border-t border-stone-200 bg-white py-3 text-sm dark:border-stone-700 dark:bg-stone-900">
        <label v-if="(capability?.tasks?.length || 0) > 1" class="w-full">对照任务
          <select class="judgment-field block w-full" :value="taskId" @change="taskChoice = ($event.target as HTMLSelectElement).value">
            <option v-for="task in capability?.tasks" :key="task.id" :value="task.id">{{ task.title }} · {{ task.direct ? '已关联' : '同专题' }}</option>
          </select>
        </label>
        <p v-if="followError || visitError" role="alert" class="w-full text-xs text-amber-800 dark:text-amber-200">{{ visitError || followError }}</p>
        <RouterLink v-if="listed" :to="visitListRoute" class="font-medium text-accent hover:underline" @click="closeSubject">已加入 · 查看拜访清单</RouterLink>
        <button v-else type="button" class="font-medium text-accent hover:underline" :disabled="!!adding || (!IS_STATIC && !capability)"
          @click="addVisit">{{ adding === selectedSubject.id ? '正在核对调研依据…' : '加入拜访清单' }}</button>
        <button v-if="!IS_STATIC" type="button" class="text-accent hover:underline" :disabled="!capability?.progress"
          :aria-pressed="following" @click="saveFollow(selectedSubject.id, following ? undefined : capability?.progress)">{{ following ? '取消关注' : '关注此对象' }}</button>
        <RouterLink v-if="taskId" :to="{ name: 'task-matching', params: { taskId }, query:{subject:selectedSubject.id}, hash: '#peer-comparison' }"
          class="text-accent hover:underline" @click="closeSubject">查看同类队伍</RouterLink>
        <RouterLink v-else-if="!IS_STATIC && capability" :to="{name:'task-matching',params:{taskId:'rtl'},query:{compareTopic:topics[0]?.id || 'choose'}}"
          class="text-accent hover:underline" @click="closeSubject">新建同方向对照</RouterLink>
        <RouterLink v-if="!IS_STATIC && visitSubject?.collaborationScope === 'parent'" :to="{ name: 'visit-screening', query: { organization: visitSubject.id } }"
          class="text-accent hover:underline" @click="closeSubject">按方向筛选下属单位和作者</RouterLink>
        <RouterLink v-else-if="visitSubject && (!IS_STATIC || visitSubject.collaborationScope !== 'parent')" :to="{ name: 'visit-screening', query: { ...(route.name === 'visit-screening' ? route.query : {}), subject: visitSubject.id } }"
          class="text-accent hover:underline" @click="closeSubject">按方向查看调研依据</RouterLink>
        <button v-if="!IS_STATIC" type="button" class="text-accent hover:underline" :disabled="exporting || !capability" @click="exportCard">
          {{ exporting ? '正在生成 PDF…' : '导出一页能力卡 PDF' }}
        </button>
        <button type="button" class="text-accent hover:underline" @click="printCard">
          {{ IS_STATIC ? '打印或另存为 PDF' : '打印能力卡' }}
        </button>
        <button type="button" class="ml-auto text-accent hover:underline" @click="closeDrawer">关闭能力卡</button>
        <p v-if="cardError" role="alert" class="w-full text-red-700 dark:text-red-400">{{ cardError }}</p>
      </footer>
    </div>
  </dialog>
</template>
