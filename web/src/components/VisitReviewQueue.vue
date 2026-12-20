<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { judgment } from '../ic-judgment'
import { openSubject } from '../research-subjects'

type Decision = 'pending' | 'confirmed' | 'dismissed'
type Byline = { author: string; affiliation: string }
interface Lead {
  studyId: string; signature: string; title: string; date: string; topics: string[]
  url: string; bylineUrl: string; signal: string; blocker: string; status: Decision
  authors: Byline[]
  parties: { id: string; name: string; role: string; scope: string; slots: number[] }[]
  paper?: { aiUse: string; question: string; parties: (Byline & {id:string})[] }
}
interface Queue { items: Lead[]; topics: Record<string, string> }
const emit = defineEmits<{ changed: [studyId: string] }>()
const data = ref<Queue>()
const notice = ref('')
const busy = ref(false)
const error = ref('')
const tab = ref<Decision>('pending')
const labels: Record<Decision,string> = { pending: '待核实', confirmed: '本地已确认', dismissed: '已搁置' }
const query = ref('')
const need = ref('')
const missing = computed(() => data.value?.items.filter(r => r.status === 'pending' && r.blocker).length || 0)
const page = ref(1)
const pageSize = 4
const matches = computed(() => (data.value?.items || []).filter(row => row.status === tab.value &&
  (!need.value || tab.value !== 'pending' || (need.value === 'missing') === !!row.blocker) &&
  [row.title, row.studyId, ...row.parties.map(s => s.name)].join(' ').toLowerCase().includes(query.value.trim().toLowerCase())))
const pages = computed(() => Math.max(1, Math.ceil(matches.value.length / pageSize)))
const visible = computed(() => matches.value.slice((page.value - 1) * pageSize, page.value * pageSize))
const count = (status: string) => data.value?.items.filter(r => r.status === status).length || 0
const current = ref('')
const form = reactive({ topic: '', track: 'design', aiUse: '', question: '', version: '', checked: false })
const assignments = ref<Record<string, Byline>>({})
watch([query, tab, need], () => { page.value = 1; current.value = '' })
watch(page, () => { current.value = '' })
async function load() {
  busy.value = true
  error.value = ''
  try {
    data.value = await judgment<Queue>('/collaborations')
    page.value = Math.min(page.value, pages.value)
  } catch (cause) { error.value = (cause as Error).message }
  finally { busy.value = false }
}
onMounted(load)
function review(item: Lead) {
  current.value = current.value === item.studyId ? '' : item.studyId
  error.value = notice.value = ''
  Object.assign(form, { topic: item.topics[0], track: 'design', aiUse: '', question: '', version: '', checked: false })
  assignments.value = {}
}
function chooseParty(id: string) {
  if (assignments.value[id]) delete assignments.value[id]
  else assignments.value[id] = { author: '', affiliation: '' }
}
async function decide(row: Lead, status: Decision) {
  if (busy.value) return
  const parties = Object.entries(assignments.value).map(([id, value]) => ({ id, ...value }))
  const fields = status === 'confirmed' ? { ...form, version: form.version ? Number(form.version) : null, parties } : {}
  busy.value = true
  error.value = notice.value = ''
  try {
    await judgment('/collaborations', 'PUT', {
      studyId: row.studyId, signature: row.signature, previous: row.status, status, ...fields,
    })
    current.value = ''
    notice.value = status === 'confirmed' ? '已确认合作，正在重新筛选调研对象。'
      : status === 'pending' ? '已恢复到待核实。' : '已搁置，可在“已搁置”中恢复。'
    if (status === 'confirmed' || row.status === 'confirmed') emit('changed', row.studyId)
    await load()
  } catch (cause) { error.value = (cause as Error).message }
  finally { busy.value = false }
}
</script>

