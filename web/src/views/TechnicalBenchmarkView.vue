<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getDiscoveryItem, listDiscoveryItems, safeExternalUrl } from '../api/discovery'
import type { DiscoveryItem } from '../discovery-types'

interface ProjectRow { id: string; name: string; source_count: number; measurement_count: number }
interface Candidate {
  position: number; metric: string; original: string; value: string; unit: string; quote: string; suggested_scope: string
}
interface Source {
  item_id: string; title: string; url: string | null; doi: string | null; source_basis: string; candidates: Candidate[]
}
interface Confirmation {
  item_id: string; position: number; scheme: string; scope: string; basis: string; conditions: string; comparison_group: string
}
interface MetricRow extends Candidate, Confirmation {
  title: string; url: string | null; source_basis: string
}
interface ComparisonGroup { label: string; metric: string; scope: string; basis: string; conditions: string; rows: MetricRow[] }
interface Project { id: string; name: string; sources: Source[]; measurements: MetricRow[]; groups: ComparisonGroup[] }
interface Catalog {
  projects: ProjectRow[]; metrics: Record<string, { label: string; unit: string }>
  scopes: Record<string, string>; bases: Record<string, string>
}

const route = useRoute()
const router = useRouter()
const catalog = ref<Catalog | null>(null)
const project = ref<Project | null>(null)
const busy = ref(false)
const error = ref('')
const creating = ref(false)
const name = ref('')
const search = ref('')
const results = ref<DiscoveryItem[] | null>(null)
const selected = ref<string[]>([])
const currentSource = ref('')
const draft = ref<Confirmation | null>(null)
const confirmationForm = ref<HTMLFormElement | null>(null)
const source = computed(() => project.value?.sources.find(item => item.item_id === currentSource.value))
const confirmed = computed(() => new Map(project.value?.measurements.map(row => [rowKey(row), row]) || []))
const draftEvidence = computed(() => source.value?.candidates.find(item => item.position === draft.value?.position)
  || (draft.value ? confirmed.value.get(rowKey(draft.value)) : undefined))
const pendingGroupCount = computed(() => {
  const data = project.value
  if (!data) return 0
  return data.measurements.length - data.groups.reduce((total, group) => total + group.rows.length, 0)
})

function rowKey(row: { item_id: string; position: number }) { return `${row.item_id}:${row.position}` }
function metricLabel(metric: string) { return catalog.value?.metrics[metric]?.label || metric }
function scopeLabel(scope: string) { return catalog.value?.scopes[scope] || scope }
function basisLabel(basis: string) { return catalog.value?.bases[basis] || basis }

async function bench<T>(suffix = '', body?: object): Promise<T> {
  const response = await fetch(`/api/benchmarks${suffix}`, body === undefined ? { cache: 'no-store' } : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '操作未完成，请重试。')
  return data as T
}

async function run(action: () => Promise<void>) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try { await action() }
  catch (failure) { error.value = failure instanceof Error ? failure.message : '操作未完成，请重试。' }
  finally { busy.value = false }
}

function readCounts(updated: Project) {
  if (!catalog.value) return
  const item = { id: updated.id, name: updated.name, source_count: updated.sources.length, measurement_count: updated.measurements.length }
  const previous = catalog.value.projects.findIndex(row => row.id === updated.id)
  if (previous < 0) catalog.value.projects.unshift(item)
  else catalog.value.projects.splice(previous, 1, item)
}

function applyProject(updated: Project) {
  project.value = updated
  readCounts(updated)
  selected.value = selected.value.filter(id => !updated.sources.some(item => item.item_id === id))
  if (!updated.sources.some(item => item.item_id === currentSource.value)) currentSource.value = updated.sources[0]?.item_id || ''
}

async function selectProject(id: string) {
  applyProject(await bench<Project>(`/${id}`))
  draft.value = null
  if (route.query.project !== id) await router.replace({ query: { ...route.query, project: id } })
}

