<script setup lang="ts">
import { IS_STATIC } from "../static-mode"
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  browseSubjectLeads, findSubject, openSubject, openSubjectLead, refreshSubjects, searchSubjects,
  collaborationLabels, subjectCatalog, subjectKindLabels, type SubjectScope, type SubjectLeadPage,
} from '../research-subjects'

const route = useRoute()
const reviewing = computed(() => !IS_STATIC && route.query.view === 'leads')
const query = ref('')
const submittedQuery = ref('')
const kind = ref<SubjectScope | ''>('')
const basis = ref('')
const page = ref(1)
const catalogPageSize = 24
const retry = ref(0)
const leadPage = ref<SubjectLeadPage | null>(null)
const loadingLeads = ref(false)
const loadingCatalog = ref(true)
const catalogError = ref(false)
const leadError = ref(false)
const formal = computed(() => {
  const names = query.value.trim()
  const rows = names ? searchSubjects(names).map(match => match.subject) : subjectCatalog.value
  return rows.filter(subject => (!kind.value || (subject.collaborationScope || subject.kind) === kind.value) &&
    (!basis.value || (subject.recordBasis === 'bibliographic' ? 'bibliographic' : 'reviewed') === basis.value))
})
const catalogPages = computed(() => Math.max(1, Math.ceil(formal.value.length / catalogPageSize)))
const catalogRows = computed(() => formal.value.slice((page.value - 1) * catalogPageSize, page.value * catalogPageSize))
const bibliographicCount = computed(() => formal.value.filter(row => row.recordBasis === 'bibliographic').length)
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

onMounted(loadCatalog)
watch([reviewing, () => route.query.q], ([active, term]) => {
  const prefill = active && typeof term === 'string' ? term.trim().slice(0, 160) : ''
  kind.value = ''
  basis.value = ''
  query.value = prefill
  submittedQuery.value = prefill
  page.value = 1
}, { immediate: true })
watch([query, kind, basis], () => { if (!reviewing.value) page.value = 1 })
watch(catalogPages, count => { if (!reviewing.value && page.value > count) page.value = count })

