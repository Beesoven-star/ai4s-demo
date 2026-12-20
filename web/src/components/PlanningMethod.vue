<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { states, type Board } from '../planning'
import { IS_STATIC } from '../static-mode'

const props = defineProps<{ board: Board }>()
const coverage = computed(() => {
  const { current: a, previous: b, days } = props.board
  if (!a.events || !b.events || Math.min(a.covered, b.covered) * 2 < days)
    return '至少有一期的报道覆盖不足一半天数，暂时无法判断占比趋势。'
  if (Math.max(a.events, b.events) / Math.min(a.events, b.events) > 1.5 || Math.abs(a.covered - b.covered) > days * 0.2)
    return '两期的报道覆盖差异较大。比较事件数量时，也请核对占比和报道来源。'
  return ''
})

const pending = computed(() => [...props.board.current.unassigned, ...props.board.previous.unassigned])
const page = ref(1)
const pageSize = 8
const pages = computed(() => Math.ceil(pending.value.length / pageSize))
const reports = computed(() => pending.value.slice((page.value - 1) * pageSize, page.value * pageSize))
watch(() => props.board, () => { page.value = 1 })
</script>

<template>
  <div class="space-y-7 text-sm leading-7">
    <header>
      <h2 class="plan-title">统计说明与资料缺口</h2>
      <p class="mt-3">每期都按事件计数。比如，4 家媒体报道同一次产品发布，只算 1 起事件。一次发布可能涉及多个方向，因此各方向的事件数不能直接相加。</p>
    </header>

    <section class="plan-panel space-y-3">
      <h3 class="text-lg font-semibold">什么时候建议优先验证？</h3>
      <p>融资、涨价、首单等商业消息只计入热度。其余报道和论文需同时满足以下条件。</p>
      <ul class="list-disc space-y-1 pl-5 marker:text-teal-700 dark:marker:text-teal-400">
        <li>至少有 <strong>2 起事件</strong>，来自至少 2 家媒体，报道分布在至少 2 天。</li>
        <li>最近 7 天内仍有相关报道。</li>
        <li>至少有 1 起事件和 1 篇论文的标题包含与验证问题相关的技术词。</li>
      </ul>
      <p>有相关事件但条件不全，建议“{{ states.evidence }}”。本期没有相关事件，建议“{{ states.watch }}”。立项前仍需核实原始材料和团队条件。</p>
    </section>

    <section class="space-y-3">
      <h3 class="text-lg font-semibold">两期各收录了多少报道？</h3>
      <div class="grid gap-4 sm:grid-cols-2">
        <div v-for="(period, index) in [board.current, board.previous]" :key="period.to" class="border-l-2 border-stone-300 pl-4 dark:border-stone-600">
          <p class="plan-muted">{{ index ? '上期' : '本期' }} · {{ period.from }} 至 {{ period.to }}</p>
          <p class="mt-1 font-semibold">{{ period.reports }} 篇报道，合并为 {{ period.events }} 起事件</p>
          <p>{{ period.media }} 家媒体，{{ period.covered }} 天有报道</p>
          <p>{{ period.unassigned.length }} 篇待归类，{{ period.excluded }} 篇已确认无适用专题</p>
        </div>
      </div>
      <p v-if="coverage" class="text-amber-800 dark:text-amber-300">{{ coverage }}</p>
      <p>方向占比是该方向的事件数除以同期全部事件数。两期合计少于 3 起时，线索较少。两期均有事件且样本充足时，占比变化不到 1 个百分点视为平稳。</p>
      <p v-if="board.current.common?.media" class="plan-muted">有 {{ board.current.common.media }} 家媒体在两期都发布过报道。只统计这些媒体的事件，可以减少来源变化对比较的影响。不同媒体也可能转引同一份原稿。</p>
    </section>

    <details v-if="pending.length" class="plan-panel">
      <summary class="cursor-pointer font-semibold">查看待归类报道（两期共 {{ pending.length }} 篇）</summary>
      <p class="plan-muted mt-2">这些报道计入同期事件总数，尚未归入具体方向。<span v-if="!IS_STATIC">打开报道可复核所属专题。</span></p>
      <nav v-if="pages > 1" aria-label="待归类报道分页" class="mt-3 flex flex-wrap items-center gap-x-4">
        <button type="button" class="plan-link py-1 disabled:opacity-40" :disabled="page <= 1" @click="page--">上一页</button>
        <span aria-live="polite">第 {{ page }} / {{ pages }} 页</span>
        <button type="button" class="plan-link py-1 disabled:opacity-40" :disabled="page >= pages" @click="page++">下一页</button>
      </nav>
      <ul class="mt-2 divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="item in reports" :key="item.id">
          <RouterLink :to="{name:'discover-detail', params:{id:item.id}}" class="block break-words py-3 hover:underline">
            <span class="plan-muted mr-3 inline-block tabular-nums">{{ item.date }}</span>{{ item.title }}
          </RouterLink>
        </li>
      </ul>
    </details>

    <section class="space-y-2">
      <h3 class="text-lg font-semibold">资料来源与排序</h3>
      <p>文库共收录 {{ board.totals.news }} 条新闻和 {{ board.totals.papers }} 篇论文。<span v-if="!IS_STATIC">另查阅人物与机构档案中的 {{ board.totals.extra }} 条论文记录。</span>论文用于寻找验证依据，不计入新闻热度。</p>
      <p>沿用热点榜的媒体筛选和同稿合并规则，按发布日期分期。先确认报道所属专题，再从事件或报道标题中查找方向关键词。媒体按域名合并统计。</p>
      <p>同类建议依次按媒体数、技术事件数和报道天数从多到少排列，排序时剔除商业消息。简报优先列出已知具体局限、便于进一步核实的线索。</p>
    </section>
  </div>
</template>
