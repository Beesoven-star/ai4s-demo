<script setup lang="ts">
import { computed, ref } from 'vue'
import { judgment } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'
import { openSubject } from '../research-subjects'
import { IS_STATIC } from '../static-mode'
import { change, comparison, share, type Board, type Proposal, type Link } from '../planning'
import { usePlanningNav } from '../planning-nav'

const props = defineProps<{ row: Proposal; board: Board }>()
const emit = defineEmits<{ record: [paper: Link] }>()
const { page, view } = usePlanningNav()
const tabs = computed(() => [
  { key: 'evidence', label: '新闻报道' },
  { key: 'papers', label: '论文与标准' },
  ...(props.row.leads.length ? [{ key: 'leads' as const, label: '跟踪线索' }] : []),
] as const)
const periods = computed(() => [
  { name: '本期', signal: props.row.current, total: props.board.current.events, events: props.row.events },
  { name: '上期', signal: props.row.previous, total: props.board.previous.events, events: props.row.earlier },
])
const shares = computed(() => periods.value.map(p => p.signal.events / (p.total || 1)))
const teams = computed(() => {
  const items = props.row.papers.filter(p => p.technical).flatMap(p => p.subjects.map(s => ({ ...s, paper: p })))
  return items.filter((s,i) => items.findIndex(other => s.id === other.id) === i)
})
const searching = ref(false)
const lookup = ref<{ papers: Link[]; warning?: string; checked?: number }>()
async function supplement() {
  if (searching.value) return
  searching.value = true
  try {
    lookup.value = await judgment('/planning/' + encodeURIComponent(props.row.topic) + '/supplement','POST')
  } catch {
    lookup.value = {papers:[],warning:'检索未完成，请稍后重试。'}
  } finally { searching.value = false }
}
</script>

