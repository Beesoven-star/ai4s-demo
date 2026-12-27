<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { type Comparison, type TeamReport, decisionFocus, decisionOverview, decisionState as state, gradeLabel, teamContributions } from '../ic-judgment'
import { openSubject } from '../research-subjects'
import { safeExternalUrl } from '../api/discovery'
import JudgmentSources from './JudgmentSources.vue'
import WorkAttribution from './WorkAttribution.vue'

const props = defineProps<{ data: Comparison; compact?: boolean; report?: TeamReport }>()
const route = useRoute()
const selected = ref('')
const items = computed(() => props.data.decisions ?? [])
const peers = computed(() => props.data.peers.filter(t => t.scope !== 'person'))
const withIndicators = computed(() => peers.value.filter(team =>
  Object.values(team.matrix).some(cells => cells.some(cell => ['A','B'].includes(cell.evidence.grade || '')))).length)
const personal = computed(() => props.data.peers.length - peers.value.length)
const current = computed(() => decisionFocus(props.data, selected.value))
const overview = computed(() => decisionOverview(items.value))
const support = computed(() => current.value?.offers ?? [])
const possibleTeams = computed(() => [...props.report?.groups.priority ?? [], ...props.report?.groups.potential ?? []])
function proposedFor(id?: string) {
  return possibleTeams.value.flatMap(team => {
    const works = teamContributions(team).filter(w => w.links.some(link => link.indicator === id))
    const primary = works.find(w => w.group === 'priority' && w.links.some(l => l.indicator === id && !l.gap)) ?? works[0]
    return primary ? [{ ...primary, role: [...new Set(works.map(work => work.role))].join('、') }] : []
  })
}
const proposals = computed(() => proposedFor(current.value?.id))
function statusFor(item: NonNullable<Comparison['decisions']>[number]) {
  if (item.owners.length || item.offers.length) return state(item).label
  const count = proposedFor(item.id).length
  return count ? count + ' 支待核实' : '暂无对照依据'
}
const showMore = ref(false)
watch([() => props.data.task.id, () => route.query.indicator], ([, key]) => {
  selected.value = typeof key === 'string' ? key : ''
}, { immediate: true })
watch(current, () => { showMore.value = false })
</script>

