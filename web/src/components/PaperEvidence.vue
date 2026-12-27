<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { judgment } from '../ic-judgment'
import WorkFiles from './WorkFiles.vue'
import { amounts, locator, isSectioned, affiliations, coverage, exportArticle, origin, type PaperDetail, type PaperResults } from '../paper-evidence'

const props = defineProps<{ paperId?: string; documentId?: string; factId?: string }>()
const box = ref<HTMLDialogElement>()
const panel = ref<HTMLElement>()
const query = ref('')
const filter = ref('')
const view = ref('')
const list = ref<PaperResults>()
const paper = ref<PaperDetail>()
const busy = ref(false)
const error = ref('')
const step = 10
let pending: AbortController | undefined
onUnmounted(() => pending?.abort())

async function get<T>(path: string, done: (data: T) => void) {
  pending?.abort()
  const controller = pending = new AbortController()
  busy.value = true
  error.value = ''
  try {
    const data = await judgment<T>('/paper-evidence' + path, 'GET', undefined, controller.signal)
    if (!controller.signal.aborted) done(data)
  } catch (err) {
    if (!controller.signal.aborted) error.value = (err as Error).message
  } finally {
    if (!controller.signal.aborted) {
      busy.value = false
      await nextTick()
      if (panel.value) panel.value.scrollTop = 0
    }
  }
}

function search(offset = 0) {
  paper.value = undefined
  const params = new URLSearchParams({ q: query.value.trim(), mode: filter.value,
    offset: String(offset), limit: String(step), item: props.paperId || '' })
  void get<PaperResults>('?' + params, data => {
    list.value = data
    if (props.paperId && data.total === 1 && !filter.value && !query.value) show(data.results[0].id)
  })
}

function show(id: string) {
  view.value = ''
  void get<PaperDetail>('/' + encodeURIComponent(id), data => { paper.value = data })
}

function open() {
  box.value?.showModal()
  if (props.documentId) show(props.documentId)
  else search()
}
function back() {
  paper.value = undefined
  if (panel.value) panel.value.scrollTop = 0
}
const facts = computed(() => {
  const rows = paper.value?.facts || []
  const filtered = rows.filter(f => !view.value || f.kind === view.value ||
    (view.value === 'conditions' && (f.conditions.length || f.kind === 'setup')))
  return filtered.sort((a, b) => Number(b.id === props.factId) - Number(a.id === props.factId))
})
const modes = computed(() => [...new Map(paper.value?.facts.map(f => [f.kind, f.mode]))])
const groups = computed(() => {
  const byQuote = new Map<string, { names: string[]; quote: string; page: number }>()
  for (const r of paper.value?.credit.roles ?? []) {
    const key = r.page + '/' + r.quote
    if (!byQuote.has(key)) byQuote.set(key, { names: [], quote: r.quote, page: r.page })
    byQuote.get(key)!.names.push(r.name)
  }
  return Array.from(byQuote.values())
})
</script>

