<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { judgment, type Comparison } from '../ic-judgment'
import IndicatorAdvice from './IndicatorAdvice.vue'
import { type Proposal } from '../planning'
import { usePlanningNav } from '../planning-nav'
import { IS_STATIC } from '../static-mode'

const props = defineProps<{ row: Proposal }>()
const { page, taskId } = usePlanningNav()
const router = useRouter()
const tasks = computed(() => props.row.tasks ?? [])
const selectedTask = computed(() => tasks.value.find(t => t.id === taskId.value) || tasks.value.find(t => t.assigned) || tasks.value[0])
const comparisonData = ref<Comparison>()
const comparisonError = ref('')
watch(() => selectedTask.value?.assigned ? selectedTask.value.id : undefined, async (id, _, cleanup) => {
  comparisonData.value = undefined
  comparisonError.value = ''
  if (!id) return
  const request = new AbortController()
  cleanup(() => request.abort())
  try {
    const result = await judgment<Comparison>('/comparison/' + encodeURIComponent(id), 'GET', undefined, request.signal)
    if (!request.signal.aborted) comparisonData.value = result
  } catch (error) {
    if (!request.signal.aborted) comparisonError.value = (error as Error).message
  }
}, { immediate: true })
</script>

<template>
  <div class="space-y-5">
    <h2 class="plan-title">已有任务</h2>
    <p v-if="!selectedTask">该方向暂时没有任务。</p>
    <section v-else class="plan-panel space-y-5">
      <select v-if="tasks.length > 1" :value="selectedTask.id" aria-label="选择任务" class="judgment-field w-full"
        @change="router.replace(page('tasks', {taskId: ($event.target as HTMLSelectElement).value}))">
        <option v-for="entry in tasks" :key="entry.id" :value="entry.id">{{ entry.title }}</option>
      </select>
      <h3 v-else class="text-xl font-semibold">{{ selectedTask.title }}</h3>
      <p class="plan-muted">{{ selectedTask.origin === row.topic ? (selectedTask.lead ? '由跟踪线索转入' : '由此建议转入') : '同专题任务' }} · {{ selectedTask.assigned ? '已有承担队伍' : '未确定承担队伍' }}</p>
      <template v-if="selectedTask.assigned">
        <IndicatorAdvice v-if="comparisonData" :data="comparisonData" compact />
        <p v-else-if="comparisonError" role="alert">{{ comparisonError }}</p>
        <p v-else role="status">正在核对在研任务的指标…</p>
      </template>
      <div class="flex flex-wrap items-center gap-3">
        <RouterLink v-if="selectedTask.assigned" class="judgment-button" :to="{name:'in-progress-tasks',query:{task:selectedTask.id}}">查看在研进度</RouterLink>
        <RouterLink :class="selectedTask.assigned ? 'plan-secondary' : 'judgment-button'" :to="{name:'task-matching',params:{taskId:selectedTask.id}}">任务匹配</RouterLink>
        <RouterLink class="plan-link" :to="{name:'task-matching',params:{taskId:selectedTask.id},hash:'#peer-comparison'}">逐项对照队伍</RouterLink>
        <RouterLink v-if="!IS_STATIC" class="plan-link" :to="{name:'task-matching',params:{taskId:selectedTask.id},query:{evidence:'1'}}">查原句与实验记录</RouterLink>
      </div>
    </section>
  </div>
</template>