<template>
  <div class="space-y-6">
    <h2 class="plan-title">研判依据</h2>
    <nav class="plan-filters" aria-label="资料类型">
      <RouterLink v-for="tab in tabs" :key="tab.key" replace :to="page(tab.key)"
        :aria-current-value="tab.key === view ? 'page' : 'false'">
        {{ tab.label }}
      </RouterLink>
    </nav>

    <template v-if="view === 'evidence'">
      <section v-if="row.gaps.length && row.status !== 'watch'" class="space-y-2">
        <h3 class="text-base font-semibold">还缺哪些证据</h3>
        <ul class="list-disc space-y-1 pl-5 marker:text-teal-700"><li v-for="gap in row.gaps" :key="gap">{{ gap }}</li></ul>
      </section>
      <section class="plan-panel space-y-4">
        <div class="flex flex-wrap items-baseline justify-between gap-1">
          <h3 class="text-base font-semibold">相关事件占全部热点的比例</h3>
          <span class="plan-muted">{{ change(row) }}</span>
        </div>
        <div class="space-y-3 tabular-nums">
          <div v-for="(p, index) in periods" :key="p.name" class="grid grid-cols-[auto_minmax(1rem,1fr)_3.5rem_auto] items-center gap-2 sm:gap-4">
            <span>{{ index ? '前' : '近' }} {{ board.days }} 天</span>
            <div class="h-2 rounded bg-stone-100 dark:bg-stone-800" aria-hidden="true">
              <div :class="index ? 'bg-stone-400' : 'bg-teal-700 dark:bg-teal-500'" class="h-full rounded" :style="{width:100*shares[index]/Math.max(.01,...shares)+'%'}" />
            </div>
            <span class="text-right">{{ share(p.signal.events,p.total) }}</span>
            <span class="plan-muted min-w-[5rem] text-right text-xs">{{ p.signal.events }} / {{ p.total }} 起</span>
          </div>
        </div>
        <p class="plan-muted">{{ comparison(board,row) }}</p>
        <details>
          <summary class="w-fit font-medium">查看统计细节</summary>
          <div class="mt-3 space-y-2">
            <p>本期专题涉及 {{ row.current.broad }} 起事件，有 {{ row.current.events }} 起与这个方向有关，来自 {{ row.current.media }} 家媒体，分布在 {{ row.current.days }} 天。其中 {{ row.current.technical }} 起的标题包含相关技术词。另有 {{ row.technicalPapers }} 篇论文的题名包含相关技术词。</p>
            <p v-if="row.current.candidate && row.current.candidate.events < row.current.events">剔除融资、订单等商业消息后，剩下 {{ row.current.candidate.events }} 起事件，覆盖 {{ row.current.candidate.media }} 家媒体和 {{ row.current.candidate.days }} 个报道日。</p>
            <p v-if="row.current.thirds">近 30 天按时间分为三段，每 10 天分别有 {{ row.current.thirds.join('、') }} 起事件。每起事件按最新报道日期计入。</p>
            <p v-for="p in periods" :key="p.name">{{ p.name }}在两期共同媒体中占 {{ p.signal.common }} / {{ (p.name === '本期' ? board.current : board.previous).common?.events ?? 0 }} 起。{{ Object.entries(p.signal.sources).map(([name,n]) => name + ' × ' + n).join('　') }}</p>
            <RouterLink :to="page('method')" class="plan-link">统计说明与资料缺口</RouterLink>
          </div>
        </details>
      </section>

      <section v-for="(period,index) in periods" :key="period.name">
        <h3 class="mb-2 text-base font-semibold">{{ period.name }}事件 <span class="plan-muted ml-2 text-sm font-normal">{{ index ? board.previous.from : board.current.from }} 至 {{ index ? board.previous.to : board.current.to }}</span></h3>
        <p v-if="!period.events.length" class="plan-muted py-2">这段时间没有符合条件的相关报道。</p>
        <ul class="divide-y divide-stone-200 dark:divide-stone-800">
          <li v-for="event in period.events" :key="event.reports[0].id" class="space-y-1.5 py-4">
            <p class="plan-muted text-xs">{{ event.date }} · {{ event.reports[0].source }} · {{ event.technical ? '标题含技术关键词' : event.business ? '商业消息，仅计热度' : '背景线索' }}</p>
            <RouterLink :to="{name:'discover-detail',params:{id:event.reports[0].id}}" class="block text-base font-semibold leading-7 hover:underline">{{ event.title }}</RouterLink>
            <p v-if="event.boundary" class="plan-muted">{{ event.boundary }}</p>
            <details v-if="event.reports.length > 1">
              <summary class="plan-link w-fit">查看 {{ event.reports.length }} 篇相关报道</summary>
              <div v-for="source in event.reports" :key="source.id" class="mt-2">
                <RouterLink class="hover:underline" :to="{name:'discover-detail',params:{id:source.id}}">{{ source.source }} · {{ source.title }}</RouterLink>
                <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" class="plan-link ml-2" target="_blank" rel="noreferrer">原文 ↗</a>
              </div>
            </details>
            <a v-else-if="safeExternalUrl(event.reports[0].url)" class="plan-link" :href="safeExternalUrl(event.reports[0].url)" target="_blank" rel="noreferrer">阅读原文 ↗</a>
          </li>
        </ul>
      </section>
      <div class="space-y-1 border-t border-stone-200 pt-4 dark:border-stone-700">
        <p v-if="row.evaluation" class="plan-muted">专题评价的局限（{{ row.evaluation.through }} · {{ row.evaluation.stage }}）　{{ row.evaluation.limits }}</p>
        <RouterLink class="plan-link" :to="{name:'ic-technology-topic',params:{topicId:row.topic}}">查看{{ row.name }}的评价和引文</RouterLink>
      </div>
    </template>

    <template v-else-if="view === 'leads'">
      <p class="plan-muted">这些线索与当前方向有共同报道。先核对依据，再决定是否安排任务。</p>
      <article v-for="q in row.leads" :key="q.id" class="plan-panel space-y-3">
        <h3 class="text-base font-semibold"><RouterLink class="hover:underline" :to="{name:'ic-technology-topic',params:{topicId:q.id}}">{{ q.name }} ↗</RouterLink></h3>
        <p>{{ q.question }}</p>
        <p class="plan-muted">前 {{ board.days }} 天 {{ q.previous }} 起相关事件，近 {{ board.days }} 天 {{ q.current }} 起。</p>
        <RouterLink v-if="q.news[0]" :to="{name:'discover-detail',params:{id:q.news[0].id}}" class="plan-link block">{{ q.news[0].date }} · {{ q.title }}</RouterLink>
        <p v-if="q.boundary" class="plan-muted">{{ q.boundary }}</p>
        <div v-if="!IS_STATIC" class="flex flex-wrap gap-3">
          <RouterLink v-if="!row.review?.hold && !row.tasks?.some(t=>t.lead===q.id)" class="plan-secondary" :to="page('task',{lead:q.id})">按此线索拟定补证任务</RouterLink>
          <RouterLink class="plan-secondary" :to="{name:'visit-screening',query:{topic:q.id, question:q.question}}">查找相关团队</RouterLink>
        </div>
      </article>
    </template>

    <template v-else>
      <section class="space-y-3">
        <h3 class="text-base font-semibold">相关论文 <span class="plan-muted ml-1 text-sm font-normal">共 {{ row.paperCount }} 篇，列出 {{ row.papers.length }} 篇</span></h3>
        <p v-if="!row.papers.length" class="plan-muted">库内还没有匹配的论文，需从原始研究或独立试验补充证据。</p>
        <ol class="divide-y divide-stone-200 dark:divide-stone-800">
          <li v-for="paper in row.papers" :key="paper.id" class="space-y-1 py-3">
            <p class="plan-muted text-xs leading-5">{{ paper.date || '日期待核' }} · {{ paper.technical ? '标题含技术关键词' : '背景线索' }} · {{ paper.abstract ? '有摘要或简介' : '仅题名' }} · {{ paper.local ? '文库' : '主体档案' }}</p>
            <a :href="safeExternalUrl(paper.url)" class="plan-link block text-base leading-7" target="_blank" rel="noreferrer">{{ paper.title }} ↗</a>
            <details v-if="paper.local || paper.subjects.length">
              <summary class="plan-muted w-fit">查看关联资料</summary>
              <RouterLink v-if="paper.local" class="plan-link" :to="{name:'discover-detail',params:{id:paper.id}}">库内详情</RouterLink>
              <p v-for="s in paper.subjects" :key="s.id"><button class="plan-link" @click="openSubject(s.id)">{{ s.name }}</button> · {{ s.role }}</p>
            </details>
          </li>
        </ol>
      </section>
      <div v-if="!IS_STATIC" class="plan-panel space-y-3">
        <button class="plan-secondary" type="button" :disabled="searching" @click="supplement">{{ searching ? '正在查找库外文献…' : '用 Crossref 补查论文' }}</button>
        <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">仅发送固定检索词“{{ row.query }}”。候选不计入研判，核对原文后可填入本地依据。</p>
        <template v-if="lookup">
          <p role="status">{{ lookup.warning || '检查了 ' + lookup.checked + ' 条题录，去重及题名筛选后列出 ' + lookup.papers.length + ' 篇。' }}</p>
          <p v-for="paper in lookup.papers" :key="paper.url">
            <a class="plan-link" :href="safeExternalUrl(paper.url)" target="_blank" rel="noreferrer">{{ paper.title }} ↗</a>
            <span class="mx-2 text-xs">{{ paper.source }} · {{ paper.date }}</span>
            <button class="plan-link" @click="emit('record',paper)">{{ row.review?.reference ? '拟替换依据' : '填入依据' }}</button>
          </p>
        </template>
      </div>
      <section class="space-y-3">
        <h3 class="text-base font-semibold">协作单位</h3>
      <p v-if="teams.length">下列单位与样本论文有关。能否承担这项验证，需另外确认。</p>
      <div v-if="teams.length" class="flex flex-wrap gap-2">
        <button v-for="team in teams.slice(0,5)" :key="team.id" :title="team.paper.title" class="rounded border border-stone-300 px-2 py-1 text-left plan-link dark:border-stone-700" @click="openSubject(team.id)">{{ team.name }}</button>
      </div>
      <p v-else-if="!IS_STATIC">当前论文样本未关联到可核对的具体单位，可先按专题筛选调研对象。</p>
      </section>
      <section v-if="row.references.length || row.standard" class="space-y-3">
        <h3 class="text-base font-semibold">参考资料与标准</h3>
      <div v-for="link in row.references" :key="link.url">
        <a class="plan-link" :href="safeExternalUrl(link.url)" target="_blank" rel="noreferrer">{{ link.title }} ↗</a>
        <p>{{ link.use }}</p>
      </div>
      <p v-if="row.standard">相关已发布标准 · {{ row.standard.date }}
        <a class="plan-link" :href="safeExternalUrl(row.standard.url)" target="_blank" rel="noreferrer">{{ row.standard.title }} ↗</a>
        <RouterLink class="ml-2 plan-link" to="/standards">核对版本</RouterLink>
      </p>
    </section>
    </template>
  </div>
</template>
