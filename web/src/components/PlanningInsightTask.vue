<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRouter } from 'vue-router'
import { judgment } from '../ic-judgment'
import { endpoint, type Insight, type Insights } from '../planning-insights'

const props = defineProps<{ board: Insights; row: Insight }>()
const router = useRouter()
const { row, board } = props
const busy = ref(false)
const failure = ref('')
const saved = ref(false)
const review = board.feasibility[row.id]
const ready = review.stage === 'ready'
const draft = ref({
  topic: board.topics[row.topic] ? row.topic : 'independent',
  ...review.draft!,
  criteria: review.draft!.criteria.join('\n'),
})
const original = JSON.stringify(draft.value)
const dirty = computed(() => !saved.value && original !== JSON.stringify(draft.value))
const planChanged = computed(() => draft.value.title !== review.draft!.title || draft.value.goal !== review.draft!.goal ||
  draft.value.criteria.split('\n').map(v => v.trim()).filter(Boolean).join('\n') !== review.draft!.criteria.join('\n'))
function guard() {
  return !busy.value && (!dirty.value || window.confirm('任务草稿尚未保存，确定放弃修改吗？'))
}
function warn(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true }
watch(() => busy.value || dirty.value, pending => {
  if (pending) window.addEventListener('beforeunload', warn)
  else window.removeEventListener('beforeunload', warn)
})
onUnmounted(() => window.removeEventListener('beforeunload', warn))
onBeforeRouteLeave(guard)
onBeforeRouteUpdate(guard)

async function save() {
  if (board.stale || board.linked[row.id] || busy.value || saved.value) return
  failure.value = ''
  busy.value = true
  try {
    const result = await judgment<{id:string}>(endpoint + '/' + row.id + '/task', 'POST', {
      ...draft.value, criteria: draft.value.criteria.split('\n').map(v => v.trim()).filter(Boolean),
      days: board.days, version: board.report!.version, revision: review.revision, signature: review.signature,
    })
    saved.value = true
    busy.value = false
    await router.replace({ name:'task-matching', params:{ taskId: result.id } })
  } catch (e) {
    failure.value = (e as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <h2 class="plan-title">{{ ready ? '拟定验证任务' : '拟定补证任务' }}</h2>
  <p v-if="board.stale || board.holds.includes(row.topic) || board.linked[row.id]" class="my-4" role="alert">这条建议已变更、暂缓或已转任务，请返回查看最新状态。</p>
  <form v-else class="mt-5 space-y-5 leading-6" @submit.prevent="save">
    <p class="plan-panel"><strong>{{ review.label }}</strong>　{{ ready ? '原方案的实验条件已逐项核对。新任务的分工须另行确认。' : '本轮先收集缺少的依据。保留原验证指标用于匹配队伍，建项后可继续核对。' }}</p>
    <p v-if="planChanged" class="text-amber-800 dark:text-amber-300">修改名称、目标或指标后将先建为补证任务，需重新核对条件。</p>
    <p class="plan-muted">创建后保存建项依据，用公开技术词查论文，核实后补入库。任务名称、目标、指标和公开成果会发给已配置的模型匹配队伍，消耗 API 额度。承担队伍由你确认。</p>
    <label class="block">要解决的问题
      <input v-model.trim="draft.title" class="judgment-field block w-full" required maxlength="160">
    </label>
    <label class="block">归档专题
      <select v-model="draft.topic" class="judgment-field block w-full" required>
        <option value="independent">单独跟踪，暂不归入已有专题</option>
        <option v-for="(name, key) in board.topics" :key="key" :value="key" :disabled="board.holds.includes(String(key))">{{ name }}{{ board.holds.includes(String(key)) ? '（暂缓）' : '' }}</option>
      </select>
      <span class="plan-muted">没有合适专题时可单独跟踪。后续在任务匹配中仍可归档。</span>
    </label>
    <label class="block">目标与验证步骤
      <textarea v-model="draft.goal" class="judgment-field block w-full" rows="8" required maxlength="1200" />
    </label>
    <label class="block">验收指标 <span class="plan-muted">每行一项，填写 3 至 5 项</span>
      <textarea v-model="draft.criteria" class="judgment-field block w-full" rows="4" required />
    </label>
    <p v-if="failure" role="alert" class="text-red-700 dark:text-red-300">{{ failure }}</p>
    <button class="judgment-button" :disabled="busy || saved">{{ busy ? '正在保存…' : '确认并创建任务' }}</button>
  </form>
</template>
