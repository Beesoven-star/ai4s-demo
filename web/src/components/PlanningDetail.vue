<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { IS_STATIC } from '../static-mode'
import { safeExternalUrl } from '../api/discovery'
import { agenda, nextAction, type Board, type Proposal } from '../planning'
import { usePlanningNav } from '../planning-nav'

const props = defineProps<{ row: Proposal; board: Board; due: boolean }>()
const { page } = usePlanningNav()
const hasTasks = computed(() => !IS_STATIC && !!props.row.tasks?.length)
const assigned = computed(() => props.row.tasks?.some(task => task.assigned))
const canDraft = computed(() => !IS_STATIC && ['verify','evidence'].includes(props.row.status))
const draftLabel = computed(() => props.row.status === 'verify' ? '拟定验证任务' : '拟定补证任务')
const conclusion = {
  evidence: '建议先补充证据', verify: '建议优先做小范围验证', watch: '建议持续观察',
  linked: '已转为任务', hold: '已暂缓新任务',
}
const primary = computed(() => {
  if (!IS_STATIC && (props.due || props.row.status === 'hold')) return 'review'
  if (hasTasks.value) return 'tasks'
  if (canDraft.value && props.row.status === 'verify') return 'task'
  return 'evidence'
})
const periods = computed(() => [
  { label: '近 ' + props.board.days + ' 天', value: props.row.current.events },
  { label: '前 ' + props.board.days + ' 天', value: props.row.previous.events },
])
const peak = computed(() => Math.max(...periods.value.map(period => period.value), 1))
const reviewActive = computed(() => assigned.value && props.row.status === 'verify')
const instruction = computed(() => {
  if (reviewActive.value) return agenda([props.row])[0]?.step || nextAction(props.row)
  if (props.row.status === 'watch') return '保留这个问题，有新的技术进展后再评估。'
  return nextAction(props.row)
})
const reason = computed(() => {
  const { row, board } = props
  const { events, media, technical, candidate } = row.current
  if (row.status === 'hold') return '已按本地记录暂缓启动新任务，已有工作不受影响。'
  if (row.status === 'linked') return '这个建议已转为任务。' + (assigned.value ? '已有队伍承担，可以结合进度复核原来的判断。' : '还需要确定承担队伍。')
  if (!events) return '近 ' + board.days + ' 天还没有找到符合条件的相关报道，暂时无法判断是否值得启动验证。'
  const summary = '近 ' + board.days + ' 天有 ' + events + ' 起相关事件，' + (media === 1 ? '报道都来自同一家媒体。' : '由 ' + media + ' 家媒体报道。')
  if (row.status === 'verify') return summary + '技术报道和论文中都找到了相关线索。'
  if (candidate && candidate.events < events) return summary + (candidate.events
    ? '排除商业消息后，剩下 ' + candidate.events + ' 起可供评估。' : '目前只有商业消息，还缺少技术依据。')
  if (media === 1) return '近 ' + board.days + ' 天的 ' + events + ' 起相关事件仅有一家媒体报道，还需独立来源印证。'
  if (!technical) return summary + '报道标题中未发现直接相关的技术进展。'
  if (!row.technicalPapers) return summary + '还没有找到题名与验证目标直接相关的论文。'
  return summary
})
const menu = ref<HTMLDetailsElement>()
function closeMenu() {
  if (menu.value) menu.value.open = false
}
function outside(e: Event) {
  if (!menu.value?.contains(e.target as Node)) closeMenu()
}
onMounted(() => {
  document.addEventListener('pointerdown', outside)
  document.addEventListener('focusin', outside)
})
onUnmounted(() => {
  document.removeEventListener('pointerdown', outside)
  document.removeEventListener('focusin', outside)
})
</script>

