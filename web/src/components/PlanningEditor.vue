<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useRouter, onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { judgment } from '../ic-judgment'
import { draft, type Board, type Proposal, type Review, type Link } from '../planning'
import { usePlanningNav } from '../planning-nav'

const props = defineProps<{ row: Proposal; board: Board; reference?: Link }>()
const emit = defineEmits<{ saved: [] }>()
const router = useRouter()
const { page, view, leadId } = usePlanningNav()
const reviewing = view.value === 'review'
const question = props.row.leads.find(q => q.id === leadId.value)
const allowed = reviewing || (!props.row.review?.hold && (leadId.value
  ? !!question && !props.row.tasks?.some(t => t.lead === leadId.value)
  : ['verify', 'evidence'].includes(props.row.status)))
const task = ref(draft(props.row, question))
function reviewValues(): Review {
  const r = props.row.review
  return { version: r?.version ?? 0, demand: r?.demand ?? '', constraint: r?.constraint ?? '',
    reference: r?.reference ?? '', hold: r?.hold ?? false, revisit: r?.revisit ?? null }
}
const review = ref(reviewValues())
const busy = ref(false)
const error = ref('')
const content = computed(() => JSON.stringify(reviewing ? review.value : task.value))
const original = content.value
if (reviewing && props.reference) review.value.reference = props.reference.url
const saved = ref(false)
const dirty = computed(() => !saved.value && content.value !== original)
function beforeUnload(event: BeforeUnloadEvent) {
  event.preventDefault()
  event.returnValue = true
}
watch(() => dirty.value || busy.value, pending => {
  if (pending) window.addEventListener('beforeunload', beforeUnload)
  else window.removeEventListener('beforeunload', beforeUnload)
}, { immediate: true })
onUnmounted(() => window.removeEventListener('beforeunload', beforeUnload))
function guard() {
  return !busy.value && (!dirty.value || window.confirm('有未保存的修改，确定放弃并离开吗？'))
}
onBeforeRouteLeave(guard)
onBeforeRouteUpdate(guard)

async function submit() {
  if (!allowed || busy.value || saved.value) return
  busy.value = true
  error.value = ''
  const path = '/planning/' + encodeURIComponent(props.row.topic)
  try {
    if (reviewing) {
      await judgment(path + '/review', 'PUT', { ...review.value, revisit: review.value.revisit || null })
      saved.value = true
      busy.value = false
      emit('saved')
    } else {
      const result = await judgment<{id:string}>(path + '/task','POST', {
        ...task.value, criteria: task.value.criteria.split('\n').map(c => c.trim()).filter(Boolean),
        version: props.row.version, days: props.board.days, lead: question?.id || '',
      })
      saved.value = true
      busy.value = false
      await router.replace({ name: 'task-matching', params: { taskId: result.id } })
    }
  } catch (reason) { error.value = (reason as Error).message }
  finally { busy.value = false }
}
</script>

<template>
  <div class="space-y-5">
    <h2 class="plan-title">{{ reviewing ? '记录需求与复查安排' : '核对任务草案' }}</h2>
    <p v-if="!allowed" role="alert">这个方向或线索目前不能新建任务。请返回查看最新建议和已有任务。</p>
    <form v-else class="plan-panel grid gap-5" @submit.prevent="submit">
      <template v-if="reviewing">
        <p class="plan-muted">只保存在本机，备注不会写入导出报告。到了复查日，方向列表会提醒你。</p>
        <label>实际需求<textarea v-model.trim="review.demand" class="judgment-field block w-full" rows="2" maxlength="800" placeholder="谁需要解决什么问题，当前基线是多少？" /></label>
        <label>限制或反证<textarea v-model.trim="review.constraint" class="judgment-field block w-full" rows="2" maxlength="800" :required="review.hold" placeholder="缺设备、已有同类项目、结果不能复现等" /></label>
        <label>依据或链接<input v-model.trim="review.reference" class="judgment-field block w-full" maxlength="500" placeholder="需求单、会议记录、实测报告或公开网址"></label>
        <label>复查日期 <input v-model="review.revisit" type="date" class="judgment-field"></label>
        <label><input v-model="review.hold" type="checkbox"> 暂缓本方向的新任务，保留已有工作</label>
      </template>
      <template v-else>
        <p class="plan-muted">创建后用公开技术词查论文，核实后补入库。任务名称、目标、指标和公开成果会发给已配置的模型匹配队伍，消耗 API 额度。确定承担队伍后才列为在研任务。</p>
        <label>任务名称<input v-model.trim="task.title" class="judgment-field block w-full" maxlength="160" required></label>
        <label>任务目标<textarea v-model.trim="task.goal" class="judgment-field block w-full" maxlength="1200" rows="4" required /></label>
        <label>核对指标（3–5 项，每行一项）<textarea v-model="task.criteria" class="judgment-field block w-full" rows="6" maxlength="805" required /></label>
      </template>
      <p v-if="error" role="alert" class="text-red-700 dark:text-red-300">{{ error }}</p>
      <div class="flex items-center gap-4">
        <button type="submit" class="judgment-button" :disabled="busy || saved">{{ busy ? '正在保存…' : reviewing ? '保存研判' : '确认创建并进入任务匹配' }}</button>
        <button type="button" :disabled="busy" class="plan-secondary" @click="router.replace(page(question ? 'leads' : reference ? 'papers' : ''))">取消</button>
      </div>
    </form>
  </div>
</template>
