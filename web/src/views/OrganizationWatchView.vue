<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter, type LocationQueryRaw } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import { collectionDay } from '../api/static-data'
import { IS_STATIC } from '../static-mode'
import {
  isWatchStorageEvent, loadWatchMaterials, matchingAliases,
  normalizeWatchName, organizationActivity, organizationInput, readWatchlist, relationLabels,
  saveWatchlist, type Organization, type Relation, type WatchFilters,
} from '../organization-watch'

const route = useRoute()
const router = useRouter()
const watchlist = ref<Organization[]>([])
const managing = ref(false)
const managementButton = ref<HTMLButtonElement>()
const nameInput = ref<HTMLInputElement>()
const name = ref('')
const aliases = ref('')
const editId = ref('')
const storageError = ref('')
const formError = ref('')
const feedError = ref('')
const data = ref<Awaited<ReturnType<typeof loadWatchMaterials>>>()
const loading = ref(false)
const visible = ref(20)
const daysOptions = [7, 30, 90] as const
const types = [{ id: '', label: '全部资料' }, { id: 'paper', label: '文献' }, { id: 'news', label: '新闻' }] as const
let request: AbortController | undefined
let timer: ReturnType<typeof setInterval> | undefined
const availableRelations = Object.entries(relationLabels).filter(([relation]) => relation !== 'subscription')

const filters = computed<WatchFilters>(() => ({
  organization: watchlist.value.find(row => row.id === route.query.organization)?.id,
  contentType: route.query.type === 'paper' || route.query.type === 'news' ? route.query.type : undefined,
  relation: availableRelations.find(([relation]) => relation === route.query.relation)?.[0] as Relation | undefined,
  days: daysOptions.find(day => String(day) === route.query.days) || 30,
}))
const activity = computed(() => organizationActivity(data.value ?? { as_of: collectionDay(new Date().toISOString()), items: [] },
  watchlist.value, filters.value))
const unread = computed(() => activity.value.filter(row => row.matches.some(match => match.unread)).length)
watch(filters, () => { visible.value = 20 })

function filterLink(changes: LocationQueryRaw) {
  return { name: 'organization-watch', query: { ...route.query, ...changes } }
}

function loadList() {
  try {
    watchlist.value = readWatchlist()
    storageError.value = ''
    if (watchlist.value.length && !data.value) void refresh()
  } catch {
    storageError.value = '无法读取此浏览器保存的关注名单。'
  }
}

function sync(event: StorageEvent) {
  if (isWatchStorageEvent(event)) loadList()
}

function persist(rows: Organization[]) {
  try {
    saveWatchlist(rows)
    watchlist.value = rows
    formError.value = ''
    return true
  } catch {
    formError.value = '浏览器无法保存关注名单，请检查网站存储设置。'
    return false
  }
}

function clearForm() {
  name.value = ''
  aliases.value = ''
  editId.value = ''
  formError.value = ''
}

function toggleManagement() {
  managing.value = !managing.value
  if (managing.value) void nextTick(() => nameInput.value?.focus())
  else clearForm()
}

function edit(row: Organization) {
  editId.value = row.id
  name.value = row.name
  aliases.value = row.aliases.join('，')
  formError.value = ''
  void nextTick(() => nameInput.value?.focus())
}

function save() {
  try {
    const details = organizationInput(name.value, aliases.value)
    if (watchlist.value.some(row => row.id !== editId.value && normalizeWatchName(row.name) === normalizeWatchName(details.name))) {
      formError.value = '已关注同名机构或团队。'
      return
    }
    const original = editId.value
    const row = { ...watchlist.value.find(saved => saved.id === original), ...details, id: original || crypto.randomUUID() }
    const rows = original ? watchlist.value.map(saved => saved.id === original ? row : saved) : [...watchlist.value, row]
    if (persist(rows)) {
      clearForm()
      if (!original) {
        managing.value = false
        void router.replace(filterLink({ organization: row.id }))
        void nextTick(() => managementButton.value?.focus())
      }
      if (!data.value) void refresh()
    }
  } catch (error) {
    formError.value = error instanceof Error ? error.message : '无法保存机构或团队。'
  }
}

function remove(row: Organization) {
  if (!persist(watchlist.value.filter(saved => saved.id !== row.id))) return
  if (route.query.organization === row.id) void router.replace(filterLink({ organization: undefined }))
  if (editId.value === row.id) clearForm()
}

function markRead() {
  const visibleMatches = new Set(activity.value.flatMap(row => row.matches.map(match => match.id)))
  const seenAt = Date.now()
  persist(watchlist.value.map(row => visibleMatches.has(row.id) && row.seenAt ? { ...row, seenAt } : row))
}

async function refresh() {
  if (loading.value || !watchlist.value.length) return
  const controller = new AbortController()
  request = controller
  loading.value = true
  try {
    data.value = await loadWatchMaterials(controller.signal)
    feedError.value = ''
  } catch (error) {
    if (!controller.signal.aborted) feedError.value = error instanceof Error ? error.message : '暂时无法读取动态'
  } finally {
    loading.value = false
  }
}

