<script setup lang="ts">
import { computed, ref } from 'vue'
import type { RouteLocationRaw } from 'vue-router'
import { safeExternalUrl } from '../api/discovery'
import { citedPassage, exportInsight, relationship, stage, type Feasibility, type Insight, type Insights } from '../planning-insights'
import PlanningFeasibility from './PlanningFeasibility.vue'
import { IS_STATIC } from '../static-mode'
import ProposalExperiment from './ProposalExperiment.vue'

const props = defineProps<{ board: Insights; row: Insight; taskLink: RouteLocationRaw }>()
defineEmits<{ reviewed: [value: Feasibility] }>()
const review = computed(() => props.board.feasibility?.[props.row.id])
const editing = ref(false)
const downloading = ref(false)
const exportError = ref('')
const linked = computed(() => props.board.linked[props.row.id])
const held = computed(() => props.board.holds.includes(props.row.topic))
const period = computed(() => props.board.report!.metrics)
async function download() {
  downloading.value = true
  exportError.value = ''
  try { await exportInsight(props.board, props.row) }
  catch (e) { exportError.value = (e as Error).message }
  finally { downloading.value = false }
}
</script>

<template>
  <article class="insight-copy">
    <header class="border-b border-stone-200 pb-5 dark:border-stone-800">
      <div class="plan-muted mb-2 flex flex-wrap items-center gap-x-3 gap-y-1">
        <span class="font-semibold text-teal-800 dark:text-teal-300">{{ stage(row, board) }}</span>
        <span>{{ relationship(row) }}</span>
      </div>
      <h2 class="font-serif text-2xl font-bold leading-snug [text-wrap:balance] sm:text-3xl sm:leading-snug">{{ row.question }}</h2>
      <p class="mt-3 text-base leading-7">{{ row.value }}</p>
      <p v-if="!board.version" class="plan-muted mt-3">正在核对这条建议，核对完成后可以拟定任务。</p>
      <p v-else-if="board.stale" class="mt-3 text-amber-800 dark:text-amber-300">材料或任务已有更新。以下为 {{ period.current.to }} 的研判，请返回列表更新后再建任务。</p>
    </header>

    <PlanningFeasibility v-if="review" :key="review.signature" :board="board" :row="row" :review="review"
      :editable="!!board.version && !board.stale && !linked && !held"
      @reviewed="$emit('reviewed', $event)" @pending="editing = $event" />

    <section>
      <h3>为什么值得做</h3>
      <p>{{ row.why }}</p>
      <p class="plan-muted mt-2"><strong>还不能确定的地方</strong>　{{ row.caveat }}</p>
      <details class="mt-3">
        <summary class="plan-link w-fit">查看{{ row.citations[0].kind === 'news' ? '新闻与论文' : '两篇论文' }}依据</summary>
        <div class="mt-3 space-y-4">
          <div v-for="source in row.citations" :key="source.id" class="border-l-2 border-stone-300 pl-4 dark:border-stone-600">
            <p class="plan-muted">{{ source.kind === 'news' ? '新闻' : '论文' }} · {{ source.source }} {{ source.date }}</p>
            <a :href="safeExternalUrl(source.url)" target="_blank" rel="noreferrer" class="plan-link">{{ source.title }} ↗</a>
            <p>{{ source.supports }}</p>
            <blockquote class="plan-muted mt-1 leading-6">“{{ citedPassage(source) }}”</blockquote>
          </div>
          <p v-for="paper in row.resources" :key="paper.id" class="plan-muted">
            方案涉及的补充论文　
            <a :href="safeExternalUrl(paper.url)" target="_blank" rel="noreferrer" class="plan-link">{{ paper.title }} ↗</a>
          </p>
          <p v-if="row.trackers?.length" class="plan-muted">相关跟踪问题　{{ row.trackers.join('、') }}</p>
          <p v-if="row.current != null" class="plan-muted">
            近 {{ board.days }} 天有 {{ row.current }} 组事件同时命中以下至少两个词，前 {{ board.days }} 天有 {{ row.previous }} 组。两期分别收录 {{ period.current.events }}、{{ period.previous.events }} 组事件，覆盖 {{ period.current.covered }}、{{ period.previous.covered }} 天。
            匹配词为 {{ row.terms.join('、') }}。报道数量仅供参考。
          </p>
          <p class="plan-muted">已核对摘录与库内文本是否一致。报道、摘要仍需回到原文核查实验条件。</p>
        </div>
      </details>
    </section>

    <section>
      <h3>{{ row.lane === 'task' ? '能推进哪项任务指标' : row.lane === 'research' ? '能借鉴哪些研究' : '开始前要具备什么条件' }}</h3>
      <p v-if="row.profile.tasks[0]?.focus" class="mb-2 font-medium">{{ row.profile.tasks[0].focus }}</p>
      <p v-if="row.profile.documents.length" class="mb-2 font-medium">
        {{ row.profile.documents[0].kind }}　{{ row.profile.documents[0].line.replace(/^[\d.、\s]+/u, '') }}
      </p>
      <p>{{ row.fit }}</p>
      <p v-if="row.profile.documents.length && row.profile.documents[0].kind !== '已登记成果'" class="plan-muted mt-2">
        研究记录来自《{{ row.profile.documents[0].name.replace(/\.[^.]+$/u, '') }}》。
      </p>
      <details v-if="row.profile.tasks.length" class="mt-3">
        <summary class="plan-link w-fit">查看任务记录与依据</summary>
        <div v-for="task in row.profile.tasks" :key="task.id" class="mt-4">
          <RouterLink :to="{name:'task-matching',params:{taskId:task.id}}" class="plan-link">{{ task.title }} →</RouterLink>
          <p class="plan-muted">{{ task.assigned ? '承担队伍为' + task.owners?.join('、') + '，已登记 ' + task.registered + ' 项工作。' : '尚未登记承担队伍。' }}</p>
          <ul class="mt-2 space-y-2">
            <li v-for="(indicator,n) in task.indicators" :key="n">
              <p><strong>{{ indicator.label }}</strong>　{{ indicator.status }}</p>
              <p v-if="indicator.basis" class="plan-muted">
                {{ indicator.basis }}
                <a v-if="safeExternalUrl(indicator.source.url)" class="plan-link" :href="safeExternalUrl(indicator.source.url)" target="_blank" rel="noreferrer">来源 ↗</a>
              </p>
            </li>
          </ul>
        </div>
        <p class="plan-muted mt-3">公开成果供参考。代码、样本和测试条件能否使用，需由承担队伍确认。</p>
      </details>
    </section>

    <section>
      <h3>具体怎么验证</h3>
      <p><strong>验证假设</strong>　{{ row.hypothesis }}</p>
      <p class="mt-2"><strong>对照方案</strong>　{{ row.baseline }}</p>
      <ProposalExperiment v-if="!IS_STATIC && board.report?.version"
        :key="board.days + board.report.version + row.id" :days="board.days" :version="board.report.version"
        :proposal-id="row.id" :title="row.question" :stale="board.stale || !board.version" />
      <ol class="my-4 list-decimal space-y-2 pl-5 marker:font-semibold">
        <li v-for="step in row.steps" :key="step" class="pl-1">{{ step }}</li>
      </ol>
      <div class="plan-panel">
        <h4 class="font-semibold">验收时看什么</h4>
        <ul class="mt-2 list-disc space-y-1 pl-5">
          <li v-for="criterion in row.criteria" :key="criterion">{{ criterion }}</li>
        </ul>
        <p class="mt-3 border-t border-stone-200 pt-3 dark:border-stone-800"><strong>何时暂停</strong>　{{ row.stop }}</p>
      </div>
    </section>

    <footer class="mt-6 flex flex-wrap items-center gap-x-6 gap-y-3">
      <RouterLink v-if="linked" :to="{name:'task-matching',params:{taskId:linked.id}}" class="judgment-button">查看已建任务</RouterLink>
      <p v-else-if="held" class="plan-muted">所属专题已暂缓，需先复核记录。</p>
      <p v-else-if="editing" class="plan-muted">保存核对结果后可拟定任务或导出。</p>
      <RouterLink v-else-if="!board.stale && review" :to="taskLink" class="judgment-button">{{ review.stage === 'ready' ? '拟定验证任务' : '拟定补证任务' }}</RouterLink>
      <button class="plan-link sm:ml-auto disabled:opacity-50" :disabled="downloading || editing || !board.version" @click="download">{{ downloading ? '正在导出…' : '导出本页 PDF' }}</button>
    </footer>
    <p v-if="exportError" role="alert">{{ exportError }}</p>
  </article>
</template>
