<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  browseSubjectLeads, findSubject, hasBatchAdditions, openSubject, openSubjectLead, orderedProjects, refreshSubjects, searchSubjects,
  checkPublicSubject, collaborationLabels, leadStatusLabel, publicSummary, subjectCatalog, subjectKindLabels, type SubjectScope, type SubjectLeadPage,
} from '../research-subjects'

const route = useRoute()
const reviewing = computed(() => !IS_STATIC && route.query.view === 'leads')
const query = ref('')
const submittedQuery = ref('')
const kind = ref<SubjectScope | ''>('')
const basis = ref('')
const leadFilter = ref('pending')
const selectedIssue = computed(() => leadFilter.value.startsWith('issue:') ? leadFilter.value.slice(6) : '')
const page = ref(1)
const catalogPageSize = 24
const retry = ref(0)
const leadPage = ref<SubjectLeadPage | null>(null)
const loadingLeads = ref(false)
const loadingCatalog = ref(true)
const catalogError = ref(false)
const leadError = ref(false)
const checking = ref(false)
const checkStatus = ref('')
let stopped = false
const projectView = computed(() => !reviewing.value && basis.value === 'projects')
const projectRows = computed(() => {
  const previews = new Map<string, string>()
  if (!projectView.value) return previews
  const term = query.value.trim()
  const named = new Set(term ? searchSubjects(term).map(hit => hit.subject.id) : [])
  for (const subject of subjectCatalog.value) {
    const items = subject.publicProfile?.projects
    if (!items?.length) continue
    const { project, hit } = orderedProjects(items, term)[0]
    if (term && !hit && !named.has(subject.id)) continue
    const label = project.role === '承担' ? '承担单位' : (project.leadRole || project.role)
    previews.set(subject.id, [label, project.title, project.grantId].filter(Boolean).join(' · '))
  }
  return previews
})
function showCard(id: string) {
  openSubject(id, projectView.value ? query.value.trim() : null)
}
const formal = computed(() => {
  if (projectView.value) return subjectCatalog.value.filter(subject => projectRows.value.has(subject.id) &&
    (!kind.value || (subject.collaborationScope || subject.kind) === kind.value))
  const names = query.value.trim()
  const rows = names ? searchSubjects(names).map(match => match.subject) : subjectCatalog.value
  return rows.filter(subject => (!kind.value || (subject.collaborationScope || subject.kind) === kind.value) &&
    (!basis.value || (basis.value === 'public' ? !!subject.publicProfile :
      basis.value === 'added' ? hasBatchAdditions(subject.publicCheck) :
      basis.value === 'blocked' ? subject.publicCheck?.blocked :
      (subject.recordBasis === 'bibliographic' ? 'bibliographic' : 'reviewed') === basis.value)))
})
const catalogPages = computed(() => Math.max(1, Math.ceil(formal.value.length / catalogPageSize)))
const catalogRows = computed(() => formal.value.slice((page.value - 1) * catalogPageSize, page.value * catalogPageSize))
const bibliographicCount = computed(() => formal.value.filter(row => row.recordBasis === 'bibliographic').length)
const nextChecks = computed(() => formal.value.filter(row =>
  !row.publicCheck || Date.parse(row.publicCheck.expires) <= Date.now()).slice(0, 5))
const lastPage = computed(() => leadPage.value ? Math.max(1, Math.ceil(leadPage.value.total / leadPage.value.pageSize)) : 1)

async function loadCatalog() {
  loadingCatalog.value = true
  catalogError.value = false
  try {
    await refreshSubjects()
  } catch {
    catalogError.value = true
  } finally {
    loadingCatalog.value = false
  }
}

onMounted(async () => {
  await loadCatalog()
  if (!reviewing.value && typeof route.query.card === 'string' && findSubject(route.query.card)) showCard(route.query.card)
})
onBeforeUnmount(() => { stopped = true })

