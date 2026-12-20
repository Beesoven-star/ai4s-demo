<script setup lang="ts">
import { computed } from 'vue'
import type { TeamReport } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'
import { findSubject, openSubject } from '../research-subjects'

const props = defineProps<{ report: TeamReport; owners: string[] }>()
const potentialNote = computed(() => {
  const targets = new Set(props.report.groups.potential.flatMap(t => t.links.map(l => l.label)))
  if (targets.size === 1) return '可协助核对「' + [...targets][0] + '」，能否迁移到当前条件还需确认。'
  return '已有相关工具或方法，需先验证能否迁移。'
})
const sections = [
  { key: 'priority', title: '优先攻关队伍', note: '有直接相关的国内成果，可先核实承担条件。' },
  { key: 'potential', title: '潜在攻关队伍', note: '' },
  { key: 'reference', title: '技术参考团队', note: '仅供设计对照或复现实验，可包含海外团队。' },
] as const
const empty = computed(() => sections.every(s => !props.report.groups[s.key].length))
const search = computed(() => props.report.search)
const local = computed(() => props.report.retrieval)
const traced = computed(() => Object.entries(search.value?.channels ?? {})
  .filter(([label]) => label !== '任务检索').reduce((total, [, count]) => total + count, 0))
const channelSummary = computed(() => Object.entries(search.value?.channels ?? {})
  .map(([label, count]) => label + ' ' + count + ' 篇').join('，'))
const affiliations = computed(() => {
  const domestic = [...props.report.groups.priority, ...props.report.groups.potential]
  const shared = new Map<string, string>()
  for (const team of domestic) {
    const subject = findSubject(team.id)
    const unit = subject?.affiliation?.split(' · ')[0]
    const parent = domestic.find(t => t.id !== team.id && (t.id === subject?.parentId || t.name === unit))
    if (parent) shared.set(team.id, parent.name)
  }
  return shared
})
const gaps = computed(() => props.report.uncovered.map(label => ({
  label, experiment: props.report.groups.reference.flatMap(t => t.links).find(l => l.label === label)?.use,
  note: props.report.limitations?.[label],
  lead: local.value?.leads.find(l => l.label === label && l.term && l.url),
})))
function readable(text: string) {
  return text.replace(/失败锚点/g, '故障位置').replace(/([\u4e00-\u9fff])([A-Za-z0-9])/g, '$1 $2')
    .replace(/([A-Za-z0-9])([\u4e00-\u9fff])/g, '$1 $2')
}
</script>

