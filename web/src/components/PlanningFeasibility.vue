<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { judgment } from '../ic-judgment'
import { endpoint, reviewQuestion, reviewStates, type Feasibility, type Insight, type Insights } from '../planning-insights'

const props = defineProps<{ row: Insight; board: Insights; review: Feasibility; editable: boolean }>()
const emit = defineEmits<{ reviewed: [value: Feasibility]; pending: [value: boolean] }>()
const working = ref(false)
const panel = ref<HTMLElement>()
const message = ref('')
const error = ref('')
const open = ref(false)
const copy = () => props.review.checks.map(c => ({ ...c }))
const items = ref(copy())
const dirty = computed(() => items.value.some((c, i) =>
  c.note !== props.review.checks[i].note || c.state !== props.review.checks[i].state))
const invalid = computed(() => items.value.find(c => c.state !== 'unknown' && c.note.trim().length < 4))
const first = computed(() => props.review.checks.find(c => c.key === props.review.focus))
const ready = computed(() => props.review.stage === 'ready')
const groups = computed(() => [
  { label: '实验条件', items: props.review.checks.filter(c => ['inputs', 'platform'].includes(c.key)) },
  { label: '验证方案', items: props.review.checks.filter(c => ['control', 'decision', 'repeat'].includes(c.key)) },
  { label: '队伍分工', items: props.review.checks.filter(c => c.key === 'division') },
].filter(g => g.items.length))
function leave() {
  return !working.value && (!dirty.value || window.confirm('核对记录尚未保存，确定放弃修改吗？'))
}
function beforeUnload(e: BeforeUnloadEvent) { e.preventDefault(); e.returnValue = true }
watch(() => working.value || dirty.value, pending => {
  emit('pending', pending)
  if (pending) message.value = ''
  if (pending) window.addEventListener('beforeunload', beforeUnload)
  else window.removeEventListener('beforeunload', beforeUnload)
})
onBeforeRouteLeave(leave)
onBeforeRouteUpdate(leave)
onUnmounted(() => window.removeEventListener('beforeunload', beforeUnload))
function reset() {
  items.value = copy()
  error.value = ''
  open.value = false
}
async function save() {
  if (!props.editable || !dirty.value || working.value || invalid.value) return
  working.value = true
  error.value = ''
  try {
    const result = await judgment<Feasibility>(endpoint + '/' + props.row.id + '/feasibility', 'PUT', {
      days: props.board.days, version: props.board.version, signature: props.review.signature,
      revision: props.review.revision,
      items: Object.fromEntries(items.value.map(c => [c.key, { state: c.state, note: c.note.trim() }])),
    })
    items.value = result.checks.map(c => ({ ...c }))
    emit('reviewed', result)
    open.value = false
    message.value = '核对结果已保存到本机。'
    await nextTick()
    if (panel.value && panel.value.getBoundingClientRect().top < 0) {
      panel.value.scrollIntoView({ block: 'start' })
    }
  } catch (e) {
    error.value = (e as Error).message
  } finally { working.value = false }
}
</script>