<template>
  <button type="button" class="paper-open text-teal-800 dark:text-teal-300" @click="open">
    <slot>查论文证据库</slot>
  </button>
  <Teleport to="body">
    <dialog ref="box" class="paper-box bg-white text-stone-900 dark:bg-stone-900 dark:text-stone-100"
      aria-label="论文证据库" @close="pending?.abort()">
      <div class="flex items-center justify-between gap-3 border-b border-stone-200 px-5 py-3 dark:border-stone-700">
        <button v-if="paper && !documentId && !paperId" type="button" class="paper-open" @click="back">← 返回检索结果</button>
        <b v-else>论文证据库</b>
        <button type="button" class="rounded px-2 py-1 hover:bg-stone-100 dark:hover:bg-stone-800" @click="box?.close()">关闭 ×</button>
      </div>
      <div ref="panel" class="paper-content">
        <p v-if="busy" role="status">正在读取本地论文证据…</p>
        <p v-else-if="error" role="alert">{{ error }} <button type="button" class="paper-open" @click="open">重试</button></p>
        <template v-else-if="paper">
          <p class="muted">{{ origin[paper.origin] }} · {{ isSectioned(paper) ? '按章节可读' : coverage[paper.coverage] }} · {{ paper.readable }} / {{ paper.total ?? '未知' }} {{ isSectioned(paper) ? '节' : '页' }}
            <span v-if="paper.edition"> · {{ paper.edition }}</span></p>
          <h3 class="my-2 text-lg font-semibold leading-7">{{ paper.title }}</h3>
          <div class="flex flex-wrap gap-x-5 gap-y-2">
            <a v-if="safeExternalUrl(paper.url)" class="paper-open" :href="safeExternalUrl(paper.url)"
              target="_blank" rel="noopener noreferrer">打开论文 ↗</a>
            <button type="button" class="paper-open" @click="exportArticle(paper)">下载证据与分工表</button>
          </div>
          <details v-if="paper.limitations?.length" class="mt-4 rounded-lg bg-amber-50 px-4 py-3 dark:bg-amber-950">
            <summary class="cursor-pointer font-medium">同篇论文的限制或反例 · {{ paper.limitations.length }} 条</summary>
            <p class="muted">请核对与本次实验是否相关。以下片段不计入直接依据。</p>
            <p v-for="r in paper.limitations" :key="r.quote" class="mt-2">
              <b>{{ r.label }}</b>
              <a v-if="safeExternalUrl(r.url)" :href="safeExternalUrl(r.url)" class="paper-open ml-2" target="_blank" rel="noopener noreferrer">{{ locator(r) }} ↗</a>
              <span class="block">{{ r.quote }}</span>
            </p>
          </details>
          <section class="mt-4 rounded-lg bg-stone-50 p-4 dark:bg-stone-800">
            <WorkFiles :assets="paper.materials" :declarations="paper.declarations" />
            <template v-if="!isSectioned(paper)">
            <h4 class="font-semibold mt-3">PDF 原文明确的个人分工</h4>
            <p v-if="!groups.length" class="muted mt-1">未在 PDF 中定位到可明确归人的分工声明。署名、通讯作者和共同贡献均不能证明谁做了实验。</p>
            <div v-for="g in groups" :key="g.quote + g.page" class="mt-3">
              <strong>{{ g.names.join('、') }}</strong>
              <a v-if="safeExternalUrl(paper.url)" class="paper-open ml-2" target="_blank" rel="noopener noreferrer"
                :href="safeExternalUrl(paper.url + '#page=' + g.page)">第 {{ g.page }} 页 ↗</a>
              <p>{{ g.quote }}</p>
            </div>
            <details class="mt-3">
              <summary class="cursor-pointer font-medium">论文署名与机构线索 · {{ paper.credit.people.length }} 人，{{ paper.institutionCount }} 条机构表述</summary>
              <p v-if="paper.credit.affiliations.length" class="muted mt-2">{{ paper.credit.affiliations.join(' / ') }}</p>
              <p v-else class="muted">未可靠识别论文首页的机构，请打开原文核对。</p>
              <div v-for="p in paper.credit.people" :key="p.name" class="mt-2">
                <b>{{ p.name }}</b>　{{ p.affiliation }} <span class="muted">第 {{ p.page }} 页 · </span> <span class="muted">{{ affiliations[p.link] }}</span>
              </div>
            </details>
            </template>
            <p v-else-if="!paper.declarations?.length" class="muted">当前章节未核到明确分工，署名不能证明谁做了实验。</p>
          </section>
          <div class="mt-5 flex flex-wrap items-center justify-between gap-2">
            <strong>实验与方法 · {{ facts.length }} 条</strong>
            <select v-model="view" aria-label="筛选正文记录">
              <option value="">全部正文记录</option>
              <option value="conditions">含实验条件</option>
              <option v-for="[k, name] in modes" :key="k" :value="k">{{ name }} ({{ paper.counts[k] }})</option>
            </select>
          </div>
          <p class="muted mt-2">数字按原句保留，可能含对照组和配置参数。仅据同一实验的完整口径判断。表格行需核对表头和单位。</p>
          <article v-for="f in facts" :key="f.id" class="paper-row" :class="{ focus: f.id === factId }">
            <div class="flex flex-wrap items-center gap-x-3">
              <strong>{{ f.scopeOnly ? '对象或设置，仅供定位' : f.mode }}</strong>
              <span v-if="f.id === factId" class="text-teal-800 dark:text-teal-300">本项命中</span>
              <a v-if="safeExternalUrl(f.url)" :href="safeExternalUrl(f.url)" class="paper-open" target="_blank"
                rel="noopener noreferrer">{{ locator(f) }} ↗</a>
              <span v-if="f.comparative" class="muted">含比较或相对值</span>
            </div>
            <p class="my-1" lang="und">{{ f.quote }}</p>
            <p v-if="f.conditions.length"><span class="muted">条件线索　</span>{{ f.conditions.join('、') }}</p>
            <p v-if="f.values.length"><span class="muted">原句数字　</span>{{ amounts(f.values) }}</p>
            <details v-if="f.simulationContext" class="muted mt-1">
              <summary class="cursor-pointer">同篇{{ locator(f.simulationContext) }}包含仿真设置</summary>
              <p>{{ f.simulationContext.quote }}</p>
            </details>
          </article>
          <p v-if="!facts.length" class="muted mt-2">暂无符合条件的正文片段，不能据此推断论文没有实验。</p>
        </template>
        <template v-else-if="list">
          <form v-if="!paperId" class="flex flex-wrap gap-2" @submit.prevent="search()">
            <input v-model="query" maxlength="120" aria-label="检索论文证据" type="search" class="min-w-0 flex-1 basis-56"
              placeholder="题名、作者、机构或正文关键词">
            <select v-model="filter" aria-label="筛选论文" @change="search()">
              <option value="">所有论文</option>
              <option value="roles">有明确分工</option>
              <option value="affiliations">有机构线索</option>
              <option value="conditions">有实验条件</option>
              <option v-for="(label,k) in list.labels" :key="k" :value="k">{{ label }}</option>
            </select>
            <button type="submit" class="rounded bg-teal-800 px-4 py-1.5 text-white">检索</button>
          </form>
          <p class="muted mt-3" role="status">
            <template v-if="list.total">匹配 {{ list.total }} 个版本 · 显示 {{ list.offset + 1 }}–{{ list.offset + list.results.length }}</template>
            <template v-else-if="paperId">这篇论文暂时没有可核对的正文记录。可以先查摘要或原文链接。</template>
            <template v-else>未找到匹配记录。请改用原文关键词或缩小筛选条件。</template>
          </p>
          <article v-for="entry in list.results" :key="entry.id" class="paper-row">
            <button type="button" class="paper-open text-left font-medium" @click="show(entry.id)">{{ entry.title }}</button>
            <p class="muted">{{ entry.edition || origin[entry.origin] }} · {{ isSectioned(entry) ? '按章节可读' : coverage[entry.coverage] }} · {{ entry.readable }} {{ isSectioned(entry) ? '节' : '页' }}
              · {{ entry.roleCount ? entry.roleCount + ' 条个人分工' : '分工待核' }}
              · {{ entry.counts.measured || 0 }} 条明确测量表述</p>
          </article>
          <div v-if="list.total > step" class="mt-2 flex justify-between">
            <button type="button" class="paper-open" :disabled="!list.offset" @click="search(list.offset - step)">上一页</button>
            <button type="button" class="paper-open" :disabled="list.offset + step >= list.total" @click="search(list.offset + step)">下一页</button>
          </div>
        </template>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.paper-box { width: min(50rem, calc(100vw - 1.25rem)); max-height: 90dvh; margin: auto; border-radius: .85rem;
  box-shadow: 0 16px 70px #0003; padding: 0; border: 0; font-size: .9rem; line-height: 1.65; }
.paper-box::backdrop { background: rgb(12 23 30 / .48); }
.paper-content { max-height: calc(90dvh - 4.5rem); overflow-y: auto; overscroll-behavior: contain;
  padding: 1rem clamp(.9rem, 3vw, 1.6rem) 1.4rem; overflow-wrap: anywhere; }
.paper-open { color: light-dark(#075e57,#8cdad0); cursor: pointer; text-underline-offset: 3px; }
.paper-open:hover { text-decoration: underline; }
.paper-open:disabled { opacity: .4; cursor: default; }
.paper-box input,.paper-box select { border: 1px solid #a8a29e80; border-radius: .4rem; padding: .4rem .65rem;
  background-color: inherit; color: inherit; max-width: 100%; }
.paper-box select option { color: #292524; background: white; }
.paper-row { padding: .9rem 0; border-top: 1px solid #a8a29e55; }
.paper-row.focus { border-left: 3px solid #0d9488; padding-left: .8rem; }
.paper-row:first-of-type { margin-top: .65rem; }
.muted { font-size: .82rem; color: light-dark(#57534e, #c5c3bf); }
</style>
