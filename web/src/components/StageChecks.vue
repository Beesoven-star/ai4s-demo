<script setup lang="ts">
import { computed, ref } from 'vue'
import { judgment, type Comparison, type Team } from '../ic-judgment'
import JudgmentSources from './JudgmentSources.vue'

const props = defineProps<{ data: Comparison; related: boolean }>()
const emit = defineEmits<{ saved: [] }>()
const busy = ref(false)
const error = ref('')
const candidates = computed(() => [...props.data.owners, ...props.data.peers].filter(t => t.stageSignature))
async function save(team: Team, event: Event) {
  const select = event.target as HTMLSelectElement
  const task = props.data.task.id
  busy.value = true
  error.value = ''
  try {
    await judgment('/comparison/' + encodeURIComponent(task) + '/stage-check', 'PUT', {
      subjectId: team.id, level: Number(select.value) || null, signature: team.stageSignature, related: props.related,
    })
    if (task === props.data.task.id) emit('saved')
  } catch (e) {
    select.value = String(team.check?.level || '')
    error.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <details v-if="data.audit?.total" class="rounded border border-stone-200 p-3 text-sm leading-6 dark:border-stone-700">
    <summary class="cursor-pointer font-medium">专家抽查 ·
      <template v-if="data.audit.checked">已核对 {{ data.audit.checked }}/{{ data.audit.total }} 支，{{ data.audit.agree }} 支一致（{{ data.audit.percent }}%）</template>
      <template v-else>尚未抽查，{{ data.audit.total }} 支可核对</template>
    </summary>
    <p class="my-2 text-xs leading-5">请按专家实际意见登记，选择后自动保存。仅统计当前任务、阶段和依据一致的记录，登记结果不会改写系统判定。</p>
    <p class="mb-2 text-xs leading-5">建议一致率约 80%，以已抽查的队伍为分母。{{ data.audit.checked ? '请同时查看抽查覆盖数。' : '暂无专家记录，尚无法计算一致率。' }}</p>
    <p v-if="data.audit.outdated">{{ data.audit.outdated }} 支的依据或范围已变化，请重新核对。</p>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-for="team in candidates" :key="team.id" class="flex flex-wrap items-start justify-between gap-2 border-t border-stone-200 py-2 dark:border-stone-700">
      <div class="min-w-0 flex-1 basis-64">
        <p>{{ team.name }} · 第 {{ team.level }} 级 {{ data.stages[team.level] }}</p>
        <JudgmentSources :sources="team.stageEvidence" />
      </div>
      <label>专家判断
        <select class="judgment-field" :value="team.check?.level || ''" :disabled="busy" @change="save(team, $event)">
          <option value="">未抽查</option>
          <option v-for="(label, key) in data.stages" :key="key" :value="key">{{ key }} 级 · {{ label }}</option>
        </select>
        <span v-if="team.check" class="block text-xs">{{ team.check.date }} · {{ team.level === team.check.level ? '一致' : '需复核' }}</span>
      </label>
    </div>
  </details>
</template>
