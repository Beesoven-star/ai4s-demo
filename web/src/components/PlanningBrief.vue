<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { agenda, brief, report, states, type Board, type Proposal, type State } from '../planning'
import { downloadJudgmentPdf, judgment, type Comparison } from '../ic-judgment'
import { IS_STATIC } from '../static-mode'
import { usePlanningNav } from '../planning-nav'

const props = defineProps<{
  board: Board
  rows: Proposal[]
  selected?: Proposal
  taskId?: string
  filter: State | ''
}>()

const { page } = usePlanningNav()
const material = ref<'brief' | 'single' | 'markdown'>(props.selected ? 'single' : 'brief')
const topic = ref(props.selected?.topic ?? props.rows[0]?.topic ?? props.board.rows[0]?.topic)
const row = computed(() => props.board.rows.find(r => r.topic === topic.value))
const items = computed(() => agenda(props.board.rows))
const includePlans = ref(false)
const tasks = computed(() => IS_STATIC ? [] : row.value?.tasks?.filter(t => t.assigned) ?? [])
const chosenTask = ref('')
const exporting = ref(false)
const error = ref('')
const canExport = computed(() => material.value === 'single' ? !!row.value
  : material.value === 'markdown' ? !!props.rows.length : !!props.board.rows.length)

watch([tasks, () => props.taskId], ([available, id]) => {
  chosenTask.value = (available.find(t => t.id === id) ?? available[0])?.id ?? ''
}, { immediate: true })
watch([material, topic, chosenTask, includePlans], () => { error.value = '' })

function downloadMarkdown() {
  const suffix = props.filter ? ' - ' + states[props.filter] : ''
  const text = report(props.board, props.rows)
  const href = URL.createObjectURL(new Blob([text], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = href
  link.download = '任务部署与攻关' + suffix + ' - ' + props.board.current.to + '.md'
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(href), 1000)
}

async function download() {
  if (!canExport.value || exporting.value) return
  exporting.value = true
  error.value = ''
  try {
    if (material.value === 'markdown') return downloadMarkdown()
    const { board } = props
    const date = ' - ' + board.current.to
    if (material.value === 'single') {
      const direction = row.value
      if (!direction) return
      const task = tasks.value.find(t => t.id === chosenTask.value)
      const comparison = task ? await judgment<Comparison>('/comparison/' + encodeURIComponent(task.id)) : undefined
      await downloadJudgmentPdf(direction.focus + date, brief(board, direction, comparison), 'planning-pack')
    } else {
      const packet = [brief(board)]
      if (includePlans.value) packet.push(...items.value.map(item => brief(board, item.row)))
      const name = '集成电路任务部署简报' + date + (packet.length > 1 ? '（附方案）' : '')
      await downloadJudgmentPdf(name, packet.join('\n\n'), 'planning-pack')
    }
  } catch (err) {
    error.value = err instanceof Error ? err.message : '导出失败，请重试。'
  } finally {
    exporting.value = false
  }
}
</script>

<template>
  <div class="space-y-5">
    <header>
      <h2 class="plan-title">会议材料导出</h2>
      <p class="plan-muted mt-2 text-sm">{{ board.current.from }} 至 {{ board.current.to }}<span v-if="IS_STATIC"> · 公开快照</span></p>
    </header>
    <form class="plan-panel space-y-5" @submit.prevent="download">
      <label class="block">
        <span class="font-semibold">材料类型</span>
        <select v-model="material" class="judgment-field block w-full" :disabled="exporting">
          <option value="brief">部署简报（PDF）</option>
          <option value="single">单方向方案（PDF）</option>
          <option value="markdown">当前筛选结果（Markdown）</option>
        </select>
      </label>
      <section v-if="material === 'brief'" class="space-y-3">
        <h3 class="font-semibold">建议议程</h3>
        <p class="plan-muted text-sm">从全部 {{ board.rows.length }} 个方向中选出本期建议讨论的事项。</p>
        <ol v-if="items.length" class="divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="item in items" :key="item.row.topic" class="py-3 first:pt-0">
            <RouterLink class="plan-link" :to="page('', { topic:item.row.topic, status:'' })">{{ item.row.focus }} · {{ item.label }}</RouterLink>
            <p class="plan-muted mt-1 text-sm leading-6">{{ item.step }}</p>
          </li>
        </ol>
        <p v-else>本期暂无建议议程。</p>
        <label v-if="items.length" class="flex cursor-pointer items-center gap-2">
          <input v-model="includePlans" type="checkbox" class="h-4 w-4 accent-accent" :disabled="exporting">
          附上这 {{ items.length }} 个方向的详细方案
        </label>
      </section>
      <template v-else-if="material === 'single'">
        <label class="block">
          <span class="font-semibold">攻关方向</span>
          <select v-model="topic" class="judgment-field block w-full" :disabled="exporting">
            <option v-for="item in board.rows" :key="item.topic" :value="item.topic">{{ item.focus }} · {{ states[item.status] }}</option>
          </select>
        </label>
        <label v-if="tasks.length > 1" class="block">
          <span class="font-semibold">关联在研任务</span>
          <select v-model="chosenTask" class="judgment-field block w-full" :disabled="exporting">
            <option v-for="task in tasks" :key="task.id" :value="task.id">{{ task.title }}</option>
          </select>
        </label>
        <p v-else-if="tasks.length" class="plan-muted text-sm">关联在研任务 · {{ tasks[0].title }}</p>
      </template>
      <p v-else>导出{{ filter ? '“' + states[filter] + '”下的' : '全部' }} {{ rows.length }} 个方向的建议和核查依据，可继续编辑。</p>
      <p v-if="!canExport" class="plan-muted text-sm">当前没有可导出的方向。</p>
      <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-300">{{ error }}</p>
      <button class="judgment-button" type="submit" :disabled="!canExport || exporting">
        {{ exporting ? '正在导出…' : material === 'markdown' ? '导出 Markdown' : IS_STATIC ? '打印或另存为 PDF' : '导出 PDF' }}
      </button>
    </form>
  </div>
</template>
