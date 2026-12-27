<script setup lang="ts">
import { nextTick, onUnmounted, ref } from 'vue'
import { judgment } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'
import { areas, modes, checkedAt, exportCollection,
  type CollectionDetail, type CollectionPage, type CollectedWork } from '../work-evidence'
import PaperEvidence from './PaperEvidence.vue'
import { mainStatus } from '../work-evidence'
import RelatedStudies from './RelatedStudies.vue'
import WorkFiles from './WorkFiles.vue'

const box = ref<HTMLDialogElement>()
const scroller = ref<HTMLElement>()
const data = ref<CollectionPage>()
const detail = ref<CollectionDetail>()
const draft = ref('')
const q = ref('')
const mode = ref('')
const area = ref('domestic')
const message = ref('')
const busy = ref(false)
const pageSize = 10
let controller: AbortController | undefined
onUnmounted(() => controller?.abort())

function url(offset: number, limit: number) {
  return '/work-evidence?' + new URLSearchParams({ q: q.value, area: area.value, mode: mode.value,
    offset: String(offset), limit: String(limit) })
}
async function action(job: (signal: AbortSignal) => Promise<void>) {
  controller?.abort()
  const active = controller = new AbortController()
  message.value = ''
  busy.value = true
  try {
    await job(active.signal)
  } catch (e) {
    if (!active.signal.aborted) message.value = (e as Error).message
  } finally {
    if (!active.signal.aborted) busy.value = false
  }
}
function search(offset = 0) {
  detail.value = undefined
  if (!offset) q.value = draft.value.trim()
  void action(async signal => {
    const response = await judgment<CollectionPage>(url(offset, pageSize), 'GET', undefined, signal)
    if (!signal.aborted) {
      data.value = response
      await nextTick()
      if (scroller.value) scroller.value.scrollTop = 0
    }
  })
}
function open() {
  box.value?.showModal()
  search()
}
function toggle(row: CollectedWork) {
  if (detail.value?.key === row.key) {
    detail.value = undefined
    return
  }
  void action(async signal => {
    const result = await judgment<CollectionDetail>('/work-evidence/' + encodeURIComponent(row.key), 'GET', undefined, signal)
    if (!signal.aborted) detail.value = result
  })
}
function download() {
  void action(async signal => {
    const items: CollectedWork[] = []
    for (let offset = 0; offset < (data.value?.total ?? 0); offset += 50) {
      const response = await judgment<CollectionPage>(url(offset, 50), 'GET', undefined, signal)
      if (response.updated !== data.value?.updated || response.total !== data.value?.total)
        throw new Error('采集结果已更新，请刷新后下载。')
      items.push(...response.results)
    }
    if (!signal.aborted) exportCollection(items)
  })
}
</script>

