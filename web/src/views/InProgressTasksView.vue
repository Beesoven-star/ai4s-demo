<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import PeerComparison from '../components/PeerComparison.vue'
import { judgment } from '../ic-judgment'
import { openSubject } from '../research-subjects'
import { IS_STATIC } from '../static-mode'

interface AssignedTask {
  id: string
  title: string
  goal: string
  topic: string
  topicName: string
  indicators: { id: string; label: string }[]
  owners: {
    id: string; name: string; stage: string; workCount: number; indicatorCount: number; latestWorkDate: string
  }[]
}

const route = useRoute()
const tasks = ref<AssignedTask[]>([])
const loading = ref(true)
const error = ref('')
const current = computed(() => tasks.value.find(row => row.id === route.query.task))

async function loadTasks() {
  loading.value = true
  error.value = ''
  try {
    const data = await judgment<{ tasks: AssignedTask[] }>('/in-progress')
    tasks.value = data.tasks
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '暂时无法读取在研任务。'
  } finally {
    loading.value = false
  }
}

onMounted(loadTasks)
</script>

<template>
  <div class="space-y-5">
    <header>
      <h2 class="font-serif text-3xl font-bold">在研任务</h2>
      <p class="mt-2 text-sm text-stone-600 dark:text-stone-400">在任务匹配中保存承担队伍后，任务会自动出现在这里。</p>
    </header>

    <p v-if="loading" role="status" class="text-sm">正在读取在研任务…</p>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">
      {{ error }} <button type="button" class="underline" @click="loadTasks">重试</button>
    </p>
    <p v-else-if="!loading && !tasks.length" class="rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700">
      暂无已确认承担队伍的任务。<RouterLink :to="{name:'task-matching',params:{taskId:'rtl'}}" class="text-accent hover:underline">前往任务匹配</RouterLink>
    </p>

    <template v-if="current">
      <RouterLink :to="{name:'in-progress-tasks'}" class="text-sm text-accent hover:underline">返回在研任务列表</RouterLink>
      <section class="space-y-3 rounded-lg border border-stone-200 p-4 dark:border-stone-700 sm:p-5">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <p v-if="current.topicName" class="text-xs text-stone-600 dark:text-stone-400">{{ current.topicName }}</p>
            <h3 class="mt-1 font-serif text-xl font-bold">{{ current.title }}</h3>
          </div>
          <RouterLink :to="{name:'task-matching',params:{taskId:current.id}}" class="text-sm text-accent hover:underline">打开原任务</RouterLink>
          <RouterLink v-if="!IS_STATIC" :to="{name:'task-matching',params:{taskId:current.id},query:{evidence:'1'}}" class="text-sm text-accent hover:underline">查原句与实验记录</RouterLink>
        </div>
        <p class="whitespace-pre-line text-sm leading-6">{{ current.goal }}</p>
        <div class="grid gap-2 sm:grid-cols-2">
          <div v-for="owner in current.owners" :key="owner.id" class="rounded-md bg-stone-100 p-3 text-sm dark:bg-stone-800">
            <button type="button" class="text-left font-semibold text-accent hover:underline" @click="openSubject(owner.id)">{{ owner.name }}</button>
            <p class="mt-1">{{ owner.stage || '本任务阶段待核实' }} · {{ owner.workCount }} 项本任务成果</p>
            <p class="mt-1 text-xs text-stone-600 dark:text-stone-400">
              {{ owner.indicatorCount }}/{{ current.indicators.length }} 项指标已登记依据
              <template v-if="owner.latestWorkDate"> · 最近成果 {{ owner.latestWorkDate }}</template>
            </p>
          </div>
        </div>
        <h4 class="font-semibold">任务指标</h4>
        <ul class="ml-5 list-disc space-y-1 text-sm">
          <li v-for="indicator in current.indicators" :key="indicator.id">{{ indicator.label }}</li>
        </ul>
      </section>

      <PeerComparison :key="current.id" :task-id="current.id" :related="true"
        @scope-saved="loadTasks" />
    </template>

    <ul v-else-if="tasks.length" class="space-y-3">
      <li v-for="task in tasks" :key="task.id" class="rounded-lg border border-stone-200 p-4 dark:border-stone-700">
        <p v-if="task.topicName" class="text-xs text-stone-600 dark:text-stone-400">{{ task.topicName }}</p>
        <RouterLink :to="{name:'in-progress-tasks',query:{task:task.id}}" class="font-serif text-lg font-bold text-accent hover:underline">
          {{ task.title }}
        </RouterLink>
        <ul class="mt-2 space-y-1 text-sm">
          <li v-for="owner in task.owners" :key="owner.id">
            {{ owner.name }} · {{ owner.stage || '本任务阶段待核实' }} · {{ owner.indicatorCount }}/{{ task.indicators.length }} 项指标已登记依据
          </li>
        </ul>
      </li>
    </ul>
  </div>
</template>