<template>
  <div class="min-w-0 text-sm leading-6 [overflow-wrap:anywhere]">
    <p v-if="empty" class="py-3">
      {{ report.screened ? '在已核对的公开成果里，暂时找不到能对应具体实验的队伍。' : '库中还没有可用于匹配的队伍公开成果。' }}
      可以补充论文、实测报告或可复现的工具。
    </p>
    <template v-else>
      <section v-for="section in sections" :key="section.key" class="border-t border-stone-200 py-4 dark:border-stone-700">
        <header class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h4 class="font-serif text-lg font-bold">
            {{ section.title }}<span v-if="report.groups[section.key].length" class="ml-2 font-sans text-sm font-normal text-stone-500">{{ report.groups[section.key].length }} 项建议</span>
          </h4>
          <p v-if="report.groups[section.key].length" class="text-stone-600 dark:text-stone-400">{{ section.key === 'potential' ? potentialNote : section.note }}</p>
          <p v-else class="text-stone-600 dark:text-stone-400">{{ section.key === 'priority'
            ? '现有公开成果不足以确认国内队伍已做过这项核心工作。' : section.key === 'potential'
            ? '暂未找到其他能分担具体环节的国内队伍。' : '暂无可直接借鉴的对照成果。' }}</p>
        </header>
        <div class="divide-y divide-stone-100 dark:divide-stone-800">
          <details v-for="team in report.groups[section.key]" :key="team.id" class="fit-row group">
            <summary class="relative grid cursor-pointer list-none gap-x-6 gap-y-1 py-3 pr-6 md:grid-cols-[minmax(12rem,32%)_1fr]">
              <span class="font-semibold group-hover:text-accent">{{ team.name }}
                <span v-if="owners.includes(team.id)" class="ml-1 text-xs font-normal text-teal-700 dark:text-teal-300">已选定</span>
                <span v-if="affiliations.has(team.id)" class="mt-1 block text-xs font-normal leading-5 text-stone-600 dark:text-stone-400">关联机构 · {{ affiliations.get(team.id) }}</span>
              </span>
              <span>
                <span class="block font-medium">{{ readable(team.role) }}</span>
                <span class="mt-1 block text-stone-600 dark:text-stone-400">{{ readable(team.why) }}</span>
              </span>
              <span aria-hidden="true" class="absolute right-1 top-3 text-xl leading-5 text-stone-500 transition-transform group-open:rotate-90">›</span>
            </summary>
            <div class="mb-4 space-y-3 rounded-md bg-stone-50 p-4 dark:bg-stone-800">
              <div v-for="item in team.links" :key="item.indicator">
                <h5 class="font-semibold">{{ item.label }}</h5>
                <p class="mt-0.5">{{ readable(item.use) }}</p>
              </div>
              <p class="border-l-2 border-teal-600 pl-3"><strong>先核实</strong>　{{ readable(team.check).replace(/^(?:先|首先|需先)?核实(?:一下)?[\s，：]*/, '') }}</p>
              <div class="border-t border-stone-200 pt-3 dark:border-stone-700">
                <p class="text-xs text-stone-600 dark:text-stone-400">
                  {{ team.source.origin ? '建项引用的成果' : search?.works?.some(w => w.url === team.source.url) ? '联网核实的论文' : '公开成果' }} · {{ team.source.grade }} 级 · {{ team.source.date }}
                </p>
                <a class="mt-1 inline-block text-accent hover:underline" :href="safeExternalUrl(team.source.url)"
                  target="_blank" rel="noopener noreferrer">{{ team.source.title }} ↗</a>
                <p v-for="fact in team.facts" :key="fact.text" class="mt-1 text-xs leading-5 text-stone-600 dark:text-stone-300">
                  {{ fact.kind === 'record' ? '成果记录' : fact.kind === 'experiment' ? '实验记录' : '原文摘录' }}　{{ fact.text }}
                </p>
                <p v-for="work in team.background" :key="work.url + work.title" class="mt-2 text-xs leading-5">
                  {{ work.kind === 'record' ? '同一队伍的其他成果' : work.kind === 'authorProject' ? '同篇署名人 ' + work.name + ' 的项目' : '队伍项目' }}
                  <span v-if="work.role"> · {{ work.role }}</span>　
                  <a class="underline" :href="safeExternalUrl(work.url)" target="_blank" rel="noopener noreferrer">{{ work.title }} ↗</a>
                </p>
                <button type="button" class="mt-2 text-accent hover:underline" @click="openSubject(team.id)">查看队伍能力卡</button>
              </div>
            </div>
          </details>
        </div>
      </section>
      <section v-if="gaps.length" class="mb-5 space-y-2 border-l-2 border-amber-600 pl-3">
        <h4 class="font-semibold">还缺国内验证依据</h4>
        <div v-for="gap in gaps" :key="gap.label">
          <p>{{ gap.label }}</p>
          <p v-if="gap.experiment" class="text-stone-600 dark:text-stone-400">建议补测　{{ readable(gap.experiment) }}</p>
          <p v-else-if="gap.note" class="text-stone-600 dark:text-stone-400">{{ gap.note }}</p>
          <p v-if="gap.lead?.url" class="text-stone-600 dark:text-stone-400">
            <a class="underline underline-offset-2" :href="safeExternalUrl(gap.lead.url)" :title="gap.lead.title"
              target="_blank" rel="noopener noreferrer">{{ gap.lead.name }}署名的论文 ↗</a>
            提到 {{ gap.lead.term }}，还需核实能否用于这项测量。
          </p>
        </div>
      </section>
    </template>
    <p v-if="search?.warning" class="mb-2 text-xs leading-5 text-amber-800 dark:text-amber-300">{{ search.warning }}</p>
    <details class="text-xs leading-5 text-stone-600 dark:text-stone-400">
      <summary class="cursor-pointer py-1">
        检索与用量
        <template v-if="local?.leads.length"> · {{ local.leads.length }} 条补充线索</template>
        <template v-if="search?.searchedAt"> · 联网核实 {{ search.verified ?? 0 }} 篇，新增 {{ search.groupsAdded ?? 0 }} 个论文作者组</template>
        <template v-if="report.screened"> · 精读 {{ report.reviewed }} 项成果</template>
      </summary>
      <div class="mt-2 space-y-2 border-l-2 border-stone-200 pl-3 dark:border-stone-700">
        <template v-if="local">
          <div v-if="local.leads.length" class="mb-3 space-y-2">
            <p class="font-medium text-stone-800 dark:text-stone-200">可进一步核实的人员与项目</p>
            <p>以下线索来自已核对的公开材料。论文署名和项目分工只能说明研究经历，不计入已覆盖的任务指标。</p>
            <div v-for="lead in local.leads" :key="lead.id">
              <button class="font-semibold hover:underline" type="button" @click="openSubject(lead.id)">{{ lead.name }}</button>
              <span v-if="lead.term"> · 涉及 {{ lead.term }}</span>
              <p v-if="lead.project">
                {{ lead.project.role }}　<a class="underline underline-offset-2" :href="safeExternalUrl(lead.project.url)"
                  target="_blank" rel="noopener noreferrer">{{ lead.project.title }} ↗</a>
                <span v-if="lead.project.period"> · {{ lead.project.period }}</span>
                <span v-if="lead.project.grantId"> · {{ lead.project.grantId }}</span>
              </p>
              <p v-if="lead.url">署名成果　<a class="underline underline-offset-2" :href="safeExternalUrl(lead.url)"
                target="_blank" rel="noopener noreferrer">{{ lead.title }} ↗</a></p>
            </div>
          </div>
          <p v-if="local.paper">尚未关联队伍的相关论文　<a class="underline underline-offset-2"
            :href="safeExternalUrl(local.paper.url)" target="_blank" rel="noopener noreferrer">{{ local.paper.title }} ↗</a></p>
          <p>本地检索覆盖 {{ local.papers.toLocaleString() }} 篇论文、{{ local.people }} 位有公开成果的人员、{{ local.institutions }} 个机构及院系、{{ local.projects }} 条项目记录。合并重复材料后共 {{ local.documents.toLocaleString() }} 份。</p>
          <p>先按关键词<template v-if="local.embedding">和语义向量</template>检索<template v-if="local.reranked">，再用本地模型复核 {{ local.reranked }} 份材料的相关性</template>。本地检索不消耗 API 额度。</p>
          <p v-if="local.documents && (!local.embedding || !local.reranked)" class="text-amber-800 dark:text-amber-300">
            本次未使用{{ !local.embedding && !local.reranked ? '本地向量和重排序模型' : !local.embedding ? '本地向量模型' : '本地重排序模型' }}。
          </p>
        </template>
        <template v-if="search?.searchedAt">
          <p>{{ search.searchedAt.slice(0, 10) }} 检索 {{ search.queries?.join('、') }}。共找到 {{ search.found }} 篇，按相关性核对 {{ search.checked }} 篇的 DOI、题名、出版年、作者和单位。</p>
          <p v-if="traced">{{ channelSummary }}。按首次找到的渠道计数，同一 DOI 只算一次。</p>
          <p v-for="(count, reason) in search.excluded" :key="reason">{{ count }} 篇{{ reason }}，未入库。</p>
          <p v-if="search.verified">新增 {{ search.papersAdded }} 篇论文，补充 {{ search.works?.filter(w => w.updated).length }} 篇已有记录。作者组仅表示发表时共同署名，当前人员和分工仍需核实。</p>
          <ul v-if="search.works?.length" class="space-y-1">
            <li v-for="work in search.works" :key="work.url">
              <a class="underline underline-offset-2" :href="safeExternalUrl(work.url)" target="_blank" rel="noopener noreferrer">{{ work.name || work.title }} ↗</a>
              <span> · {{ work.linkedPreprint ? '已合并预印本' : work.via }}</span>
            </li>
          </ul>
          <p>OpenAlex 请求 {{ search.requests?.openalex ?? 0 }} 次，Crossref 请求 {{ search.requests?.crossref ?? 0 }} 次。
            <template v-if="search.quotaUsd">OpenAlex 配额用量折合 {{ search.quotaUsd }} 美元，免费额度内无需付费。</template>
            <template v-if="search.expires">相同任务在 {{ search.expires.slice(0, 10) }} {{ search.expires.slice(11, 16) }} 前复用这次检索。</template>
          </p>
        </template>
        <p v-if="report.screened">从 {{ report.teams }} 个团队和机构的 {{ report.available }} 项公开成果中选出 {{ report.screened }} 项交给模型，精读 {{ report.reviewed }} 项。</p>
        <p v-if="report.usage.rechecked !== undefined">国内候选按两种顺序分别核对。{{ report.usage.rechecked
          ? '另有 ' + report.usage.rechecked + ' 项判断有分歧，已单独复核。' : '两轮判断一致。' }}同一能力和指标至少两次吻合才拟定分工。</p>
        <p v-if="report.model">{{ report.created.slice(0, 10) }} 生成 · {{ report.model }}
          <template v-if="report.usage.calls"> · 调用 {{ report.usage.calls }} 次</template>
          <template v-if="report.usage.total_tokens"> · 合计 {{ report.usage.total_tokens.toLocaleString() }} 个 token</template>。复用已有建议不会再次调用模型。</p>
      </div>
    </details>
  </div>
</template>

<style scoped>
.fit-row summary::-webkit-details-marker { display: none; }
</style>