<template>
  <section v-if="current" class="min-w-0 space-y-3 text-sm leading-6" aria-label="逐项判断与成果依据">
    <div v-if="!compact" class="space-y-1">
      <p class="text-stone-600 dark:text-stone-400">
        {{ withIndicators }} 支队伍有指标线索<span v-if="personal">，另有 {{ personal }} 位相关人员</span>。公开依据 {{ data.coverage }} 条，核对至 {{ data.reviewedOn }}。
      </p>
      <div v-for="team in data.owners" :key="team.id">
        <button type="button" class="text-left font-medium text-accent hover:underline" @click="openSubject(team.id)">{{ team.name }}</button>
        <template v-if="team.publicLevel"> · 公开成果处于第 {{ team.publicLevel }} 级 {{ data.stages[team.publicLevel] }}
          <a v-if="team.publicStageEvidence?.[0]" :href="safeExternalUrl(team.publicStageEvidence[0].url)"
            target="_blank" rel="noopener noreferrer" class="ml-1 text-accent hover:underline">阶段依据 ↗</a>
        </template>
        <span v-else> · 未见公开阶段依据</span>
        <span v-if="team.internalLevel"> · 内部材料为第 {{ team.internalLevel }} 级 {{ data.stages[team.internalLevel] }}</span>
        <details v-if="team.publicLevel" class="text-stone-600 dark:text-stone-400">
          <summary class="cursor-pointer">公开成果同级或更高的有 {{ peers.filter(t => t.level >= (team.publicLevel || 0)).length }} 支，查看队伍和依据</summary>
          <div v-for="peer in peers.filter(t => t.level >= (team.publicLevel || 0))" :key="peer.id" class="ml-3 flex flex-wrap items-baseline gap-x-2">
            <button class="text-left text-accent hover:underline" type="button" @click="openSubject(peer.id)">{{ peer.name }}</button>
            <span>第 {{ peer.level }} 级 {{ data.stages[peer.level] }}</span>
            <a v-if="peer.stageEvidence[0]" :href="safeExternalUrl(peer.stageEvidence[0].url)" target="_blank" rel="noopener noreferrer"
              class="text-accent hover:underline">依据 ↗</a>
          </div>
        </details>
      </div>
    </div>
    <div class="grid overflow-hidden rounded-md border border-stone-200 dark:border-stone-700"
      :class="compact ? '' : 'md:grid-cols-[minmax(14rem,34%)_1fr]'">
      <div v-if="!compact" class="divide-y divide-stone-200 bg-stone-50 dark:divide-stone-700 dark:bg-stone-900" role="group" aria-label="选择任务指标">
        <button v-for="(item, i) in items" :key="item.id" type="button" :aria-pressed="current.id === item.id"
          class="block w-full border-l-[3px] px-3 py-2.5 text-left hover:bg-stone-100 dark:hover:bg-stone-800"
          :class="current.id === item.id ? 'border-l-orange-600 bg-orange-50 dark:bg-orange-950/30' : 'border-l-transparent'"
          @click="selected = item.id">
          <span class="block text-xs" :class="['gap','conflict'].includes(state(item).key) ? 'font-semibold text-red-700 dark:text-red-300' : 'text-stone-600 dark:text-stone-300'">
            指标 {{ i+1 }} · {{ statusFor(item) }}
          </span>
          <span class="mt-1 block font-medium leading-5">{{ item.label }}</span>
        </button>
      </div>
      <div class="min-w-0 space-y-2 bg-white p-4 dark:bg-stone-950" aria-live="polite">
        <p v-if="compact" class="text-xs font-medium text-stone-600 dark:text-stone-300">已有任务 · {{ data.task.title }}</p>
        <p v-if="compact && data.owners.length === 1">{{ overview }}。</p>
        <h4 class="font-bold"><template v-if="compact">{{ current.action }} · </template>{{ current.label }}</h4>
        <p v-if="compact && current.question">{{ current.question }}</p>
        <p v-if="current.conditions && Object.keys(current.conditions).length" class="text-xs leading-5 text-stone-600 dark:text-stone-300">
          <strong>{{ data.task.protocolScope ? '沿用同一任务定义的测试条件' : '要求的测试条件' }}</strong>
          {{ Object.values(current.conditions).join(' · ') }}
        </p>
        <div v-for="owner in current.owners" :key="owner.id">
          <button type="button" class="text-left text-accent hover:underline" @click="openSubject(owner.id)">{{ owner.name }}</button>
          <strong class="ml-2">{{ owner.label }}</strong>
          <template v-if="owner.internal"> · 内部材料记为「{{ owner.internal }}」</template>
          <template v-for="cell in [...owner.basis, ...owner.reports]" :key="cell.evidence.url + cell.status">
            <p v-if="!compact">{{ cell.value }}</p>
            <JudgmentSources :sources="[cell.evidence]" />
          </template>
        </div>
        <p v-if="current.owners.some(o => o.conflict)" class="text-amber-800 dark:text-amber-300">现有记录有分歧，暂时无法判断是否达标。</p>
        <p v-else-if="current.owners.some(o => o.state === 'missing')" class="text-sm text-stone-600 dark:text-stone-300">暂未找到承担队伍在这一项上的公开依据。</p>
        <p v-if="!current.owners.length && !support.length && proposals.length" class="text-stone-600 dark:text-stone-300">
          有相关队伍线索，尚缺可逐项对照的成果。
        </p>
        <div v-for="offer in support.slice(0, showMore ? undefined : compact ? 1 : 2)" :key="offer.id" class="border-t border-stone-100 pt-2 dark:border-stone-800">
          <button type="button" class="text-left font-medium text-accent hover:underline" @click="openSubject(offer.id)">{{ offer.name }}</button>
          <span class="ml-1 text-xs text-stone-600 dark:text-stone-400">{{ offer.partnerName ? '与' + offer.partnerName + '已合作' : data.relations[offer.relation] || '关系待核实' }}{{ offer.limited ? ' · 仅供参考' : '' }}</span>
          <p v-if="offer.excerpt && !compact" class="break-words">{{ offer.excerpt }}</p>
          <p>{{ offer.hint }}</p>
          <WorkAttribution v-if="offer.attribution && !compact" :proof="offer.attribution" :subject="offer.name" />
          <p v-if="!compact" class="text-xs leading-5 text-stone-600 dark:text-stone-400">{{ offer.action }} · {{ gradeLabel(offer.source.grade) }}</p>
          <a :href="safeExternalUrl(offer.source.url)" target="_blank" rel="noopener noreferrer" class="break-words text-accent hover:underline">{{ offer.source.title }} ↗</a>
        </div>
        <p v-if="proposals.length"><strong>建议分工</strong>　{{ proposals.map(team => team.name + '（' + team.role + '）').join('、') }}。</p>
        <p v-if="!support.length && !proposals.length">{{ current.owners.length ? '暂无其他队伍的可比成果。' : '本库暂未找到能对应这项指标的队伍成果。' }}</p>
        <div v-if="!compact && !support.some(o => !o.limited) && current.contacts?.length" class="space-y-1 text-sm">
          <p class="font-semibold">可向论文作者核实分工与测试条件</p>
          <p v-for="person in current.contacts" :key="person.id">
            {{ person.name }} ·
            <a :href="safeExternalUrl(person.unit.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ person.unit.name }} ↗</a>
            　<a :href="safeExternalUrl(person.source.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ person.source.title }} ↗</a>
          </p>
        </div>
        <button v-if="support.length > (compact ? 1 : 2)" type="button" class="text-accent hover:underline" @click="showMore = !showMore">{{ showMore ? '收起' : '查看全部 ' + support.length + ' 支参考队伍' }}</button>
        <RouterLink v-if="compact" class="inline-block pt-1 text-accent hover:underline"
          :to="{name:'task-matching', params:{taskId:data.task.id},query:{indicator:current.id}, hash:'#peer-comparison'}">查看全部 {{ items.length }} 项对照</RouterLink>
      </div>
    </div>
  </section>
</template>
