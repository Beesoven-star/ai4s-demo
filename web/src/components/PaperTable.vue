<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { saveTable } from '../experiment-review'
import { compareRows, publishedRows, readTable, sampleCoverage, type PublishedTable, type TableCheck } from '../paper-table'

const props = defineProps<{ title: string; url: string }>()
const raw = ref('')
const source = ref('')
const parsed = shallowRef<PublishedTable>()
const parseError = ref('')
const fixed = ref(1)
const base = ref(0)
const trial = ref(1)
const total = ref('')
const matched = ref('')
const passed = ref('')

function clear() {
  raw.value = source.value = parseError.value = ''
  total.value = matched.value = passed.value = ''
  parsed.value = undefined
}
function parse() {
  parsed.value = undefined
  parseError.value = ''
  fixed.value = 1
  base.value = 0
  trial.value = 1
  try { parsed.value = readTable(raw.value) }
  catch (e) { parseError.value = (e as Error).message }
}

const comparison = computed(() => {
  if (!parsed.value) return
  try { return { result: compareRows(parsed.value, fixed.value, base.value, trial.value) } }
  catch (e) { return { error: (e as Error).message } }
})
const counts = computed(() => {
  if (!(total.value || matched.value || passed.value)) return
  try { return { result: sampleCoverage(total.value, matched.value, passed.value) } }
  catch (e) { return { error: (e as Error).message } }
})
function download(c?: TableCheck) {
  const rows = publishedRows(props.title, props.url, source.value,
    c ? { data: c, base: base.value, trial: trial.value } : undefined,
    counts.value?.result ? [total.value, matched.value, passed.value] : undefined)
  saveTable('正文复核-' + props.title, rows)
}
</script>
<template>
  <details class="mt-2 min-w-0 text-sm leading-6 [overflow-wrap:anywhere]">
    <summary class="w-fit cursor-pointer font-medium text-teal-800 dark:text-teal-300">复核论文原表与样本分母</summary>
    <div class="mt-3 space-y-3">
      <p>按论文实际分组填写。只在本页计算，关闭页面后清空，原文与录入是否一致需人工核对。</p>
      <label class="block">来源位置
        <input class="paper-input" v-model.trim="source" maxlength="240" placeholder="例如表 3，第 2 组，第 4 列">
      </label>
      <label class="block">粘贴原表中的表头和至少两行数据
        <textarea class="paper-input" v-model="raw" :rows="4" maxlength="150000" @input="parsed=undefined; parseError=''"
          placeholder="模型 | 方法 | 通过率 (%)&#10;同一模型 | 甲 | 60&#10;同一模型 | 乙 | 65"></textarea>
      </label>
      <p>把模型、方法、负载等条件列放在左侧，观测值放在右侧。用制表符或竖线分隔，展开合并单元格，同一列使用同一单位。</p>
      <button class="plan-secondary" type="button" @click="parse">读取表格</button>
      <p v-if="parseError" role="alert">{{ parseError }}</p>
      <template v-if="parsed">
        <div class="grid min-w-0 gap-2 sm:grid-cols-3">
          <label class="min-w-0">条件列到
            <select v-model="fixed" class="paper-input">
              <option v-for="(h,i) in parsed.header.slice(0,-1)" :key="i" :value="i+1">{{ h }}</option>
            </select>
          </label>
          <label class="min-w-0">基线行
            <select v-model="base" class="paper-input">
              <option v-for="(row,i) in parsed.rows" :key="i" :value="i">{{ i+1 }} · {{ row.slice(0,fixed).join(' / ') }}</option>
            </select>
          </label>
          <label class="min-w-0">比较行
            <select v-model="trial" class="paper-input">
              <option v-for="(row,i) in parsed.rows" :key="i" :value="i">{{ i+1 }} · {{ row.slice(0,fixed).join(' / ') }}</option>
            </select>
          </label>
        </div>
        <p v-if="comparison?.error" role="alert">{{ comparison.error }}</p>
        <div v-if="comparison?.result" class="space-y-1 rounded border border-stone-300 p-3 dark:border-stone-600">
          <p>已选条件中的变化　{{ comparison.result.changed.join('、') || '无' }}</p>
          <p v-if="comparison.result.warning" class="text-amber-800 dark:text-amber-200">{{ comparison.result.warning }}</p>
          <p v-for="d in comparison.result.differences" :key="d.metric">
            <strong>{{ d.metric }}</strong>　{{ d.before }} → {{ d.after }}　
            <span v-if="d.delta">差值 {{ d.delta }}</span> {{ d.note }}
          </p>
          <p class="text-xs leading-5">差值为比较组减基线。请另查未列出的预算、随机种子和评测口径。</p>
        </div>
      </template>
      <details>
        <summary class="w-fit cursor-pointer font-medium">核对样本分母（可单独使用）</summary>
        <p class="mt-2">按同一种样本计数。请分清用例、运行次数和断言数，未配对样本不自动计作失败。</p>
        <div class="grid min-w-0 grid-cols-3 gap-2">
          <label>样本总数<input class="paper-input" v-model="total" inputmode="numeric" maxlength="12"></label>
          <label>配对数<input class="paper-input" v-model="matched" inputmode="numeric" maxlength="12"></label>
          <label>其中符合数<input class="paper-input" v-model="passed" inputmode="numeric" maxlength="12"></label>
        </div>
        <p v-if="counts?.error" role="alert">{{ counts.error }}</p>
        <p v-if="counts?.result" role="status">未配对 {{ counts.result.left }} 个 · 配对覆盖率 {{ counts.result.coverage }} · 配对内符合率 {{ counts.result.rate }}。符合率仅适用于配对样本。</p>
      </details>
      <div class="flex flex-wrap items-center gap-3">
        <button v-if="counts?.result || comparison?.result" type="button" class="plan-secondary disabled:opacity-60"
          :disabled="!source || !!counts?.error || !!comparison?.error || (!!raw && !parsed)"
          @click="download(comparison?.result)">下载正文复核表</button>
        <span v-if="!source && (counts?.result || comparison?.result)">请先填写来源位置。</span>
        <button type="button" class="text-accent hover:underline" @click="clear">清空录入</button>
      </div>
    </div>
  </details>
</template>
<style scoped>
.paper-input { display: block; width: 100%; min-width: 0; max-width: 100%; margin-top: .25rem; padding: .4rem .5rem; border: 1px solid #a8a29e; border-radius: .4rem; color: inherit; background: transparent; }
.paper-input option { background: Canvas; color: CanvasText; }
</style>