<template>
  <section aria-label="核对合作线索" class="min-w-0 space-y-3 rounded-lg border border-stone-200 p-4 text-sm dark:border-stone-700">
    <div class="flex flex-wrap items-baseline justify-between gap-3">
      <h3 class="font-serif text-lg font-semibold">核对合作线索</h3>
      <input type="search" v-model="query" aria-label="搜索合作线索" class="judgment-field max-w-full" placeholder="搜论文、姓名或单位">
    </div>
    <p class="leading-6">这里汇总了可能涉及 AI 的合著论文。先核实作者和单位，再读原文确认合作内容。核对结果只保存在本地，不会自动加入拜访清单。</p>
    <div class="flex flex-wrap gap-4">
      <button v-for="(label, key) in labels" :key="key" type="button" :aria-pressed="tab === key"
        class="border-b-2 py-1" :class="tab === key ? 'border-accent font-semibold text-accent' : 'border-transparent'"
        @click="tab = key">{{ label }} · {{ count(key) }}</button>
      <button type="button" class="ml-auto text-accent hover:underline" :disabled="busy" @click="load">刷新线索</button>
    </div>
    <label v-if="tab === 'pending' && missing" class="flex flex-wrap items-center gap-2">
      需要核对什么
      <select v-model="need" class="judgment-field max-w-full">
        <option value="">全部待核实</option>
        <option value="ready">核实 AI 用途和分工 · {{ count('pending') - missing }}</option>
        <option value="missing">先补署名材料 · {{ missing }}</option>
      </select>
    </label>
    <p v-if="busy" role="status">正在核对资料…</p>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error && !current" role="alert" class="text-red-600">{{ error }}</p>
    <p v-if="!busy && !error && !matches.length">当前没有符合条件的记录。</p>
    <ul class="divide-y divide-stone-200 dark:divide-stone-700">
      <li v-for="item in visible" :key="item.studyId" class="space-y-2 py-3">
        <p class="text-xs text-stone-600 dark:text-stone-300">{{ item.date }} · 线索词 {{ item.signal }}
          <span v-if="item.blocker" class="font-medium text-amber-800 dark:text-amber-300"> · {{ item.blocker }}</span>
        </p>
        <a :href="safeExternalUrl(item.url)" class="block break-words font-medium hover:underline" target="_blank" rel="noopener noreferrer">{{ item.title }} ↗</a>
        <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <button v-for="p in item.parties" :key="p.id" class="text-left text-accent hover:underline" type="button" @click="openSubject(p.id)">{{ p.name }}</button>
        </div>
        <p v-if="item.paper">{{ item.paper.aiUse }}</p>
        <div class="flex flex-wrap items-baseline gap-3">
          <button v-if="tab === 'pending' && !item.blocker" class="judgment-button" type="button" :aria-expanded="current === item.studyId" @click="review(item)">
            {{ current === item.studyId ? '收起核对' : '核实这项合作' }}</button>
          <a :href="safeExternalUrl(item.bylineUrl)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">查看原始署名 ↗</a>
          <button type="button" :disabled="busy" class="ml-auto text-accent hover:underline"
            @click="decide(item, tab === 'pending' ? 'dismissed' : 'pending')">{{ tab === 'pending' ? '暂时搁置' : tab === 'confirmed' ? '撤回确认' : '恢复核对' }}</button>
        </div>
        <form v-if="current === item.studyId" class="space-y-3 rounded bg-stone-50 p-3 dark:bg-stone-900" @submit.prevent="decide(item, 'confirmed')">
          <fieldset class="min-w-0 space-y-2">
            <legend class="font-medium">选择参与方，每方指定一位署名作者</legend>
            <p>至少选择两方。单位只写到大学的，不能据此选定某个院系。同一人的双重署名不能证明合作。</p>
            <div v-for="p in item.parties" :key="p.id" class="min-w-0">
              <label class="font-medium"><input type="checkbox" :checked="!!assignments[p.id]" :disabled="!!item.authors.length && !p.slots.length" @change="chooseParty(p.id)"> {{ p.name }}</label>
              <span v-if="item.authors.length && !p.slots.length" class="ml-1 text-xs text-amber-700 dark:text-amber-300">出版署名暂不能对应这张卡片，需补充原文或核实别名</span>
              <p class="mt-1 break-words text-xs leading-5 text-stone-600 dark:text-stone-300">{{ p.role }}</p>
              <template v-if="assignments[p.id]">
                <template v-if="item.authors.length">
                  <select v-model="assignments[p.id]" required :aria-label="p.name + '的公开署名'" class="judgment-field mt-1 block w-full max-w-full">
                    <option disabled :value="{author:'',affiliation:''}">从本篇出版记录中选择署名</option>
                    <option v-for="i in p.slots" :key="i" :value="item.authors[i]">{{ item.authors[i].author }} · {{ item.authors[i].affiliation }}</option>
                  </select>
                  <p v-if="assignments[p.id].author" class="mt-1 break-words text-xs">{{ assignments[p.id].author }} · {{ assignments[p.id].affiliation }}</p>
                </template>
                <div v-else class="mt-1 grid gap-2 sm:grid-cols-2">
                  <label>原文作者名<input v-model.trim="assignments[p.id].author" required minlength="2" maxlength="140" class="judgment-field block w-full"></label>
                  <label>原文署名单位<input v-model.trim="assignments[p.id].affiliation" required minlength="2" maxlength="360" class="judgment-field block w-full"></label>
                </div>
              </template>
            </div>
          </fieldset>
          <div class="grid gap-3 sm:grid-cols-2">
            <label>合作方向<select v-model="form.track" required class="judgment-field block w-full">
              <option value="design">用 AI 做芯片研究</option><option value="compute">为 AI 做芯片</option>
            </select></label>
            <label>这项合作适用的专题<select v-model="form.topic" required class="judgment-field block w-full">
              <option v-for="topic in item.topics" :key="topic" :value="topic">{{ data?.topics[topic] || topic }}</option>
            </select></label>
            <label v-if="item.studyId.startsWith('arxiv:')">核对的预印本版本号<input v-model="form.version" type="number" required min="1" max="999" placeholder="如第 2 版填 2" class="judgment-field block w-full"></label>
          </div>
          <label class="block">AI 在共同研究中起了什么作用
            <textarea v-model.trim="form.aiUse" required minlength="12" maxlength="360" rows="2" class="judgment-field mt-1 w-full" placeholder="写明所用的方法或模型、验证的对象和结果边界。"></textarea>
          </label>
          <label class="block">会见时建议问什么
            <input v-model.trim="form.question" required minlength="8" maxlength="240" class="judgment-field mt-1 block w-full" placeholder="围绕本篇研究提出一个可以核实的问题">
          </label>
          <label class="block"><input type="checkbox" v-model="form.checked" required> 我已核对原文、各方署名及 AI 用途，能确认实际合作。</label>
          <p class="text-xs">将按 B 级记录共同研究事实，任务指标与成果等级保持原样。</p>
          <p v-if="error" role="alert" class="text-red-600 dark:text-red-300">{{ error }}</p>
          <button class="judgment-button" type="submit" :disabled="busy || !form.checked || Object.keys(assignments).length < 2 ||
            Object.values(assignments).some(p => !p.author || !p.affiliation)">确认合作并重新筛选</button>
        </form>
      </li>
    </ul>
    <nav v-if="pages > 1" class="flex items-center justify-end gap-3" aria-label="合作线索分页">
      <button type="button" class="judgment-button" :disabled="page <= 1" @click="page--">上一页</button>
      第 {{ page }} / {{ pages }} 页
      <button type="button" class="judgment-button" :disabled="page >= pages" @click="page++">下一页</button>
    </nav>
  </section>
</template>
