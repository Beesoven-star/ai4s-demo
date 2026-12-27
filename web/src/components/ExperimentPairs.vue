<script setup lang="ts">
import { computed, ref, shallowRef, watch } from 'vue'
import { checkPairs, runStates, saveTable, template, type CheckResult, type Plan } from '../experiment-review'

const props = defineProps<{ planKey: string; title: string; plans: Plan[] }>()
const rows = computed(() => template(props.planKey, props.plans))
const picker = ref<HTMLInputElement>()
const result = shallowRef<CheckResult>()
const fileName = ref('')
const error = ref('')
let version = 0
function clear() {
  version++
  result.value = undefined
  fileName.value = ''
  error.value = ''
  if (picker.value) picker.value.value = ''
}
watch(() => props.planKey, clear)
async function read() {
  const file = picker.value?.files?.[0]
  if (!file) return
  clear()
  const ticket = version
  fileName.value = file.name
  try {
    if (file.size > 2_000_000) throw Error('文件超过 2 MB，请按任务分表。')
    const text = await file.text()
    if (ticket === version) result.value = checkPairs(text, props.planKey, props.plans)
  } catch (e) {
    if (ticket === version) error.value = (e as Error).message
  }
}
const issues = computed(() => result.value?.pairs.filter(p => p.error).length || 0)
const excluded = computed(() => result.value?.pairs.filter(p => p.excluded).length || 0)
const actions = computed(() => props.plans.flatMap(p => p.factors.map(f => {
  const held = p.factors.filter(v => v !== f)
  return '逐档改变' + f + (held.length ? '，固定' + held.join('、') : '，保持其余条件一致')
})))
</script>
<template>
  <details class="min-w-0 rounded-lg border border-stone-200 bg-white/60 px-4 py-3 text-sm leading-6 dark:border-stone-700 dark:bg-stone-900/60">
    <summary class="cursor-pointer font-semibold text-teal-800 dark:text-teal-300">
      核对实验记录<span class="ml-2 font-normal text-stone-600 dark:text-stone-400">下载对照表 · 检查是否只改一项</span>
    </summary>
    <div class="mt-3 space-y-3">
      <p>按当前 {{ plans.length }} 项指标准备 {{ rows.length - 1 }} 行记录。每行填一次基线与试验的成对读数，可复制行增加复测。</p>
      <p>两组分别填写状态（{{ runStates.join('、') }}）。遇到超时或中断，保留这一行并写明未配对原因。</p>
      <p v-for="plan in plans.filter(p=>p.suggestedFrom)" :key="plan.id" class="border-l-2 border-amber-500 pl-3">
        “{{ plan.label }}”未明确收益的口径。表中暂按上一项的{{ plan.observations.join('、') }}分别记录，请先确认适用范围和单位。
      </p>
      <ul v-if="actions.length" class="list-disc space-y-1 pl-5">
        <li v-for="action in new Set(actions)" :key="action">{{ action }}。在同一档位比较两组。</li>
      </ul>
      <div class="flex flex-wrap items-center gap-3">
        <button type="button" class="judgment-button" @click="saveTable('实验对照表-' + title, rows)">下载空白对照表</button>
        <input ref="picker" type="file" accept=".csv,text/csv" hidden aria-label="已填写的实验对照表" @change="read">
        <button type="button" class="plan-secondary" @click="picker?.click()">检查已填 CSV</button>
        <button v-if="fileName" type="button" class="plan-link" @click="clear">清除本次检查</button>
      </div>
      <details>
        <summary class="plan-link w-fit cursor-pointer">填写示例与限制</summary>
        <div class="mt-2 space-y-2 break-words text-stone-700 dark:text-stone-300">
          <p>保持前六列和表头不变。填写“组间只改”的设置名，例如“算法”。用分号分隔所有设置，两边填写同名字段。同一指标的不同观测项应使用同一组设置和复测编号。需要分档时，另填分档因素及固定因素，每次运行用不同编号。</p>
          <div class="rounded border-l-2 border-teal-600 bg-stone-50 p-3 dark:bg-stone-800">
            <p>假设只比较算法，以下是填表示例。</p>
            <p>基线设置　输入=样本A；环境=平台1；预算=60秒；算法=旧版</p>
            <p>试验设置　输入=样本A；环境=平台1；预算=60秒；算法=新版</p>
          </div>
          <p>按同一统计口径填写数值与单位。记录位置可写“日志名及行号”。定性指标先约定可计数的量，例如差异条数，不能量化的可留空。文件另存为 UTF-8 CSV。</p>
          <p>只检查已填设置是否一致、单位和记录位置是否齐全。不会读取所填路径、核实硬件或判定达标。请另核任务规定的条件是否满足。</p>
        </div>
      </details>
      <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">仅在当前浏览器检查，不上传或写入任务。差值取试验减基线，正负不代表优劣。</p>
      <p v-if="error" role="alert" class="text-amber-800 dark:text-amber-300">{{ error }}</p>
      <section v-if="result" class="min-w-0 space-y-2" aria-label="成对检查结果">
        <p role="status" class="break-all font-semibold">{{ fileName }} · 已填 {{ result.pairs.length }} 行，可比较 {{ result.pairs.length - issues - excluded }} 行，未配对 {{ excluded }} 行，需修正 {{ issues }} 行，未填 {{ result.skipped }} 行</p>
        <p v-if="excluded" class="text-amber-800 dark:text-amber-200">未配对记录保留在列表中，不计算差值。以上按观测行统计，同一次运行可能有多个观测项。请核对全部预定样本后再报告结果。</p>
        <ul v-if="result.warnings.length" class="space-y-1 rounded bg-amber-50 p-3 text-amber-950 dark:bg-amber-950 dark:text-amber-100">
          <li v-for="note in result.warnings" :key="note">{{ note }}</li>
        </ul>
        <ol class="max-h-72 divide-y divide-stone-200 overflow-y-auto [overflow-wrap:anywhere] dark:divide-stone-700">
          <li v-for="pair in result.pairs" :key="pair.row" class="py-2">
            <p class="text-xs text-stone-600 dark:text-stone-400">第 {{ pair.row }} 行 · {{ pair.name }}　{{ pair.level }}　{{ pair.repeat }}</p>
            <p v-if="pair.error" class="text-amber-800 dark:text-amber-300">{{ pair.error }}</p>
            <p v-else-if="pair.excluded" class="text-amber-800 dark:text-amber-300">基线{{ pair.baseline }} · 试验{{ pair.treatment }}　未配对，{{ pair.excluded }}</p>
            <p v-else class="font-medium tabular-nums">组内只改一项　差值 {{ pair.delta }}</p>
          </li>
        </ol>
        <button type="button" class="plan-link" @click="saveTable('本地复核-' + title,
          [['行号', '观测项', '分档条件', '复测编号', '基线状态', '试验状态', '未配对原因', '试验减基线', '需修正的内容'],
           ...result.pairs.map(p=>[String(p.row),p.name,p.level,p.repeat,p.baseline,p.treatment,p.excluded,p.delta,p.error]),
           ...result.warnings.map(message=>['分组提示','','','','','','','',message])])">下载本次检查结果</button>
      </section>
    </div>
  </details>
</template>