<template>
  <section ref="panel" aria-labelledby="feasibility-heading" class="scroll-mt-20 rounded-lg border border-stone-200 bg-stone-50 p-4 dark:border-stone-700 dark:bg-stone-800/50 sm:p-5">
    <div class="flex flex-wrap items-baseline justify-between gap-x-3">
      <h3 id="feasibility-heading" class="font-serif text-xl font-bold">实验可行性</h3>
      <span class="plan-muted">已确认 {{ review.confirmed }} / {{ items.length }} 项</span>
    </div>
    <div class="my-3 grid gap-x-6 gap-y-2 sm:grid-cols-[repeat(auto-fit,minmax(10rem,1fr))]">
      <div v-for="g in groups" :key="g.label">
        <div class="flex items-baseline justify-between gap-2 text-sm">
          <span>{{ g.label }}</span>
          <span v-if="g.items.some(c => c.state === 'blocked')" class="text-red-700 dark:text-red-300">受限</span>
          <span v-else class="plan-muted">{{ g.items.filter(c => c.state === 'confirmed').length }} / {{ g.items.length }}</span>
        </div>
        <div class="mt-1 flex gap-1" aria-hidden="true">
          <span v-for="c in g.items" :key="c.key" class="h-1 flex-1 rounded" :class="c.state === 'confirmed'
            ? 'bg-teal-600 dark:bg-teal-400' : c.state === 'blocked' ? 'bg-red-500' : 'bg-stone-200 dark:bg-stone-600'" />
        </div>
      </div>
    </div>
    <p v-if="review.scopeChanged && !review.revision" class="mb-2 text-amber-800 dark:text-amber-300">任务范围或承担队伍有变化，请按当前目标和分工重新核对。</p>
    <p><strong>{{ ready ? '首轮验证' : '下一步' }}</strong>　{{ review.next }}</p>
    <p v-if="first?.proposal && !open" class="plan-muted mt-1">{{ first.label }} · {{ first.proposal }}</p>
    <p v-if="ready" class="plan-muted mt-1">已按本地记录核对条件，实验结果仍需实测。</p>
    <div class="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
      <button class="plan-link" type="button" aria-controls="check-items" :aria-expanded="open" @click="open = !open">
        {{ open ? '收起核对项 ↑' : editable ? '逐项核对 ↓' : '查看核对项 ↓' }}
      </button>
      <RouterLink v-if="first && editable && !open && !dirty" :to="reviewQuestion(row, first)" class="plan-link">
        调研「{{ first.label }}」 →
      </RouterLink>
      <span v-if="review.updated" class="plan-muted sm:ml-auto">最近核对 {{ review.updated.slice(0, 16).replace('T', ' ') }}</span>
    </div>
    <p v-if="message && !dirty" role="status" class="mt-2 text-sm text-teal-800 dark:text-teal-300">{{ message }}</p>
    <p v-if="dirty && !open" class="mt-2 text-sm text-amber-800 dark:text-amber-300">修改尚未保存，请展开核对项后保存或撤销。</p>
    <details v-if="review.targets?.length" class="mt-3 border-t border-stone-200 pt-3 text-sm leading-6 dark:border-stone-700">
      <summary class="cursor-pointer font-medium">
        按指标看验证办法<span class="plan-muted ml-2">{{ review.targets.length }} 项</span>
      </summary>
      <p class="plan-muted mt-2">以下为拟议的操作和复核材料。是否通过须依据实际记录判断。</p>
      <ol class="mt-1 divide-y divide-stone-200 [overflow-wrap:anywhere] dark:divide-stone-700">
        <li v-for="(target, index) in review.targets" :key="target.id" class="py-3">
          <div class="flex flex-wrap items-baseline justify-between gap-x-4">
            <strong>{{ index + 1 }}. {{ target.label }}</strong>
            <span class="plan-muted">{{ target.proposed ? '原方案' : '本地建议' }} · {{ target.type }}</span>
          </div>
          <dl class="mt-1 grid gap-x-3 gap-y-1 sm:grid-cols-[auto_1fr]">
            <dt class="plan-muted">怎么验</dt><dd>{{ target.method }}</dd>
            <template v-if="target.rule !== target.label"><dt class="plan-muted">判定规则</dt><dd>{{ target.rule }}</dd></template>
            <dt class="plan-muted">复核材料</dt><dd>{{ target.record }}</dd>
          </dl>
          <p v-if="target.warning" class="mt-1 text-amber-800 dark:text-amber-300">{{ target.warning }}</p>
          <RouterLink v-if="editable && !dirty" class="plan-link mt-1 inline-block" :to="reviewQuestion(row, target)"
            :aria-label="'调研第 ' + (index + 1) + ' 项指标'">带这项去调研 →</RouterLink>
        </li>
      </ol>
    </details>
    <form v-show="open" id="check-items" class="mt-3 text-sm leading-6" @submit.prevent="save">
      <p class="plan-muted mb-3">以下为拟议条件。请根据实际记录判断，确认或受限时注明依据。备注仅用于本机核对，不发送给模型，不写入调研链接或 PDF。</p>
      <fieldset v-for="c in items" :key="c.key" :disabled="!editable || working"
        class="min-w-0 border-t border-stone-200 py-4 dark:border-stone-700">
        <legend class="sr-only">{{ c.label }}</legend>
        <div class="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-2">
          <h4 class="text-base font-semibold">{{ c.label }}</h4>
          <div class="flex flex-wrap gap-x-4 gap-y-1">
            <label v-for="(label, key) in reviewStates" :key="key" class="inline-flex cursor-pointer items-center gap-1.5">
              <input v-model="c.state" type="radio" :name="c.key" :value="key" class="accent-teal-700">{{ label }}
            </label>
          </div>
        </div>
        <p v-if="c.proposal" class="mt-1">{{ c.proposal }}</p>
        <p class="plan-muted mt-1">{{ c.hint }}</p>
        <p v-if="c.warning && c.state !== 'confirmed'" class="mt-1 text-amber-800 dark:text-amber-300">{{ c.warning }}</p>
        <textarea v-model="c.note" class="judgment-field mt-2 block w-full text-sm" :aria-label="c.label + '核对依据'"
          maxlength="400" rows="2" :placeholder="c.state === 'blocked' ? '写明限制和解除条件' : '记录依据、文件位置或待确认的问题'" />
        <RouterLink v-if="editable && !dirty && c.state !== 'confirmed'" :to="reviewQuestion(row, c)" class="plan-link mt-1 inline-block">带这项去调研 →</RouterLink>
      </fieldset>
      <div v-if="editable" class="flex flex-wrap items-center gap-4">
        <button class="judgment-button" :disabled="working || !dirty || !!invalid">{{ working ? '正在保存…' : '保存核对结果' }}</button>
        <button type="button" :disabled="working" class="plan-link" @click="reset">{{ dirty ? '撤销修改' : '收起' }}</button>
        <p v-if="invalid" role="status" class="text-amber-800 dark:text-amber-300">请为「{{ invalid.label }}」填写至少 4 个字的核对依据或原因。</p>
      </div>
      <p v-if="error" role="alert" class="mt-2 text-red-700 dark:text-red-300">{{ error }}</p>
    </form>
  </section>
</template>
