<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getTopicMaterials, type SubjectLinkStatus, type TopicMaterialPage } from '../api/ic-editor'
import { safeExternalUrl } from '../api/discovery'
import { openSubject } from '../research-subjects'

const props = defineProps<{ topicId: string }>()
const allAssigned = computed(() => props.topicId === 'assigned')
const selectedTopic = computed(() => !allAssigned.value && props.topicId !== 'unassigned')
const kind = ref('')
const subjectStatus = ref<SubjectLinkStatus>(allAssigned.value ? 'pending' : '')
const input = ref('')
const query = ref('')
const offset = ref(0)
const data = ref<TopicMaterialPage>()
const error = ref('')
const loading = ref(false)

watch([() => props.topicId, kind, query, subjectStatus], () => { offset.value = 0 })
watch([() => props.topicId, kind, offset, query, subjectStatus], async ([id, type, start, terms, status], _, cleanup) => {
  const controller = new AbortController()
  cleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  try {
    const result = await getTopicMaterials(id, type, start, terms, status, controller.signal)
    if (!controller.signal.aborted) data.value = result
  } catch (cause) {
    if (!controller.signal.aborted) error.value = (cause as Error).message
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <section class="my-6 space-y-3 border-t border-stone-200 pt-5 dark:border-stone-700" aria-labelledby="topic-materials-title">
    <div class="flex flex-wrap items-baseline justify-between gap-3">
      <h3 id="topic-materials-title" class="font-serif text-xl font-semibold">
        {{ allAssigned ? '库内已归类资料' : topicId === 'unassigned' ? '待归类资料' : '论文、新闻与相关主体' }}
      </h3>
      <label class="text-sm">资料类型
        <select v-model="kind" class="judgment-field"><option value="">全部</option><option value="paper">论文</option><option value="news">新闻</option></select>
      </label>
    </div>
    <form class="flex flex-wrap items-end gap-2 text-sm" @submit.prevent="query = input.trim()">
      <label v-if="topicId !== 'unassigned'">主体关联
        <select v-model="subjectStatus" class="judgment-field block">
          <option value="">全部资料</option>
          <option value="linked">已有主体</option>
          <option value="pending">主体待核对</option>
        </select>
      </label>
      <label>{{ selectedTopic ? '专题内检索' : '检索资料' }}
        <input v-model="input" maxlength="160" class="judgment-field block" placeholder="题名、来源或主体">
      </label>
      <button class="judgment-button" type="submit">查找资料</button>
    </form>
    <p v-if="loading" role="status" class="text-sm">正在读取专题资料…</p>
    <p v-else-if="error" role="alert" class="text-sm">{{ error }}</p>
    <template v-else-if="data">
      <p v-if="topicId === 'unassigned'" class="text-sm">{{ data.total }} 条资料</p>
      <p v-else class="text-sm">{{ data.subjectCoverage.linked }} 条已有主体 · {{ data.subjectCoverage.pending }} 条主体待核对<template v-if="data.subjects"> · {{ data.subjects }} 个已建档主体</template></p>
      <RouterLink v-if="selectedTopic && data.subjectCoverage.linked" :to="{ name: 'visit-screening', query: { topic: topicId } }" class="text-sm text-accent hover:underline">按这个专题筛选合作对象 →</RouterLink>
      <p v-if="!data.total" class="text-sm text-stone-500">当前条件下没有资料。</p>
      <ul class="divide-y divide-stone-200 dark:divide-stone-700">
        <li v-for="row in data.items" :key="row.id" class="space-y-1 py-3 text-sm">
          <p class="text-xs text-stone-500">{{ row.kind === 'paper' ? '论文' : '新闻' }} · {{ row.source }}<template v-if="row.date"> · {{ row.date }}</template></p>
          <RouterLink v-if="row.inLibrary" :to="{ name: 'discover-detail', params: { id: row.id }, query: { from: $route.path } }" class="font-medium text-accent hover:underline">{{ row.title }}</RouterLink>
          <a v-else :href="safeExternalUrl(row.url)" target="_blank" rel="noopener noreferrer" class="font-medium text-accent hover:underline">{{ row.title }} ↗</a>
          <p v-if="row.assignments.find(topic => topic.id === topicId)?.terms.length" class="text-xs text-stone-500">对应依据 {{ row.assignments.find(topic => topic.id === topicId)?.terms.join('、') }}</p>
          <p v-if="allAssigned" class="flex flex-wrap gap-x-3 gap-y-1 text-xs">
            <RouterLink v-for="topic in row.assignments" :key="topic.id"
              :to="{ name: 'ic-technology-topic', params: { topicId: topic.id } }" class="text-accent hover:underline">{{ topic.name }}</RouterLink>
          </p>
          <ul v-if="row.subjects.length" class="flex flex-wrap gap-x-3 gap-y-1 pt-1">
            <li v-for="subject in row.subjects" :key="subject.id" :title="subject.role">
              <button type="button" class="text-accent hover:underline" @click="openSubject(subject.id)">{{ subject.name }}</button>
            </li>
          </ul>
          <p v-else class="text-xs text-stone-500">主体归属待核对</p>
          <RouterLink v-if="row.subjects.length" :to="{ name: 'visit-screening', query: { topic: selectedTopic ? topicId : undefined, material: row.id } }"
            class="inline-block text-xs text-accent hover:underline">按这条资料筛选合作对象 →</RouterLink>
        </li>
      </ul>
      <div v-if="data.total > 20" class="flex gap-3 text-sm">
        <button :disabled="offset === 0" class="judgment-button" @click="offset -= 20">上一页</button>
        <button :disabled="offset + 20 >= data.total" class="judgment-button" @click="offset += 20">下一页</button>
      </div>
    </template>
  </section>
</template>