<template>
  <article>
    <header class="mb-6">
      <h2 class="plan-title">{{ row.focus }}</h2>
      <p class="plan-muted mt-2">{{ row.title }}</p>
    </header>

    <section class="plan-panel space-y-5 leading-6" aria-label="本期建议">
      <div class="grid items-center gap-5 md:grid-cols-[minmax(0,1fr)_32%]">
        <div>
          <h3 class="mb-2 font-serif text-xl font-bold leading-snug">
            {{ reviewActive ? '优先验证，先核对在研任务' : conclusion[row.status] }}
          </h3>
          <p>{{ reason }}</p>
        </div>
        <figure class="md:border-l md:border-stone-200 md:pl-6 dark:md:border-stone-700">
          <figcaption class="font-semibold">相关事件数</figcaption>
          <div v-for="(period, index) in periods" :key="period.label"
            class="mt-2 grid grid-cols-[3.5rem_minmax(1rem,1fr)_2.75rem] items-center gap-2 text-xs tabular-nums">
            {{ period.label }}
            <span aria-hidden="true" class="h-2 overflow-hidden rounded bg-stone-100 dark:bg-stone-800">
              <span class="block h-full rounded" :class="index ? 'bg-stone-400' : 'bg-teal-700 dark:bg-teal-500'" :style="{width: (period.value / peak) * 100 + '%'}" />
            </span>
            <span class="text-right">{{ period.value }} 起</span>
          </div>
        </figure>
      </div>
      <div class="border-l-2 border-accent pl-4">
        <h3 class="mb-1 font-semibold">下一步</h3>
        <p>{{ instruction }}</p>
        <p v-if="row.review?.revisit" class="mt-2 text-sm text-amber-800 dark:text-amber-300">{{ due ? '已到复查日' : '计划复查' }} · {{ row.review.revisit }}</p>
      </div>
      <div class="relative flex flex-wrap items-center gap-2 sm:gap-3">
        <RouterLink v-if="primary === 'review'" class="judgment-button" :to="page('review')">复查记录</RouterLink>
        <RouterLink v-else-if="primary === 'tasks'" class="judgment-button" :to="page('tasks')">{{ assigned ? '查看在研任务' : '查看已有任务' }}</RouterLink>
        <RouterLink v-else-if="primary === 'task'" class="judgment-button" :to="page('task')">{{ draftLabel }}</RouterLink>
        <RouterLink :class="primary === 'evidence' ? 'judgment-button' : 'plan-secondary'"
          :to="page('evidence')">查看依据</RouterLink>
        <RouterLink v-if="canDraft && primary === 'evidence'" class="plan-secondary" :to="page('task')">{{ draftLabel }}</RouterLink>
        <details ref="menu" class="ml-auto text-sm" @keydown.esc="closeMenu(); menu?.querySelector('summary')?.focus()">
          <summary class="plan-muted flex min-h-10 list-none items-center gap-1 px-1 hover:underline">
            <span>更多<span class="hidden sm:inline">操作</span></span>
            <svg viewBox="0 0 16 16" class="h-4 w-4" fill="none" stroke="currentColor" aria-hidden="true"><path d="m3 6 5 5 5-5"/></svg>
          </summary>
          <div class="actions absolute right-0 top-full z-10 mt-1 w-44 rounded-lg border border-stone-200 bg-white p-1 shadow-lg dark:border-stone-600 dark:bg-stone-800">
            <RouterLink v-if="canDraft && (hasTasks || due)" :to="page('task')">{{ draftLabel }}</RouterLink>
            <RouterLink v-if="hasTasks && (due || row.status === 'hold')" :to="page('tasks')">查看已有任务</RouterLink>
            <RouterLink v-if="!IS_STATIC && !due && row.status !== 'hold'" :to="page('review')">{{ row.review?.version ? '修改研判记录' : '记录需求或暂缓' }}</RouterLink>
            <RouterLink v-if="!IS_STATIC" :to="{name:'visit-screening', query:{ topic:row.topic, question:row.title }}">筛选调研对象</RouterLink>
            <RouterLink :to="page('brief')">导出方案</RouterLink>
          </div>
        </details>
      </div>
    </section>

    <section v-if="row.review?.version" class="mt-7 space-y-2">
      <h3 class="font-semibold">本地记录 <span class="plan-muted ml-2 font-normal">{{ row.review.updated }}</span></h3>
      <p v-if="row.review.demand">实际需求　{{ row.review.demand }}</p>
      <p v-if="row.review.constraint">限制或反证　{{ row.review.constraint }}</p>
      <p v-if="row.review.reference">依据　
        <a v-if="safeExternalUrl(row.review.reference)" class="plan-link" :href="safeExternalUrl(row.review.reference)" target="_blank" rel="noreferrer">{{ row.review.reference }}</a>
        <span v-else>{{ row.review.reference }}</span>
      </p>
    </section>

    <section class="mt-6">
      <h3 class="font-serif text-xl font-bold">为什么关注这个问题</h3>
      <p class="mt-2 leading-7">{{ row.rationale }}</p>
      <details class="mt-5 border-t border-stone-200 pt-4 dark:border-stone-700">
        <summary class="plan-link w-fit py-1">{{ row.status === 'verify' ? '查看验证方案' : '条件具备后如何验证' }}</summary>
        <div class="mt-3 space-y-3 leading-7">
          <p><strong>准备条件　</strong>{{ row.needs }}。</p>
          <p v-if="row.status !== 'verify' || reviewActive">{{ row.route }}</p>
          <ol class="list-decimal space-y-1 pl-5"><li v-for="c in row.criteria" :key="c">{{ c }}</li></ol>
          <p><strong>何时暂停　</strong>{{ row.stop }}</p>
        </div>
      </details>
    </section>
  </article>
</template>

<style scoped>
.actions a { @apply block rounded-md px-3 py-2.5 leading-5 hover:bg-stone-100 dark:hover:bg-stone-700; }
</style>