function refreshWhenVisible() {
  if (!document.hidden) refreshAll()
}

function refreshAll() {
  void refresh()
}

onMounted(() => {
  loadList()
  window.addEventListener('storage', sync)
  if (!IS_STATIC) {
    timer = setInterval(refreshWhenVisible, 60_000)
    document.addEventListener('visibilitychange', refreshWhenVisible)
  }
})
onBeforeUnmount(() => {
  request?.abort()
  clearInterval(timer)
  window.removeEventListener('storage', sync)
  document.removeEventListener('visibilitychange', refreshWhenVisible)
})
</script>

<template>
  <div>
    <header class="mb-5 flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 class="font-serif text-3xl font-bold sm:text-4xl">关注动态</h2>
        <p v-if="!watchlist.length" class="mt-2 text-sm leading-6 text-stone-600 dark:text-stone-400">添加人员、机构或团队，查看工作台新收录的相关文献和新闻。</p>
      </div>
      <button v-if="watchlist.length" ref="managementButton" type="button" aria-controls="watch-management"
        :aria-expanded="managing" class="watch-filter text-sm" @click="toggleManagement">{{ managing ? '收起管理' : '管理关注' }}</button>
    </header>
    <p v-if="storageError" class="mb-3 text-sm text-red-700 dark:text-red-400" role="alert">{{ storageError }}</p>
    <section v-show="managing || !watchlist.length" id="watch-management"
      class="mb-5 rounded-lg border border-stone-200 bg-white p-4 dark:border-stone-800 dark:bg-stone-900" aria-labelledby="watched-organizations">
      <div class="flex flex-wrap items-baseline justify-between gap-1">
        <h3 id="watched-organizations" class="font-medium">{{ watchlist.length ? '关注名单' : '添加关注' }}</h3>
        <p class="text-xs text-stone-600 dark:text-stone-400">名单保存在当前浏览器</p>
      </div>
      <form class="mt-3 grid items-end gap-3 sm:grid-cols-[1fr_1.3fr_auto]" @submit.prevent="save">
        <label class="min-w-0 text-sm">
          <span class="mb-1 block">机构或团队名称</span>
          <input ref="nameInput" v-model="name" required maxlength="120" :disabled="!!storageError" class="watch-input" placeholder="如台积电" />
        </label>
        <label class="min-w-0 text-sm">
          <span class="mb-1 block">自定义别名（可选）</span>
          <input v-model="aliases" maxlength="1000" :disabled="!!storageError" class="watch-input" placeholder="多个名称用逗号分隔" />
        </label>
        <div class="flex gap-2">
          <button type="submit" :disabled="!!storageError" class="rounded-md bg-accent px-4 py-2 text-sm text-white disabled:opacity-50">{{ editId ? '保存修改' : '加入关注' }}</button>
          <button v-if="editId" type="button" class="px-2 text-sm text-accent hover:underline" @click="clearForm">取消</button>
        </div>
      </form>
      <p v-if="formError" role="alert" class="mt-3 text-sm text-red-700 dark:text-red-400">{{ formError }}</p>
      <ul v-if="watchlist.length" class="mt-4 divide-y divide-stone-200 border-t border-stone-200 dark:divide-stone-800 dark:border-stone-800">
        <li v-for="row in watchlist" :key="row.id" class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-2.5 text-sm">
          <div class="min-w-0 break-words">
            <span class="font-medium">{{ row.name }}</span>
            <span v-if="matchingAliases(row).length" class="ml-2 text-xs text-stone-600 dark:text-stone-400">{{ matchingAliases(row).join('、') }}</span>
          </div>
          <div class="flex shrink-0 gap-3">
            <button type="button" :aria-label="'编辑 ' + row.name" class="text-accent hover:underline" @click="edit(row)">编辑</button>
            <button type="button" :aria-label="'取消关注 ' + row.name" class="text-stone-600 hover:underline disabled:opacity-50 dark:text-stone-400" @click="remove(row)">取消关注</button>
          </div>
        </li>
      </ul>
    </section>
    <section v-if="watchlist.length" aria-labelledby="organization-activity">
      <h3 id="organization-activity" class="sr-only">机构动态</h3>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <nav aria-label="关注机构筛选" class="flex min-w-0 flex-wrap gap-2 text-sm">
          <RouterLink :to="filterLink({ organization: undefined })" :aria-current="!filters.organization ? 'true' : undefined" class="watch-filter">全部对象</RouterLink>
          <RouterLink v-for="row in watchlist" :key="row.id" :to="filterLink({ organization: row.id })"
            :aria-current="filters.organization === row.id ? 'true' : undefined" class="watch-filter break-words">{{ row.name }}</RouterLink>
        </nav>
        <div v-if="!IS_STATIC" class="flex flex-wrap items-center gap-3 text-sm">
          <button type="button" :disabled="loading" class="text-accent hover:underline disabled:opacity-50" @click="refreshAll">{{ loading ? '正在刷新…' : '刷新动态' }}</button>
        </div>
      </div>
      <div class="my-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-xs text-stone-600 dark:text-stone-400">
        <nav aria-label="资料类型" class="flex flex-wrap gap-3">
          <RouterLink v-for="type in types" :key="type.id" :to="filterLink({ type: type.id || undefined })"
            :aria-current="(filters.contentType || '') === type.id ? 'true' : undefined" class="watch-link">{{ type.label }}</RouterLink>
        </nav>
        <nav aria-label="收录时间范围" class="flex flex-wrap gap-3">
          <RouterLink v-for="days in daysOptions" :key="days" :to="filterLink({ days: days === 30 ? undefined : String(days) })"
            :aria-current="filters.days === days ? 'true' : undefined" class="watch-link">近 {{ days }} 天</RouterLink>
        </nav>
        <label class="inline-flex items-center gap-1.5">
          匹配关系
          <select :value="filters.relation || ''" class="rounded border border-stone-300 bg-transparent px-1.5 py-1 dark:border-stone-700"
            @change="router.replace(filterLink({ relation: ($event.target as HTMLSelectElement).value || undefined }))">
            <option value="">全部</option>
            <option v-for="[relation, label] in availableRelations" :key="relation" :value="relation">{{ label }}</option>
          </select>
        </label>
        <span v-if="IS_STATIC && data">资料截至 {{ data.as_of }}</span>
      </div>
      <p v-if="feedError" role="alert" class="mb-3 text-sm text-red-700 dark:text-red-400">{{ feedError }}<button type="button" class="ml-2 underline" @click="refresh">重试</button></p>
      <p v-if="loading && !data && !activity.length" role="status" class="py-6 text-sm">正在读取已收录资料…</p>
      <p v-else-if="data && !activity.length" class="rounded-lg border border-stone-200 p-5 text-sm text-stone-600 dark:border-stone-800 dark:text-stone-400">
        所选时间范围内暂无匹配资料。可延长日期范围或补充别名。
      </p>
      <template v-else-if="activity.length">
        <p v-if="unread" role="status" class="mb-2 text-sm font-medium text-accent">{{ unread }} 条新进展
          <button type="button" class="ml-2 underline" @click="markRead">标为已读</button>
        </p>
        <p class="mb-2 text-xs text-stone-600 dark:text-stone-400">{{ activity.length }} 条 · 按收录时间</p>
        <ul class="divide-y divide-stone-200 rounded-lg border border-stone-200 bg-white px-4 dark:divide-stone-800 dark:border-stone-800 dark:bg-stone-900">
          <li v-for="{ item, matches, day } in activity.slice(0, visible)" :key="item.id" class="py-4">
            <RouterLink :to="{ name: 'discover-detail', params: { id: item.id }, query: { from: route.fullPath } }"
              class="break-words font-semibold leading-6 hover:text-accent hover:underline">{{ item.title }}</RouterLink>
            <p class="mt-1 break-words text-xs leading-5 text-stone-600 dark:text-stone-400">{{ item.content_type === 'paper' ? '文献' : '新闻' }} · {{ item.source }}<template v-if="item.published_at"> · {{ item.content_type === 'paper' ? '发表' : '发布' }} {{ item.published_at }}</template><template v-else-if="item.publication_month || item.publication_year"> · {{ item.publication_month || item.publication_year }}</template> · 收录 {{ day }}</p>
            <div class="mt-2 flex flex-wrap items-center gap-2 text-xs">
              <span v-for="match in matches" :key="match.id" class="max-w-full break-words rounded border border-accent/30 px-2 py-1 text-accent">{{ match.label }} · {{ relationLabels[match.relation] }}<template v-if="match.unread"> · 新进展</template></span>
              <a v-if="safeExternalUrl(item.url)" :href="safeExternalUrl(item.url)" target="_blank" rel="noopener noreferrer" class="text-stone-600 hover:text-accent hover:underline dark:text-stone-400">原文 ↗</a>
            </div>
            <p v-if="item.summary || item.abstract_text" class="mt-2 line-clamp-2 break-words text-sm leading-6 text-stone-600 dark:text-stone-400">{{ item.summary || item.abstract_text }}</p>
          </li>
        </ul>
        <button v-if="activity.length > visible" type="button" class="mt-4 text-sm font-medium text-accent hover:underline" @click="visible += 20">显示更多</button>
      </template>
    </section>
  </div>
</template>

<style scoped>
.watch-input { @apply w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 text-sm dark:border-stone-700; }
.watch-filter { @apply max-w-full rounded-md border border-stone-200 px-2.5 py-1 text-stone-700 hover:text-accent dark:border-stone-700 dark:text-stone-300; }
.watch-filter[aria-current="true"] { @apply border-accent font-medium text-accent; }
.watch-link { @apply hover:text-accent hover:underline; }
.watch-link[aria-current="true"] { @apply font-semibold text-accent underline; }
</style>
