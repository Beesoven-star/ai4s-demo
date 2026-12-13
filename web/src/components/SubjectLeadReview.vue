<script setup lang="ts">
import { ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { saveSubjectLead, subjectKindLabels, type SubjectLead } from '../research-subjects'

const props = defineProps<{ lead: SubjectLead }>()
const emit = defineEmits<{ saved: [id: string]; close: [] }>()
const name = ref(props.lead.name)
const alias = ref(props.lead.suggestedAlias)
const workId = ref('')
const checked = ref(false)
const saving = ref(false)
const error = ref('')

async function save() {
  const work = props.lead.evidence.find(row => row.id === workId.value)
  if (props.lead.conflict || saving.value || !checked.value || !work || !name.value.trim()) return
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
        <p class="text-xs text-stone-600 dark:text-stone-300">OpenAlex 待核对线索 · {{ subjectKindLabels[lead.kind] }}</p>
        <h2 id="subject-card-title" class="mt-1 break-words font-serif text-2xl font-bold">{{ lead.name }}</h2>
      </div>
      <button type="button" :disabled="saving" class="rounded-md border border-stone-300 px-3 py-1 text-sm dark:border-stone-700" @click="emit('close')">关闭</button>
    </header>
    <div v-if="lead.conflict" role="alert" class="rounded-md border border-amber-400 p-3 text-sm">
      <p class="font-semibold">姓名冲突 · 暂停入库</p>
      <p class="mt-1">{{ lead.conflict.note }}</p>
      <a v-if="safeExternalUrl(lead.conflict.url)" :href="safeExternalUrl(lead.conflict.url)" target="_blank" rel="noopener noreferrer"
        class="mt-1 inline-block text-accent hover:underline">核对出版方署名 ↗</a>
    </div>
    <div class="space-y-3 text-sm">
      <label class="block">主体名称
        <input v-model="name" required maxlength="160" class="mt-1 block w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
      <label class="block">别名（可选）
        <input v-model="alias" maxlength="160" class="mt-1 block w-full rounded-md border border-stone-300 bg-transparent px-3 py-2 dark:border-stone-700" />
      </label>
    </div>
    <fieldset class="space-y-3">
      <legend class="mb-2 font-semibold">选择一篇已核对的论文</legend>
      <div v-for="work in lead.evidence" :key="work.id" class="rounded-md border border-stone-200 p-3 text-sm dark:border-stone-700">
        <label class="flex items-start gap-2 font-medium">
          <input v-model="workId" type="radio" name="review-evidence" :value="work.id" class="mt-1" @change="checked = false" />
          <span>{{ work.title }}</span>
        </label>
        <p class="ml-5 mt-1 text-stone-600 dark:text-stone-300">{{ work.venue }} · {{ work.date }}<br />发表时国内署名 {{ work.affiliations.join('、') }}</p>
        <div class="ml-5 mt-1 flex flex-wrap gap-3 text-accent">
          <a :href="'https://openalex.org/' + work.id" target="_blank" rel="noopener noreferrer" class="hover:underline">OpenAlex 题录 ↗</a>
          <a v-if="work.doi && safeExternalUrl(work.doi)" :href="safeExternalUrl(work.doi)" target="_blank" rel="noopener noreferrer" class="hover:underline">DOI 原始出处 ↗</a>
        </div>
      </div>
    </fieldset>
    <label v-if="!lead.conflict" class="flex items-start gap-2 text-sm">
      <input v-model="checked" type="checkbox" class="mt-1" />
      <span>我已核对所选论文中的署名身份和单位</span>
    </label>
    <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-400">{{ error }}</p>
    <button type="submit" :disabled="!!lead.conflict || !checked || !workId || !name.trim() || saving" class="rounded-md bg-accent px-4 py-2 text-sm font-medium text-white disabled:opacity-50">
      {{ saving ? '正在入库…' : '确认入库' }}
    </button>
  </form>
</template>