function createProject() {
  return run(async () => {
    const data = await bench<Project>('', { name: name.value })
    applyProject(data)
    draft.value = null
    creating.value = false
    name.value = ''
    await router.replace({ query: { ...route.query, project: data.id } })
  })
}

function searchPapers() {
  return run(async () => {
    const data = await listDiscoveryItems({ q: search.value.trim(), content_type: 'paper', literature_scope: 'all', limit: 12 })
    results.value = data.items
    selected.value = []
  })
}

function addPapers() {
  return run(async () => {
    if (!project.value || !selected.value.length) return
    const itemIds = [...selected.value]
    const data = await bench<Project>(`/${project.value.id}/sources`, { item_ids: itemIds })
    applyProject(data)
    currentSource.value = itemIds[0]
    draft.value = null
    if (route.query.item) await router.replace({ query: { project: data.id } })
  })
}

function alreadyAdded(id: string) { return Boolean(project.value?.sources.some(item => item.item_id === id)) }

async function editMeasurement(sourceItem: Source, candidate: Candidate) {
  currentSource.value = sourceItem.item_id
  const saved = confirmed.value.get(rowKey({ item_id: sourceItem.item_id, position: candidate.position }))
  draft.value = { item_id: sourceItem.item_id, position: candidate.position, scheme: saved?.scheme ?? sourceItem.title.slice(0, 100),
    scope: saved?.scope ?? candidate.suggested_scope, basis: saved?.basis ?? 'unknown',
    conditions: saved?.conditions ?? '', comparison_group: saved?.comparison_group ?? '' }
  await nextTick()
  confirmationForm.value?.scrollIntoView({ block: 'nearest' })
}

function saveMeasurement() {
  return run(async () => {
    if (!project.value || !draft.value) return
    applyProject(await bench<Project>(`/${project.value.id}/measurements`, draft.value))
    draft.value = null
  })
}

onMounted(() => run(async () => {
  catalog.value = await bench<Catalog>()
  const id = route.query.project
  const matching = catalog.value.projects.find(row => row.id === id) || catalog.value.projects[0]
  if (matching) await selectProject(matching.id)
  else creating.value = true
  if (typeof route.query.item === 'string') {
    const paper = await getDiscoveryItem(route.query.item)
    if (paper.content_type === 'paper') {
      results.value = [paper]
      selected.value = alreadyAdded(paper.id) ? [] : [paper.id]
    }
  }
}))
</script>

