<script setup lang="ts">
import { computed, ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { findSubject, leadStatusLabel, openSubject, saveSubjectLead, subjectKindLabels, type SubjectLead } from '../research-subjects'

const props = defineProps<{ lead: SubjectLead }>()
const emit = defineEmits<{ saved: [id: string]; close: [] }>()
const name = ref(props.lead.name)
const alias = ref(props.lead.suggestedAlias)
const workId = ref('')
const checked = ref(false)
const saving = ref(false)
const error = ref('')
const existing = computed(() => findSubject(props.lead.subjectId || ''))
const comparisons = computed(() => (props.lead.review?.candidates ?? []).flatMap(id => {
  const card = findSubject(id)
  return card ? [card] : []
}))
function disputed(id: string) {
  const check = props.lead.checks?.[id]
  return Boolean(check?.issue || check?.risk)
}
const selectable = computed(() => !props.lead.conflict && !props.lead.review?.locked &&
  (!props.lead.subjectId || existing.value?.recordBasis === 'bibliographic') &&
  props.lead.evidence.some(work => !disputed(work.id)))
const editing = ref(!props.lead.review)

async function save() {
  const work = props.lead.evidence.find(row => row.id === workId.value)
  if (!selectable.value || !editing.value || saving.value || !checked.value || !work ||
      disputed(work.id) || !name.value.trim()) return
  saving.value = true
  error.value = ''
  try {
    const subject = await saveSubjectLead(props.lead.id, work, name.value, alias.value)
    emit('saved', subject.id)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '入库失败，请重试'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form class="space-y-5 p-5 sm:p-7" @submit.prevent="save">
    <header class="flex items-start justify-between gap-3">
      <div>
        <p class="text-xs text-stone-600 dark:text-stone-300">{{ leadStatusLabel(lead) }} · {{ subjectKindLabels[lead.kind] }}</p>
        <h2 id="subject-card-title" class="mt-1 break-words font-serif text-2xl font-bold">{{ lead.name }}</h2>
      </div>
      <button type="button" :disabled="saving" class="rounded-md border border-stone-300 px-3 py-1 text-sm dark:border-stone-700" @click="emit('close')">关闭</button>
    </header>
    <section v-if="lead.review" class="space-y-2 text-sm leading-6">
      <p v-if="!lead.conflict" :class="lead.status === 'pending' ? 'text-amber-800 dark:text-amber-300' : ''">{{ lead.review.note }}</p>
      <p class="text-xs text-stone-600 dark:text-stone-300">
        {{ lead.review.checkedOn }} 核对 {{ lead.review.checked }} 篇，其中 {{ lead.review.matched }} 篇的署名和单位相符。
        <a v-if="lead.review.ror && safeExternalUrl(lead.review.ror)" :href="safeExternalUrl(lead.review.ror)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">机构登记 ↗</a>
      </p>
      <p v-if="lead.review.related?.length" class="break-words text-xs leading-5 text-stone-600 dark:text-stone-300">
        本条编号 {{ lead.id }}，{{ lead.issue === '同名待辨' ? '同名记录' : '同一 ORCID 对应的其他记录' }}
        {{ lead.review.related.slice(0, 3).join('、') }}<span v-if="lead.review.related.length > 3">等 {{ lead.review.related.length }} 条</span>。
      </p>
      <button v-if="existing" type="button" class="text-accent hover:underline" @click="openSubject(existing.id)">查看卡片「{{ existing.name }}」</button>
      <template v-else-if="!lead.subjectId">
        <button v-for="card in comparisons" :key="card.id" type="button" class="block text-accent hover:underline" @click="openSubject(card.id)">
          对照同名卡片「{{ card.name }}」
        </button>
      </template>
    </section>
    <div v-if="lead.conflict" role="alert" class="rounded-md border border-amber-400 p-3 text-sm">
      <p class="font-semibold">姓名冲突 · 暂停入库</p>
      <p class="mt-1">{{ lead.conflict.note }}</p>
      <a v-if="safeExternalUrl(lead.conflict.url)" :href="safeExternalUrl(lead.conflict.url)" target="_blank" rel="noopener noreferrer"
        class="mt-1 inline-block text-accent hover:underline">核对出版方署名 ↗</a>
    </div>
    <button v-if="selectable && !editing" type="button" class="judgment-button text-sm" @click="editing = true">
      {{ existing ? '人工复核署名卡' : '人工核对并建档' }}
    </button>
    <div v-if="selectable && editing" class="space-y-3 text-sm">
      <label class="block">主体名称
        <input v-model="name" required maxlength="160" class="mt-1 block w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
      <label class="block">别名（可选）
        <input v-model="alias" maxlength="160" class="mt-1 block w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
    </div>
    <fieldset class="space-y-3">
      <legend class="mb-2 font-semibold">{{ selectable && editing ? '选择一篇已核对的论文' : '论文依据' }}</legend>
      <p v-if="lead.review && lead.review.checked > lead.evidence.length" class="text-xs text-stone-500">这里显示 {{ lead.evidence.length }} 篇，优先列出有疑点的论文。</p>
      <div v-for="work in lead.evidence" :key="work.id" class="rounded-md border border-stone-200 p-3 text-sm dark:border-stone-700">
        <label class="flex items-start gap-2 font-medium">
          <input v-if="selectable && editing" v-model="workId" type="radio" name="review-evidence" :value="work.id" class="mt-1" :disabled="disputed(work.id)" @change="checked = false" />
          <span>{{ work.title }}</span>
        </label>
        <p class="mt-2 text-xs leading-5 text-stone-600 dark:text-stone-300">{{ work.venue }} · {{ work.date }}<br />索引单位　{{ work.affiliations.join('、') }}</p>
        <template v-if="lead.checks?.[work.id]">
          <p v-if="lead.checks[work.id].name" class="mt-2 break-words text-xs leading-5">
            {{ lead.kind === 'person' ? '论文署名' : '出版记录中的署名示例' }}　{{ lead.checks[work.id].name }}
            <span v-if="lead.checks[work.id].affiliations.length" class="block">{{ lead.checks[work.id].affiliations.join('、') }}</span>
          </p>
          <p v-if="lead.checks[work.id].issue || lead.checks[work.id].risk" class="mt-2 text-xs text-amber-800 dark:text-amber-300">
            {{ [lead.checks[work.id].issue, lead.checks[work.id].risk].filter(Boolean).join('。') }}
          </p>
        </template>
        <div class="mt-3 flex flex-wrap gap-x-4 gap-y-2 text-xs text-accent">
          <a :href="'https://openalex.org/' + work.id" target="_blank" rel="noopener noreferrer" class="hover:underline">OpenAlex 题录 ↗</a>
          <a v-if="work.doi && safeExternalUrl(work.doi)" :href="safeExternalUrl(work.doi)" target="_blank" rel="noopener noreferrer" class="hover:underline">DOI 原始出处 ↗</a>
          <a v-if="lead.review && work.doi?.startsWith('https://doi.org/')" :href="'https://api.crossref.org/works/' + work.doi.slice(16)" target="_blank" rel="noopener noreferrer" class="hover:underline">出版记录 ↗</a>
          <a v-if="lead.checks?.[work.id]?.orcid" :href="'https://orcid.org/' + lead.checks[work.id].orcid" target="_blank" rel="noopener noreferrer" class="hover:underline">
            ORCID {{ lead.checks[work.id].orcid }}{{ lead.checks[work.id].listed ? '（已列出该论文）' : '' }} ↗
          </a>
        </div>
      </div>
    </fieldset>
    <label v-if="selectable && editing" class="flex items-start gap-2 text-sm">
      <input v-model="checked" type="checkbox" class="mt-1" />
      <span>我已核对所选论文中的署名身份和单位</span>
    </label>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}</p>
    <button v-if="selectable && editing" type="submit" :disabled="!checked || !workId || !name.trim() || saving" class="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
      {{ saving ? '正在入库…' : '确认入库' }}
    </button>
  </form>
</template>