watch([reviewing, submittedQuery, kind, page, retry, () => subjectCatalog.value.length],
  async ([active, term, type, requestedPage], _prior, onCleanup) => {
    if (!active) return
    const request = new AbortController()
    onCleanup(() => request.abort())
    loadingLeads.value = true
    leadError.value = false
    try {
      const data = await browseSubjectLeads(term, type === 'parent' || type === 'unit' ? '' : type, requestedPage, request.signal)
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
  submittedQuery.value = query.value.trim()
  retry.value += 1
}
</script>

<template>
  <div class="space-y-5">
    <header>
      <h2 class="font-serif text-3xl font-bold">人和机构</h2>
      <nav aria-label="主体库目录" class="mt-4 flex gap-2 border-b border-stone-200 dark:border-stone-700">
        <RouterLink :to="{ name: 'subject-directory' }" :aria-current="!reviewing ? 'page' : undefined"
          class="border-b-2 px-3 py-2 text-sm font-medium"
          :class="!reviewing ? 'border-accent text-accent' : 'border-transparent hover:underline'">已建档</RouterLink>
        <RouterLink v-if="!IS_STATIC" :to="{ name: 'subject-directory', query: { view: 'leads' } }" :aria-current="reviewing ? 'page' : undefined"
          class="border-b-2 px-3 py-2 text-sm font-medium"
          :class="reviewing ? 'border-accent text-accent' : 'border-transparent hover:underline'">待核对线索</RouterLink>
      </nav>
    </header>

    <form class="flex flex-wrap items-end gap-3 rounded-lg border border-stone-200 bg-white p-4 text-sm dark:border-stone-700 dark:bg-stone-900"
      aria-label="筛选主体" @submit.prevent="search">
      <label class="min-w-[12rem] flex-1">
        <span class="block font-medium">名称或别名</span>
        <input v-model="query" type="search" maxlength="160" :placeholder="reviewing ? '例如 Tsinghua University' : '例如 计算所'"
          class="mt-1 w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
      <label v-if="!reviewing">
        <span class="block font-medium">建档依据</span>
        <select v-model="basis" class="mt-1 rounded-md border border-stone-300 bg-white px-3 py-2 dark:border-stone-700 dark:bg-stone-900">
          <option value="">全部记录</option>
          <option value="reviewed">既有核对记录</option>
          <option value="bibliographic">论文署名建档</option>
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
      <button v-if="reviewing" type="submit" class="rounded-md border border-stone-300 px-3 py-2 font-medium text-accent hover:underline dark:border-stone-700">搜索线索</button>
    </form>

    <section v-if="!reviewing" aria-label="已建档主体">
      <p v-if="loadingCatalog" role="status" class="text-sm">正在读取正式主体…</p>
      <p v-else-if="catalogError" role="alert" class="text-sm">读取正式主体失败。
        <button type="button" class="text-accent underline" @click="loadCatalog">重试</button>
      </p>
      <template v-else>
        <p class="mb-2 text-sm text-stone-600 dark:text-stone-300" aria-live="polite">
          共 {{ formal.length }} 个已建档主体<span v-if="bibliographicCount">，其中 {{ bibliographicCount }} 个按论文署名建档</span>
        </p>
        <p v-if="!formal.length" class="text-sm">没有匹配的主体记录。</p>
        <ul v-else class="divide-y divide-stone-200 overflow-hidden rounded-lg border border-stone-200 bg-white dark:divide-stone-700 dark:border-stone-700 dark:bg-stone-900">
          <li v-for="subject in catalogRows" :key="subject.id">
            <button type="button" class="block w-full px-4 py-3 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="openSubject(subject.id)">
              <span class="font-medium text-accent">{{ subject.name }}</span>
              <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ collaborationLabels[subject.collaborationScope || subject.kind] }}<template v-if="subject.city"> · {{ subject.city }}</template></span>
              <span v-if="subject.recordBasis === 'bibliographic'" class="ml-2 text-xs">论文署名建档</span>
              <span v-if="subject.parentId || subject.affiliation || subject.publicationInstitutionId || subject.results[0]" class="mt-1 block text-sm text-stone-600 dark:text-stone-300">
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

    <section v-else aria-label="待核对主体">
      <p class="mb-3 text-sm text-stone-600 dark:text-stone-300">线索来自 JSSC、TCAD 和 ISSCC 的论文署名。打开线索可核对论文和发表时的单位，再确认建档。</p>
      <p v-if="loadingLeads" role="status" class="text-sm">正在读取待核对线索…</p>
      <p v-else-if="leadError" role="alert" class="text-sm">读取线索失败。
        <button type="button" class="text-accent underline" @click="retry += 1">重试</button>
      </p>
      <template v-else-if="leadPage">
        <p class="mb-2 text-sm text-stone-600 dark:text-stone-300" aria-live="polite">共 {{ leadPage.total }} 条待核对线索</p>
        <p v-if="!leadPage.items.length" class="text-sm">{{ submittedQuery.length === 1 ? '请输入至少两个字符查询线索。' : '没有匹配的待核对线索。' }}</p>
        <ul v-else class="divide-y divide-stone-200 overflow-hidden rounded-lg border border-stone-200 bg-white dark:divide-stone-700 dark:border-stone-700 dark:bg-stone-900">
          <li v-for="lead in leadPage.items" :key="lead.id">
            <button type="button" class="block w-full px-4 py-3 text-left hover:bg-stone-50 dark:hover:bg-stone-800" @click="openSubjectLead(lead)">
              <span class="font-medium text-accent">{{ lead.name }}</span>
              <span class="ml-2 text-xs text-stone-600 dark:text-stone-300">{{ subjectKindLabels[lead.kind] }}</span>
              <span v-if="lead.conflict" class="ml-2 text-xs font-semibold text-amber-800 dark:text-amber-300">姓名冲突</span>
              <span v-if="lead.evidence[0]" class="mt-1 block text-sm text-stone-600 dark:text-stone-300">
                {{ lead.evidence[0].affiliations.join('、') }} · {{ lead.evidence[0].venue }} · {{ lead.evidence[0].date }}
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
