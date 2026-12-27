<script setup lang="ts">
import { computed } from 'vue'
import { teamContributions, type TeamReport, type TeamSuggestion, type SupportType } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'
import { findSubject, openSubject } from '../research-subjects'
import WorkAttribution from './WorkAttribution.vue'

const props = defineProps<{ report: TeamReport; owners: string[]
  comparable?: (teamId: string, indicator: string, url: string) => boolean }>()
const potentialNote = computed(() => {
  const targets = new Set(props.report.groups.potential.flatMap(t => t.links.map(l => l.label)))
  if (targets.size === 1) return '可协助核对「' + [...targets][0] + '」，能否迁移到当前条件还需确认。'
  return '先核对实际分工，再验证工具或方法能否迁移。'
})
const sections = [
  { key: 'priority', title: '优先攻关队伍', note: '有直接相关的国内成果，可先核实承担条件。' },
  { key: 'potential', title: '潜在攻关队伍', note: '' },
  { key: 'reference', title: '技术参考团队', note: '仅供设计对照或复现实验，可包含海外团队。' },
] as const
const evidenceLabels: Record<SupportType, string> = {
  direct: '有对应分工依据', observation: '可协助观测或诊断，待核实', environment: '可协助搭建基线或实验环境，待核实',
  byline: '仅核实署名，分工待确认', unconfirmed: '同项实验待核实', reference: '技术参考',
}
const empty = computed(() => sections.every(s => !props.report.groups[s.key].length))
const directCount = computed(() => props.report.coverage?.filter(i => i.direct.length).length ?? 0)
const search = computed(() => props.report.search)
const local = computed(() => props.report.retrieval)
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
  label, scope: props.report.coverage?.find(row => row.label === label),
  experiment: props.report.groups.reference.flatMap(t => t.links).find(l => l.label === label)?.use,
  note: props.report.limitations?.[label],
  lead: local.value?.leads.find(l => l.label === label && l.term && l.url),
})))
function readable(text: string) {
  return text.replace(/失败锚点/g, '故障位置').replace(/([\u4e00-\u9fff])([A-Za-z0-9])/g, '$1 $2')
    .replace(/([A-Za-z0-9])([\u4e00-\u9fff])/g, '$1 $2')
}
function linkedCount(team: TeamSuggestion) {
  return new Set(team.links.map(item => item.indicator)).size
}
</script>