async function checkNext() {
  if (checking.value || !nextChecks.value.length) return
  const rows = [...nextChecks.value]
  checking.value = true
  stopped = false
  let done = 0, papers = 0, sites = 0, projects = 0, blocked = 0, tokens = 0, unmetered = 0
  let reason = ''
  try {
    for (const card of rows) {
      if (stopped) break
      checkStatus.value = '正在核对 ' + card.name + '（' + (done + 1) + '/' + rows.length + '）'
      const { report, cached } = await checkPublicSubject(card.id)
      done++
      if (!cached) {
        papers += report.stats.papers
        sites += report.stats.newSites
        projects += report.stats.projects
        tokens += report.usage.total_tokens || 0
        if (report.usage.calls && report.usage.total_tokens == null) unmetered++
      }
      if (report.blocked) blocked++
      if (report.network.limit.length) {
        reason = '遇到接口限流，本批已停止。'
        break
      }
      if (report.reviewFailed) {
        reason = '模型复核失败，已停止本批，保留已核实的资料。'
        break
      }
    }
  } catch (cause) {
    reason = (cause instanceof Error ? cause.message : '网络异常') + '，本批已停止。'
  } finally {
    if (done) {
      try { await refreshSubjects() } catch { reason += '请刷新查看已保存的资料。' }
    }
    checking.value = false
    checkStatus.value = '已检查 ' + done + ' 张，新增网页 ' + sites + ' 个、项目 ' + projects + ' 项、关联论文 ' +
      papers + ' 篇。' + (blocked ? blocked + ' 张身份待核。' : '') + '卡片复核 ' + tokens.toLocaleString() + ' tokens' +
      (unmetered ? '，另有 ' + unmetered + ' 次未返回用量' : '') + '，文库阅读另计。' + reason
  }
}
watch([reviewing, () => route.query.q, () => route.query.view], ([active, term, view]) => {
  const prefill = (active || view === 'projects') && typeof term === 'string' ? term.trim().slice(0, 160) : ''
  kind.value = ''
  basis.value = view === 'projects' || view === 'public' ? view : !IS_STATIC && (view === 'added' || view === 'blocked') ? view : ''
  query.value = prefill
  submittedQuery.value = prefill
  leadFilter.value = prefill ? 'all' : 'pending'
  page.value = 1
}, { immediate: true })
watch([query, kind, basis], () => { if (!reviewing.value) page.value = 1 })
watch(catalogPages, count => { if (!reviewing.value && page.value > count) page.value = count })

watch([reviewing, submittedQuery, kind, page, leadFilter, retry, subjectCatalog],
  async ([active, term, type, requestedPage, filter], _prior, onCleanup) => {
    if (!active) return
    const request = new AbortController()
    onCleanup(() => request.abort())
    loadingLeads.value = true
    leadError.value = false
    try {
      const data = await browseSubjectLeads(term, type === 'parent' || type === 'unit' ? '' : type, requestedPage, request.signal, filter)
      if (!request.signal.aborted) {
        leadPage.value = data
        if (data.page !== requestedPage) page.value = data.page
      }
    } catch {
      if (!request.signal.aborted) {
        leadPage.value = null
        leadError.value = true
      }
    } finally {
      if (!request.signal.aborted) loadingLeads.value = false
    }
  }, { immediate: true })

function search() {
  if (!reviewing.value) return
  page.value = 1
  if (query.value.trim() && !submittedQuery.value && leadFilter.value === 'pending') leadFilter.value = 'all'
  submittedQuery.value = query.value.trim()
  retry.value += 1
}
</script>