<template>
  <button type="button" class="work-action text-teal-800 dark:text-teal-300" @click="open">查队伍成果与附件 →</button>
  <Teleport to="body">
    <dialog ref="box" aria-label="队伍成果与附件" class="work-dialog bg-white text-stone-900 dark:bg-stone-900 dark:text-stone-100"
      @close="controller?.abort()">
      <header class="flex items-center justify-between gap-4 border-b border-stone-200 px-5 py-3 dark:border-stone-700">
        <h3 class="font-semibold">队伍成果与附件</h3>
        <button type="button" class="rounded px-2 py-1 hover:bg-stone-100 dark:hover:bg-stone-800" @click="box?.close()">关闭 ×</button>
      </header>
      <div ref="scroller" class="work-panel text-sm">
        <form class="flex flex-wrap gap-2" @submit.prevent="search()">
          <select v-model="area" aria-label="队伍范围" @change="mode = ''; search()">
            <option v-for="[k, v] in areas" :key="k" :value="k">{{ v }}</option>
          </select>
          <select v-if="area !== 'profiles'" v-model="mode" aria-label="材料类型" @change="search()">
            <option v-for="[k, v] in modes" :key="k" :value="k">{{ v }}</option>
          </select>
          <select v-else v-model="mode" aria-label="线索类型" @change="search()">
            <option value="">全部档案</option>
            <option value="leads">有候选论文</option>
          </select>
          <input v-model="draft" type="search" maxlength="120" class="min-w-0 flex-1" aria-label="检索成果"
            placeholder="队伍、题名、作者、文件名或 DOI">
          <button class="rounded-lg bg-teal-800 px-4 py-2 font-medium text-white">检索</button>
        </form>
        <p v-if="message" role="alert" class="mt-3 text-amber-700 dark:text-amber-200">{{ message }}
          <button type="button" class="work-action" @click="search()">刷新</button>
        </p>
        <p v-if="busy" role="status" class="mt-4">正在读取本地采集记录…</p>
        <template v-if="data">
          <section class="mt-4 rounded-xl bg-stone-50 p-4 leading-6 dark:bg-stone-800">
            <template v-if="area !== 'profiles'">
              <p><b>{{ data.stats.teams }} 支队伍 · {{ data.stats.total }} 条成果关联</b>
                <span class="note">　同一论文可关联多支队伍，以下按关联计数</span></p>
              <div class="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
                <button v-for="[key, name, count] in [['full', '全文可读', data.stats.full], ['files', '补充文件', data.stats.files],
                  ['acceptance', '验收文件', data.stats.acceptance], ['roles', '个人分工', data.stats.roles]]" :key="key"
                  type="button" class="rounded-lg border border-stone-200 px-3 py-2 text-left dark:border-stone-600"
                  :aria-pressed="mode === key" @click="mode = mode === key ? '' : String(key); search()">
                  <span class="note block">{{ name }}</span>
                  <strong class="text-xl tabular-nums">{{ count }}</strong>
                </button>
              </div>
              <p class="note mt-3">已获取 {{ data.stats.distinctFiles }} 份去重补充文件。代码入口、项目立项和单位署名均不计入验收或个人分工。</p>
              <p v-if="data.stats.projectWorks || data.stats.previewWorks" class="note mt-1">
                另有 <button v-if="data.stats.projectWorks" type="button" class="work-action" @click="mode = 'project'; search()">{{ data.stats.projectWorks }} 条含项目引用（可读 {{ data.stats.projectTexts }} 篇）</button>
                <button v-if="data.stats.previewWorks" type="button" class="work-action ml-2" @click="mode = 'preview'; search()">{{ data.stats.previewWorks }} 条有出版页分工线索</button>，单独列示。
              </p>
              <p v-if="data.stats.missing" class="note mt-1">尚缺 {{ data.stats.missing }} 条正文，其中 {{ data.stats.missingWithId }} 条已核出版编号，{{ data.stats.missing - data.stats.missingWithId }} 条还需核准单篇成果。</p>
            </template>
            <p v-else>{{ data.stats.withLeads }} 支队伍有 {{ data.stats.leads }} 条候选关联，来自公开主页、论文目录或题录标识。尚未核准的署名关系不计入队伍实绩。</p>
            <p class="note" v-if="data.state === 'unreadable'">采集索引暂不可读，原论文库仍可查。</p>
            <p class="note" v-else>{{ data.automatic ? '后台增量核对已开启' : '当前仅读取本地记录' }} ·
              最近更新 {{ checkedAt(data.updated) }} <span v-if="data.remaining">· 还有 {{ data.remaining }} 条档案待首次核对</span></p>
          </section>
          <div class="my-4 flex flex-wrap items-center justify-between gap-2">
            <span>检索到 <b>{{ data.total }}</b> 条</span>
            <button v-if="data.total" type="button" class="work-action" :disabled="busy" @click="download">下载当前筛选清单</button>
          </div>
          <p v-if="!data.total" class="note">此范围内暂无相应记录。没有找到材料不代表相关成果不存在。</p>
          <article v-for="row in data.results" :key="row.key" class="border-t border-stone-200 py-4 leading-6 dark:border-stone-700">
            <div class="flex flex-wrap items-baseline justify-between gap-x-4">
              <b>{{ row.name }}</b>
              <span class="text-xs font-medium" :class="row.coverage === 'full' ? 'text-teal-800 dark:text-teal-300' : 'text-amber-800 dark:text-amber-300'">{{ mainStatus(row) }}</span>
            </div>
            <p class="my-1" v-if="row.title !== row.name">{{ row.title }}</p>
            <p class="note" v-if="area !== 'profiles'">
              补充文件 {{ row.files }} 份　验收 {{ row.acceptance }} 份　个人分工 {{ row.roles }} 人　复现或代码入口 {{ row.resources }} 个
            </p>
            <RelatedStudies :record="row" />
            <p v-if="row.retained" class="note">本次未能重新读取，保留 {{ checkedAt(row.retained) }} 已核验的正文。</p>
            <div class="mt-1 flex flex-wrap items-baseline gap-x-4">
              <a class="work-action" v-if="safeExternalUrl(row.url)" :href="safeExternalUrl(row.url)" target="_blank" rel="noopener noreferrer">登记来源 ↗</a>
              <PaperEvidence v-if="row.document" :document-id="row.document">查论文全文证据</PaperEvidence>
              <button class="work-action" :aria-expanded="detail?.key === row.key" type="button" @click="toggle(row)">
                {{ detail?.key === row.key ? '收起' : '材料与核对过程' }} · {{ row.attemptCount }}
              </button>
            </div>
            <section v-if="detail && detail.key === row.key" class="mt-3 rounded-xl bg-stone-50 px-4 py-3 dark:bg-stone-800">
              <div class="note">核对日期 {{ checkedAt(detail.checked) }}
                <span v-if="data.automatic"> · 下次复查不早于 {{ checkedAt(detail.next) }}</span>
              </div>
              <div v-if="detail.identifiers.length" class="note">已核 DOI　
                <a v-for="identifier in detail.identifiers" :key="identifier" class="work-action mr-2" target="_blank"
                  rel="noopener noreferrer" :href="safeExternalUrl('https://doi.org/' + identifier)">{{ identifier }} ↗</a>
              </div>
              <p v-if="detail.method" class="note">{{ detail.method }}</p>
              <p v-for="v in detail.citations" :key="v.url" class="note">
                <a v-if="safeExternalUrl(v.url)" :href="safeExternalUrl(v.url)" class="work-action" target="_blank" rel="noopener noreferrer">机构报道 ↗</a>
                · {{ v.reviewedOn }} 核对原题名 {{ v.title }}
              </p>
              <WorkFiles :assets="detail.assets" :declarations="detail.credits" />
              <div class="mt-3 border-t border-stone-200 pt-2 dark:border-stone-700">
                <b>逐源核对</b>
                <p class="note">取得网页只说明页面可读。题名不符、访问受限及待核线索不会作为直接依据。</p>
                <div v-for="a in detail.attempts" :key="a.url" class="mt-1 flex flex-wrap justify-between gap-x-4">
                  <a v-if="safeExternalUrl(a.url)" :href="safeExternalUrl(a.url)" :title="a.url" target="_blank" rel="noopener noreferrer" class="work-action">{{ a.host }} ↗</a>
                  <span v-if="a.via === 'bibliography' || a.via === 'institution'" class="note">补充题录入口</span>
                  <span class="note">{{ a.label }} · {{ checkedAt(a.checked) }}</span>
                </div>
              </div>
            </section>
          </article>
          <nav v-if="data.total > pageSize" aria-label="成果清单分页" class="mt-2 flex justify-between">
            <button type="button" class="work-action" :disabled="busy || data.offset === 0" @click="search(data.offset - pageSize)">上一页</button>
            <span>{{ data.offset / pageSize + 1 }} / {{ Math.ceil(data.total / pageSize) }}</span>
            <button type="button" class="work-action" :disabled="busy || data.offset + pageSize >= data.total" @click="search(data.offset + pageSize)">下一页</button>
          </nav>
        </template>
      </div>
    </dialog>
  </Teleport>
</template>

<style scoped>
.work-dialog { width: min(55rem, 95vw); max-width: 95vw; padding: 0; margin: auto; border-radius: 1rem; overflow: hidden; max-height: 92dvh; }
.work-dialog::backdrop { background: rgb(20 20 18 / 42%); }
.work-panel { max-height: calc(92dvh - 4.25rem); padding: 1.15rem; overflow-y: auto; overscroll-behavior: contain; overflow-wrap: anywhere; }
.work-panel input, .work-panel select { border: 1px solid #8887; background-color: transparent; border-radius: .5rem; padding: .4rem .6rem; max-width: 100%; }
.work-panel button[aria-pressed=true] { outline: 2px solid #0d9488; }
.work-action { font-weight: 550; text-underline-offset: 3px; }
.work-action:hover { text-decoration: underline; }
.work-action:disabled { opacity: .48; }
.work-panel .note { font-size: .8rem; line-height: 1.55; color: #57534e; }
:global(.dark) .work-panel .note { color: #d6d3d1; }
:global(.dark) .work-panel option { background-color: #292524; }
@media(max-width: 580px) {
  .work-panel { padding: .9rem; }
  .work-panel input { flex-basis: 50%; }
}
</style>