<template>
  <div class="min-w-0 text-sm leading-6 [overflow-wrap:anywhere]">
    <section v-if="report.portfolio?.length && directCount > 1" aria-label="建议先核实的队伍组合"
      class="mb-3 rounded-md border border-teal-700/25 px-4 py-3 dark:border-teal-400/40">
      <header class="flex flex-wrap items-baseline gap-x-3">
        <h4 class="font-semibold">建议先核实的队伍组合</h4>
        <span class="text-teal-800 dark:text-teal-300">{{ report.portfolio.length }} 支队伍 · {{ directCount }} 项有分工依据</span>
      </header>
      <p class="mb-2 text-xs leading-5 text-stone-600 dark:text-stone-400">
        同项优先采用未发现读数超限的原始记录，再选出覆盖这些指标所需的最少队伍。实际承接与达标情况仍需核实。
      </p>
      <div v-for="team in report.portfolio" :key="team.id"
        class="grid gap-x-4 gap-y-1 border-t border-teal-800/15 py-2 last:pb-0 md:grid-cols-[minmax(0,30%)_1fr] dark:border-teal-300/20">
        <strong>{{ team.name }}</strong>
        <div class="min-w-0 space-y-2">
          <div v-for="step in team.steps" :key="step.indicator">
            <a class="mr-2 text-accent hover:underline" :href="safeExternalUrl(step.source.url)" target="_blank"
              rel="noopener noreferrer" :title="step.source.title">{{ step.label }} ↗</a>
            <span>{{ readable(step.role) }}</span>
            <p v-for="note in step.cautions" :key="note" class="text-xs leading-5 text-amber-800 dark:text-amber-300">{{ note }}</p>
          </div>
        </div>
      </div>
    </section>
    <details v-if="report.coverage?.length" class="mb-3 rounded-md bg-stone-50 px-4 py-3 dark:bg-stone-800">
      <summary class="cursor-pointer font-medium">
        按指标看分工　{{ directCount }} / {{ report.coverage.length }} 项有国内直接成果依据
      </summary>
      <p class="my-2 text-stone-600 dark:text-stone-400">直接依据说明队伍做过相关工作。是否达到本任务要求，仍需在相同条件下验证。</p>
      <div v-for="scope in report.coverage" :key="scope.indicator" class="border-t border-stone-200 py-2 dark:border-stone-700">
        <h5 class="font-semibold">{{ scope.label }}</h5>
        <p v-if="scope.direct.length">直接相关　{{ scope.direct.join('、') }}</p>
        <p v-if="scope.partial.length">待核实的队伍线索　{{ scope.partial.join('、') }}</p>
        <p v-if="!scope.direct.length" class="text-amber-800 dark:text-amber-300">{{ scope.reason || '尚缺同口径的直接成果。' }}</p>
        <details v-if="scope.sources?.length" class="mt-1">
          <summary class="w-fit cursor-pointer text-stone-600 hover:text-accent dark:text-stone-300">查看本项依据</summary>
          <div v-for="source in scope.sources" :key="source.name + source.url" class="my-2 border-l-2 border-stone-300 pl-3 dark:border-stone-600">
            <p>{{ source.name }}　<a :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ source.title || '原始出处' }} ↗</a></p>
            <p v-if="source.basisLabel" class="text-xs text-stone-600 dark:text-stone-400">
              {{ source.basisLabel }}<template v-if="source.supportType"> · {{ evidenceLabels[source.supportType] }}</template>
            </p>
            <p v-if="source.related?.length" class="text-stone-600 dark:text-stone-400">相关表述　{{ source.related.join('、') }}　仍需核实是否同口径</p>
            <blockquote v-for="quote in source.quotes" :key="quote" class="mt-1 text-stone-700 dark:text-stone-300">{{ quote }}</blockquote>
            <p v-for="note in source.cautions" :key="note" class="mt-1 text-amber-800 dark:text-amber-300">{{ note }}</p>
            <p v-if="source.reason && source.reason !== scope.reason" class="text-amber-800 dark:text-amber-300">{{ source.reason }}</p>
          </div>
        </details>
      </div>
    </details>
    <p v-if="empty" class="py-3">
      {{ report.screened ? '在已核对的公开成果里，暂时找不到能对应具体实验的队伍。' : '库中还没有可用于匹配的队伍公开成果。' }}
    </p>
    <template v-else>
      <section v-for="section in sections" :key="section.key" class="border-t border-stone-200 py-4 dark:border-stone-700">
        <header class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h4 class="font-serif text-lg font-bold">
            {{ section.title }}<span v-if="report.groups[section.key].length" class="ml-2 font-sans text-sm font-normal text-stone-500">{{ report.groups[section.key].length }} 支队伍</span>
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
                <span v-if="team.contributions?.length" class="mt-1 block text-xs font-normal text-teal-700 dark:text-teal-300">
                  {{ team.contributions.length }} 项成果 · 关联 {{ linkedCount(team) }} 项指标
                </span>
                <span v-if="affiliations.has(team.id)" class="mt-1 block text-xs font-normal leading-5 text-stone-600 dark:text-stone-400">关联机构 · {{ affiliations.get(team.id) }}</span>
              </span>
              <span v-if="team.contributions?.length" class="space-y-1">
                <span v-for="part in team.contributions" :key="part.source.url" class="block">
                  <span class="font-medium">{{ readable(part.role) }}</span>
                  <span v-if="part.group === 'potential'" class="ml-2 text-xs text-amber-800 dark:text-amber-300">待核实</span>
                </span>
              </span>
              <span v-else>
                <span class="block font-medium">{{ readable(team.role) }}</span>
                <span class="mt-1 block text-stone-600 dark:text-stone-400">{{ readable(team.why) }}</span>
              </span>
              <span aria-hidden="true" class="absolute right-1 top-3 text-xl leading-5 text-stone-500 transition-transform group-open:rotate-90">›</span>
            </summary>
            <div v-for="(part, index) in teamContributions(team)" :key="part.source.url"
              class="mb-3 space-y-3 rounded-md bg-stone-50 p-4 dark:bg-stone-800">
              <div v-if="team.contributions?.length" class="space-y-1">
                <div class="text-xs font-medium text-teal-700 dark:text-teal-300">
                  成果 {{ index + 1 }} · {{ part.group === 'priority' ? '有直接依据' : part.group === 'reference' ? '技术参考' : '协助环节待核实' }}
                </div>
                <p class="font-medium">{{ readable(part.role) }}</p>
                <p class="text-stone-600 dark:text-stone-400">{{ readable(part.why) }}</p>
              </div>
              <div v-for="item in part.links" :key="item.indicator">
                <h5 class="font-semibold">{{ item.label }}
                  <span v-if="item.supportType && item.supportType !== 'direct' && item.supportType !== 'reference'"
                    class="ml-2 text-xs font-normal text-amber-800 dark:text-amber-300">{{ evidenceLabels[item.supportType] }}</span>
                </h5>
                <p class="mt-0.5">{{ section.key === 'reference' ? '可借鉴' : '拟分工' }}　{{ readable(item.use) }}</p>
                <p v-if="part.group !== 'reference' && comparable && !comparable(team.id, item.indicator, part.source.url)"
                  class="text-xs text-stone-600 dark:text-stone-400">这项分工尚缺对应成果依据</p>
                <p v-if="item.gap" class="mt-1 text-amber-800 dark:text-amber-300">{{ item.gap }}</p>
                <p v-for="note in item.cautions" :key="note" class="mt-1 text-amber-800 dark:text-amber-300">{{ note }}</p>
              </div>
              <p class="border-l-2 border-teal-600 pl-3"><strong>先核实</strong>　{{ readable(part.check).replace(/^(?:先|首先|需先)?核实(?:一下)?[\s，：]*/, '') }}</p>
              <div class="border-t border-stone-200 pt-3 dark:border-stone-700">
                <WorkAttribution v-if="part.attribution" :proof="part.attribution" :subject="team.name" />
                <p class="text-xs text-stone-600 dark:text-stone-400">
                  {{ part.source.origin ? '建项引用的成果' : search?.works?.some(w => w.url === part.source.url) ? '联网核实的论文' : '公开成果' }} · {{ part.source.grade }} 级 · {{ part.source.date }}
                </p>
                <a class="mt-1 inline-block text-accent hover:underline" :href="safeExternalUrl(part.source.url)"
                  target="_blank" rel="noopener noreferrer">{{ part.source.title }} ↗</a>
                <p v-for="fact in part.facts" :key="fact.text" class="mt-1 text-xs leading-5 text-stone-600 dark:text-stone-300">
                  {{ ({ record: '成果记录', experiment: '实验记录', excerpt: '原文摘录', condition: '实验条件', summary: '成果摘要' })[fact.kind] }}　{{ fact.text }}
                </p>
                <p v-for="work in part.background" :key="work.url + work.title" class="mt-2 text-xs leading-5">
                  {{ work.kind === 'record' ? '同一队伍的其他成果' : work.kind === 'authorProject' ? '同篇署名人 ' + work.name + ' 的项目' : '队伍项目' }}
                  <span v-if="work.role"> · {{ work.role }}</span>　
                  <a class="underline" :href="safeExternalUrl(work.url)" target="_blank" rel="noopener noreferrer">{{ work.title }} ↗</a>
                </p>
              </div>
            </div>
            <div class="mb-3 flex flex-wrap gap-x-4 gap-y-1">
              <button type="button" class="text-accent hover:underline" @click="openSubject(team.id)">查看队伍能力卡</button>
            </div>
          </details>
        </div>
      </section>
    </template>
      <section v-if="gaps.length" class="mb-5 space-y-3 border-l-2 border-amber-600 pl-3">
        <h4 class="font-semibold">还缺国内直接验证依据</h4>
        <div v-for="gap in gaps" :key="gap.label">
          <p>{{ gap.label }}</p>
          <p v-if="gap.scope?.reason" class="text-stone-600 dark:text-stone-400">{{ gap.scope.reason }}</p>
          <p v-else-if="gap.scope?.partial.length" class="text-stone-600 dark:text-stone-400">目前只有部分环节可借鉴，需补充完整对照。</p>
          <p v-if="gap.experiment" class="text-stone-600 dark:text-stone-400">建议补测　{{ readable(gap.experiment) }}</p>
          <p v-else-if="gap.note" class="text-stone-600 dark:text-stone-400">{{ gap.note }}</p>
          <p v-if="gap.lead?.url" class="text-stone-600 dark:text-stone-400">
            <a class="underline underline-offset-2" :href="safeExternalUrl(gap.lead.url)" :title="gap.lead.title"
              target="_blank" rel="noopener noreferrer">{{ gap.lead.name }}署名的论文 ↗</a>
            提到 {{ gap.lead.term }}，还需核实能否用于这项测量。
          </p>
        </div>
      </section>
    <p v-if="search?.warning" class="mb-2 text-xs leading-5 text-amber-800 dark:text-amber-300">{{ search.warning }}</p>
  </div>
</template>

<style scoped>
.fit-row summary::-webkit-details-marker { display: none; }
</style>