<template>
  <div class="space-y-5">
    <header>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h2 class="font-serif text-3xl font-bold">人和机构</h2>
        <RouterLink :to="{ name: 'visit-screening' }" class="text-sm text-accent hover:underline">按方向筛选调研对象 →</RouterLink>
      </div>
      <nav aria-label="主体库目录" class="mt-4 flex gap-2 border-b border-stone-200 dark:border-stone-700">
        <RouterLink :to="{ name: 'subject-directory' }" :aria-current="!reviewing ? 'page' : undefined"
          class="border-b-2 px-3 py-2 text-sm font-medium"
          :class="!reviewing ? 'border-accent text-accent' : 'border-transparent hover:underline'">已建档</RouterLink>
        <RouterLink v-if="!IS_STATIC" :to="{ name: 'subject-directory', query: { view: 'leads' } }" :aria-current="reviewing ? 'page' : undefined"
          class="border-b-2 px-3 py-2 text-sm font-medium"
          :class="reviewing ? 'border-accent text-accent' : 'border-transparent hover:underline'">论文线索</RouterLink>
      </nav>
    </header>

    <form class="flex flex-wrap items-end gap-3 rounded-lg border border-stone-200 bg-white p-4 text-sm dark:border-stone-700 dark:bg-stone-900"
      :class="reviewing && 'max-sm:grid max-sm:grid-cols-[minmax(0,1fr)_auto]'"
      aria-label="筛选主体" @submit.prevent="search">
      <label class="min-w-0 flex-1" :class="reviewing ? 'basis-48' : 'basis-44'">
        <span class="block font-medium">{{ reviewing ? '名称、别名或编号' : projectView ? '人名、机构、项目名称或编号' : '名称或别名' }}</span>
        <input v-model="query" type="search" maxlength="160" :placeholder="reviewing ? '例如 Tsinghua' : projectView ? '例如 射频前端、国家重点研发计划' : '例如 计算所'"
          class="mt-1 w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
      <label v-if="!reviewing">
        <span class="block font-medium">卡片范围</span>
        <select v-model="basis" class="mt-1 rounded-md border border-stone-300 bg-white px-3 py-2 dark:border-stone-700 dark:bg-stone-900">
          <option value="">全部记录</option>
          <option value="reviewed">既有核对记录</option>
          <option value="bibliographic">论文署名建档</option>
          <option value="public">有公开资料</option>
          <option value="projects">有科研项目</option>
          <option v-if="!IS_STATIC" value="added">批量核对有新增</option>
          <option v-if="!IS_STATIC" value="blocked">联网核对有疑点</option>
        </select>
      </label>
      <label v-else class="max-sm:min-w-0 max-sm:flex-1">
        <span class="block font-medium">核对结果</span>
        <select v-model="leadFilter" class="mt-1 rounded-md border border-stone-300 bg-white px-3 py-2 max-sm:w-full dark:border-stone-700 dark:bg-stone-900" @change="page = 1">
          <option value="pending">待核对</option>
          <option value="verified">已核署名</option>
          <option value="linked">已关联卡片</option>
          <option value="all">全部线索</option>
          <optgroup v-if="leadPage" label="按待核原因查看">
            <option v-for="(count, reason) in leadPage.issues" :key="reason" :value="'issue:' + reason">{{ reason }}（{{ count }}）</option>
            <option v-if="selectedIssue && !leadPage.issues[selectedIssue]" :value="leadFilter">{{ selectedIssue }}（0）</option>
          </optgroup>
        </select>
      </label>
      <label>
        <span class="block font-medium">主体类型</span>
        <select v-model="kind" class="mt-1 rounded-md border border-stone-300 bg-white px-3 py-2 dark:border-stone-700 dark:bg-stone-900" @change="page = 1">
          <option value="">全部类型</option>
          <option value="institution">{{ reviewing ? '机构' : '独立机构' }}</option>
          <option v-if="!reviewing" value="parent">上级机构</option>
          <option v-if="!reviewing" value="unit">院系／实验室</option>
          <option v-if="!reviewing" value="team">课题组／团队</option>
          <option value="person">个人</option>
        </select>
      </label>
      <button v-if="reviewing" type="submit" class="rounded-md border border-stone-300 px-3 py-2 font-medium text-accent hover:underline max-sm:col-start-2 max-sm:row-start-1 dark:border-stone-700">搜索线索</button>
    </form>

    <section v-if="!reviewing" aria-label="已建档主体">
      <p v-if="loadingCatalog" role="status" class="text-sm">正在读取正式主体…</p>
      <p v-else-if="catalogError" role="alert" class="text-sm">读取正式主体失败。
        <button type="button" class="text-accent underline" @click="loadCatalog">重试</button>
      </p>
      <template v-else>
        <div class="mb-3 flex flex-wrap justify-between gap-x-4 gap-y-1 text-sm text-stone-600 dark:text-stone-300">
          <p aria-live="polite" v-if="basis === 'added'">{{ formal.length }} 张卡片在最近的批量核对中补入了论文、项目或主页。</p>
          <p aria-live="polite" v-else-if="projectView">共 {{ formal.length }} 张能力卡，同一项目可关联负责人和承担单位。</p>
          <p aria-live="polite" v-else>共 {{ formal.length }} 个已建档主体<span v-if="bibliographicCount">，其中 {{ bibliographicCount }} 个按论文署名建档</span></p>
          <details v-if="!IS_STATIC && (formal.length || checking || checkStatus)" class="max-w-full open:w-full">
            <summary class="cursor-pointer text-accent">联网补充资料</summary>
            <div class="mt-2 rounded-md border border-stone-200 bg-white p-4 leading-6 dark:border-stone-700 dark:bg-stone-900">
              <p v-if="!checking && nextChecks.length">按当前筛选顺序，每批最多 5 张。沿公开署名和官网查找主页、项目与论文，核实后补入。每张卡最多复核一次，新论文的阅读要点由文库另行生成并计量。</p>
              <p v-else-if="!checking">当前范围近期已核对，重复查看不消耗额度。</p>
              <p v-if="checkStatus" role="status" class="mt-1">{{ checkStatus }}</p>
              <template v-if="!checking && nextChecks.length">
                <p class="my-2 text-xs leading-5">下一批　{{ nextChecks.map(card => card.name).join('、') }}</p>
                <button class="judgment-button" type="button" @click="checkNext">核对这 {{ nextChecks.length }} 张</button>
              </template>
              <button v-if="checking" class="mt-2 text-accent" type="button" :disabled="stopped" @click="stopped = true">核完当前卡后停止</button>
            </div>
          </details>
        </div>
        <p v-if="!formal.length" class="text-sm">没有匹配的主体记录。</p>
        <ul v-else class="divide-y divide-stone-200 overflow-hidden rounded-lg border border-stone-200 bg-white dark:divide-stone-700 dark:border-stone-700 dark:bg-stone-900">
          <li v-for="subject in catalogRows" :key="subject.id">
            <button type="button" class="block w-full px-4 py-3 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="showCard(subject.id)">
              <span class="font-medium text-accent">{{ subject.name }}</span>
              <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ collaborationLabels[subject.collaborationScope || subject.kind] }}<template v-if="subject.city"> · {{ subject.city }}</template></span>
              <span v-if="subject.recordBasis === 'bibliographic'" class="ml-2 text-xs">论文署名建档</span>
              <span v-if="subject.publicCheck?.blocked" class="ml-2 text-xs text-amber-800 dark:text-amber-300">{{ subject.leadReview?.issue === '单位待核' ? '论文署名单位待核' : '身份待核' }}</span>
              <span v-if="subject.publicProfile && (!subject.publicCheck?.blocked || projectView)" class="ml-2 text-xs text-teal-700 dark:text-teal-300">{{ publicSummary(subject.publicProfile) }}</span>
              <span v-if="projectView" class="mt-1 block text-sm text-stone-600 [overflow-wrap:anywhere] dark:text-stone-300">{{ projectRows.get(subject.id) }}</span>
              <span v-else-if="subject.parentId || subject.affiliation || subject.publicationInstitutionId || subject.results[0]" class="mt-1 block text-sm text-stone-600 dark:text-stone-300">
                {{ findSubject(subject.parentId ?? '')?.name || subject.affiliation || (subject.publicationInstitutionId ? '论文署名 ' + (findSubject(subject.publicationInstitutionId)?.name || '') : '') }}<template v-if="subject.results[0] && (subject.parentId || subject.affiliation || subject.publicationInstitutionId)"> · </template>{{ subject.results[0]?.title }}
              </span>
            </button>
          </li>
        </ul>
        <nav v-if="catalogPages > 1" aria-label="主体分页" class="mt-4 flex items-center gap-3 text-sm">
          <button type="button" :disabled="page <= 1" class="rounded-md border border-stone-300 px-3 py-1.5 disabled:opacity-40" @click="page -= 1">上一页</button>
          <span>第 {{ page }} / {{ catalogPages }} 页</span>
          <button type="button" :disabled="page >= catalogPages" class="rounded-md border border-stone-300 px-3 py-1.5 disabled:opacity-40" @click="page += 1">下一页</button>
        </nav>
      </template>
    </section>

    <section v-else aria-label="论文线索">
      <p class="mb-3 text-sm leading-6 text-stone-600 dark:text-stone-300">
        这些线索来自 JSSC、TCAD 和 ISSCC 的论文，按作者或机构编号汇总，同名作者可能有多个编号。这里只核对发表时的署名和单位，不代表当前任职或拜访优先级。
      </p>
      <p v-if="loadingLeads" role="status" class="text-sm">正在读取论文线索…</p>
      <p v-else-if="leadError" role="alert" class="text-sm">读取线索失败。
        <button type="button" class="text-accent underline" @click="retry += 1">重试</button>
      </p>
      <template v-else-if="leadPage">
        <p class="mb-3 text-sm leading-6" aria-live="polite">
          {{ submittedQuery || kind ? '匹配' : '共' }} {{ leadPage.counts.all }} 条线索，<strong>{{ leadPage.counts.pending }} 条待核对</strong>，{{ leadPage.counts.verified }} 条已核署名，{{ leadPage.counts.linked }} 条已关联卡片。
        </p>
        <p v-if="!leadPage.items.length" class="text-sm">{{ submittedQuery.length === 1 ? '请输入至少两个字符查询线索。' : '该筛选条件下没有线索。' }}</p>
        <ul v-else class="divide-y divide-stone-200 overflow-hidden rounded-lg border border-stone-200 bg-white dark:divide-stone-700 dark:border-stone-700 dark:bg-stone-900">
          <li v-for="lead in leadPage.items" :key="lead.id">
            <button type="button" class="block w-full px-4 py-3 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="openSubjectLead(lead)">
              <span class="font-medium text-accent">{{ lead.name }}</span>
              <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ subjectKindLabels[lead.kind] }}</span>
              <span class="ml-2 text-xs" :class="lead.status === 'pending' ? 'text-amber-800 dark:text-amber-300' : 'text-teal-800 dark:text-teal-300'">{{ leadStatusLabel(lead) }}</span>
              <span v-if="lead.evidence[0]" class="mt-1 block text-sm text-stone-600 dark:text-stone-300">
                <template v-if="lead.kind === 'person'">{{ lead.evidence[0].affiliations.join('、') }} · </template>
                {{ lead.evidence[0].venue }} · {{ lead.evidence[0].date }}<template v-if="lead.review"> · 共 {{ lead.review.checked }} 篇</template>
              </span>
            </button>
          </li>
        </ul>
        <nav v-if="lastPage > 1" aria-label="线索分页" class="mt-4 flex items-center gap-3 text-sm">
          <button type="button" :disabled="page <= 1" class="rounded-md border px-3 py-1.5 disabled:opacity-40" @click="page -= 1">上一页</button>
          <span>第 {{ leadPage.page }} / {{ lastPage }} 页</span>
          <button type="button" :disabled="page >= lastPage" class="rounded-md border px-3 py-1.5 disabled:opacity-40" @click="page += 1">下一页</button>
        </nav>
      </template>
    </section>
  </div>
</template>