<template>
  <div class="space-y-6">
    <header class="flex flex-wrap items-end justify-between gap-4 border-b border-stone-200 pb-5 dark:border-stone-800">
      <div>
        <h1 class="font-serif text-3xl font-bold tracking-tight sm:text-4xl">技术对标台</h1>
        <p class="muted mt-2 text-sm">从论文原句确认指标，按相同口径比较，再导出带出处的表格。</p>
      </div>
      <button type="button" class="primary" :disabled="busy" @click="creating = !creating">{{ creating ? '收起新建' : '新建对标项目' }}</button>
    </header>

    <p v-if="error" role="alert" class="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">{{ error }}</p>

    <div class="grid items-start gap-5 xl:grid-cols-[215px_minmax(0,1fr)]">
      <aside class="panel p-3 xl:sticky xl:top-4" aria-label="对标项目列表">
        <h2 class="px-2 py-1 text-sm font-semibold">对标项目</h2>
        <div v-if="catalog?.projects.length" class="mt-2 flex flex-wrap gap-1 xl:block xl:space-y-1">
          <button v-for="row in catalog.projects" :key="row.id" type="button" :aria-pressed="project?.id === row.id"
            :disabled="busy" class="project-link" :class="{selected: row.id === project?.id}" @click="run(() => selectProject(row.id))">
            <span class="block break-words font-medium">{{ row.name }}</span>
            <span class="muted mt-1 block text-xs">{{ row.source_count }} 篇资料 · {{ row.measurement_count }} 条指标</span>
          </button>
        </div>
        <p v-else class="muted px-2 py-2 text-sm">{{ catalog ? '暂无对标项目' : '正在加载…' }}</p>
      </aside>

      <div class="min-w-0 space-y-5">
        <form v-if="creating" class="panel flex flex-wrap items-end gap-3 p-4 sm:p-5" @submit.prevent="createProject">
          <label class="min-w-48 flex-1" for="benchmark-name">项目名称<input id="benchmark-name" v-model="name" maxlength="100" required placeholder="例如，光互连方案对比" /></label>
          <button class="primary" :disabled="busy || !name.trim()">创建项目</button>
        </form>

        <template v-if="project && catalog">
          <section class="panel border-l-4 border-l-accent p-5 sm:p-6" aria-labelledby="benchmark-title">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="min-w-0">
                <h2 id="benchmark-title" class="break-words font-serif text-2xl font-bold sm:text-3xl">{{ project.name }}</h2>
                <p class="muted mt-2 text-sm">{{ project.sources.length }} 篇论文 · {{ project.measurements.length }} 条已确认指标 · {{ project.groups.length }} 个同口径组</p>
              </div>
              <a v-if="project.measurements.length" :href="`/api/benchmarks/${project.id}/export.csv`" download class="secondary">导出 CSV</a>
            </div>
          </section>

          <section class="panel p-4 sm:p-6" aria-labelledby="comparison-title">
            <div class="mb-4">
              <h2 id="comparison-title" class="section-title">已确认指标</h2>
              <p v-if="project.measurements.length" class="muted mt-1 text-sm">{{ pendingGroupCount }} 条按各自口径展示。选择「看原句」可核对来源。</p>
            </div>
            <p v-if="!project.measurements.length" class="muted text-sm">加入论文，再从摘要中选择要确认的数值。</p>
            <div v-else class="overflow-x-auto" tabindex="0" aria-label="指标对标表">
              <table class="w-full min-w-[42rem] text-left text-sm">
                <thead class="bg-stone-100 text-stone-700 dark:bg-stone-900 dark:text-stone-200">
                  <tr><th scope="col">方案 / 指标</th><th scope="col">原始数值</th><th scope="col">统一单位</th><th scope="col">口径 / 条件</th><th scope="col">证据</th></tr>
                </thead>
                <tbody class="divide-y divide-stone-200 align-top dark:divide-stone-700">
                  <tr v-for="row in project.measurements" :key="rowKey(row)">
                    <td><span class="font-semibold">{{ row.scheme }}</span><p class="muted mt-1 text-xs">{{ metricLabel(row.metric) }}</p></td>
                    <td class="whitespace-nowrap tabular-nums">{{ row.original }}</td>
                    <td class="whitespace-nowrap font-semibold tabular-nums">{{ row.value }} {{ row.unit }}</td>
                    <td><p>{{ scopeLabel(row.scope) }} · {{ basisLabel(row.basis) }}</p><p class="muted mt-1 text-xs">{{ row.conditions || '测试条件待核对' }}</p></td>
                    <td class="min-w-28 max-w-xs">
                      <details>
                        <summary class="cursor-pointer text-accent">看原句</summary>
                        <blockquote class="mt-2 border-l border-stone-300 pl-2 text-xs leading-relaxed dark:border-stone-600">{{ row.quote }}</blockquote>
                        <RouterLink :to="`/discover/item/${row.item_id}`" target="_blank" class="source-link mt-1 block text-xs">{{ row.source_basis }} · {{ row.title }}</RouterLink>
                      </details>
                      <button v-if="project.sources.find(s => s.item_id === row.item_id)" type="button" class="text-action mt-1" :disabled="busy"
                        @click="editMeasurement(project.sources.find(s => s.item_id === row.item_id)!, row)">编辑口径</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </section>

          <section v-if="project.measurements.length" class="panel p-4 sm:p-6" aria-labelledby="groups-title">
            <h2 id="groups-title" class="section-title">同口径对照</h2>
            <p v-if="!project.groups.length" class="muted mt-2 text-sm">两条以上指标的单位类型、口径、结果类型和确认条件都一致时，可在这里并排查看。</p>
            <div v-else class="mt-4 grid gap-3 sm:grid-cols-2">
              <article v-for="group in project.groups" :key="rowKey(group.rows[0])" class="rounded-lg border border-stone-200 p-4 dark:border-stone-700">
                <h3 class="font-semibold">{{ group.label }}</h3>
                <p class="muted mt-1 text-xs">{{ metricLabel(group.metric) }} · {{ scopeLabel(group.scope) }} · {{ basisLabel(group.basis) }}</p>
                <p class="muted mt-1 text-xs">{{ group.conditions }}</p>
                <dl class="mt-3 divide-y divide-stone-200 dark:divide-stone-700">
                  <div v-for="row in group.rows" :key="rowKey(row)" class="flex items-center justify-between gap-2 py-2 text-sm">
                    <dt>{{ row.scheme }}</dt><dd class="whitespace-nowrap font-semibold tabular-nums">{{ row.value }} {{ row.unit }}</dd>
                  </div>
                </dl>
              </article>
            </div>
          </section>

          <section class="panel p-4 sm:p-6" aria-labelledby="extraction-title">
            <h2 id="extraction-title" class="section-title">资料与候选值</h2>
            <form class="mt-4 flex flex-wrap items-end gap-2" @submit.prevent="searchPapers">
              <label class="min-w-48 flex-1" for="benchmark-search">从文献库添加<input id="benchmark-search" v-model="search" maxlength="500" type="search" placeholder="输入论文标题、关键词或 DOI" /></label>
              <button class="secondary" :disabled="busy || search.trim().length < 2">搜索文献</button>
            </form>
            <div v-if="results" class="mt-3 rounded-lg border border-stone-200 p-3 dark:border-stone-700">
              <p v-if="!results.length" class="muted text-sm">没有匹配论文，可调整搜索词。</p>
              <template v-else>
                <label v-for="item in results" :key="item.id" class="flex items-start gap-2 py-1.5 text-sm font-normal">
                  <input v-model="selected" type="checkbox" :value="item.id" :disabled="alreadyAdded(item.id) || busy" />
                  <span>{{ item.title }} <span v-if="alreadyAdded(item.id)" class="muted text-xs">已加入</span></span>
                </label>
                <button type="button" class="primary mt-2" :disabled="busy || !selected.length" @click="addPapers">加入所选论文</button>
              </template>
            </div>

            <div v-if="project.sources.length" class="mt-5 grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.7fr)]">
              <div class="space-y-1.5" aria-label="已加入的论文">
                <button v-for="item in project.sources" :key="item.item_id" type="button" class="project-link w-full" :aria-pressed="currentSource === item.item_id"
                  :disabled="busy" :class="{selected: currentSource === item.item_id}" @click="currentSource = item.item_id; draft = null">
                  <span class="block break-words">{{ item.title }}</span><span class="muted mt-1 block text-xs">{{ item.source_basis }} · {{ item.candidates.length }} 个候选值</span>
                </button>
              </div>
              <div v-if="source" class="min-w-0 rounded-lg border border-stone-200 p-4 dark:border-stone-700">
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <h3 class="text-sm font-semibold">来源片段里的数值</h3>
                  <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="source-link text-xs">打开论文来源 ↗</a>
                </div>
                <p v-if="!source.candidates.length" class="muted mt-3 text-sm">当前来源片段里没有识别到支持的速率、单位比特能耗或时间单位。</p>
                <ul v-else class="mt-1 divide-y divide-stone-200 dark:divide-stone-700">
                  <li v-for="candidate in source.candidates" :key="candidate.position" class="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
                    <div><strong>{{ candidate.original }}</strong><span class="muted ml-2 text-xs">{{ metricLabel(candidate.metric) }}</span></div>
                    <button type="button" class="text-action" :disabled="busy" @click="editMeasurement(source, candidate)">
                      {{ confirmed.has(rowKey({ item_id: source.item_id, position: candidate.position })) ? '查看 / 编辑' : '核对并录入' }}
                    </button>
                  </li>
                </ul>
              </div>
            </div>

            <form v-if="draft && draftEvidence" ref="confirmationForm" class="mt-5 space-y-3 rounded-lg border border-orange-300 p-4 dark:border-orange-900" @submit.prevent="saveMeasurement">
              <h3 class="font-semibold">核对 {{ draftEvidence.original }}</h3>
              <blockquote class="rounded bg-stone-100 p-3 text-sm leading-relaxed dark:bg-stone-900">{{ draftEvidence.quote }}</blockquote>
              <p class="muted text-xs">统一单位为 {{ draftEvidence.value }} {{ draftEvidence.unit }}</p>
              <label>方案名称<input v-model="draft.scheme" maxlength="100" required /></label>
              <div class="grid gap-3 sm:grid-cols-2">
                <label>指标口径<select v-model="draft.scope"><option v-for="(label, key) in catalog.scopes" :key="key" :value="key">{{ label }}</option></select></label>
                <label>结果类型<select v-model="draft.basis"><option v-for="(label, key) in catalog.bases" :key="key" :value="key">{{ label }}</option></select></label>
              </div>
              <label>原文条件<textarea v-model="draft.conditions" maxlength="500" rows="2" placeholder="记录负载、通道数或测量范围。条件未确认可留空。" /></label>
              <label>确认的对照组（选填）<input v-model="draft.comparison_group" maxlength="100" placeholder="例如，同一论文的 BERT 对照" /></label>
              <p class="muted text-xs">相同组名和相同原文条件才可并排。论文内对照限同一来源。</p>
              <div class="flex justify-end gap-2"><button type="button" class="secondary" :disabled="busy" @click="draft = null">取消</button><button class="primary" :disabled="busy || !draft.scheme.trim()">保存指标</button></div>
            </form>
          </section>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.panel { @apply rounded-xl border border-stone-200 bg-white shadow-sm dark:border-stone-700 dark:bg-stone-800; }
.section-title { @apply font-serif text-xl font-bold; }
.muted { @apply text-stone-600 dark:text-stone-300; }
.primary { @apply inline-flex items-center rounded-lg bg-orange-700 px-3.5 py-2 text-sm font-semibold text-white hover:bg-orange-800 disabled:cursor-not-allowed disabled:opacity-50; }
.secondary { @apply inline-flex items-center rounded-lg border border-stone-300 bg-white px-3.5 py-2 text-sm font-medium hover:bg-stone-100 disabled:cursor-not-allowed disabled:opacity-50 dark:border-stone-600 dark:bg-stone-800 dark:hover:bg-stone-700; }
.source-link { @apply break-words text-accent underline decoration-stone-300 underline-offset-4 hover:decoration-current; }
.text-action { @apply rounded px-1 py-1 text-xs font-semibold text-accent hover:bg-orange-50 disabled:opacity-50 dark:hover:bg-stone-700; }
.project-link { @apply rounded-lg border border-transparent px-2.5 py-2 text-left text-sm hover:bg-stone-100 disabled:opacity-50 dark:hover:bg-stone-700 xl:w-full; }
.project-link.selected { @apply border-orange-200 bg-orange-50 text-stone-950 dark:border-orange-900 dark:bg-orange-950/30 dark:text-stone-100; }
th,td { @apply px-3 py-2.5; }
label { @apply block text-sm font-medium; }
label.flex { display: flex; }
input:not([type=checkbox]), select, textarea { @apply mt-1 block w-full rounded-lg border border-stone-300 bg-white px-3 py-2.5 text-sm font-normal text-stone-900 placeholder:text-stone-500 dark:border-stone-600 dark:bg-stone-900 dark:text-stone-100; }
input[type=checkbox] { @apply mt-0.5; }
</style>
