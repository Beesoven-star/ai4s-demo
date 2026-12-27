<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { openSubject } from '../research-subjects'
import { safeExternalUrl } from '../api/discovery'
import { bookError, byPerson, liveRows, people, reading, saving, setActive, visitDetails, type Saved } from '../visit-book'
import { preparePdf, saveVisitCsv } from '../visit-exports'

const route = useRoute()
const exporting = ref(false)
const error = ref('')
const groups = computed(() => byPerson(liveRows.value).map(({ id, name, items }) => {
  const who = people.value.get(id)
  return {
    id, name,
    affiliation: [who?.unit !== name && who?.unit, who?.city].filter(Boolean).join(' · '),
    items: items.map(row => ({ row, ...visitDetails(row) })),
  }
}))
const busy = computed(() => saving.value || reading.value || exporting.value || !!bookError.value)

// A direct link scrolls to the saved object without silently narrowing the export.
watch([() => route.fullPath, reading], async () => {
  if (reading.value) return
  const { person, entry, followTask } = route.query
  if (!person && !entry && !followTask) return
  const item = liveRows.value.find(i => entry ? i.key === entry : person ? i.subjectId === person : i.taskId === followTask)
  if (!item) return
  await nextTick()
  document.getElementById('visit-' + item.key)?.scrollIntoView({ block: 'center' })
}, { immediate: true })

async function remove(item: Saved) {
  if (busy.value || !window.confirm('从拜访清单移出“' + item.name + '”的这条记录？可在筛选结果中重新加入。')) return
  error.value = ''
  try { await setActive([item], false) }
  catch (e) { error.value = (e as Error).message }
}
async function download(format: 'list' | 'brief' | 'csv') {
  if (busy.value || !liveRows.value.length) return
  error.value = ''
  exporting.value = true
  try {
    const items = groups.value.flatMap(g => g.items.map(i => i.row))
    if (format === 'csv') saveVisitCsv(items)
    else await preparePdf(items, format === 'brief')
  } catch (e) { error.value = (e as Error).message || '导出失败，请重试。' }
  finally { exporting.value = false }
}
</script>

<template>
  <section id="visit-list" aria-label="拜访清单" class="space-y-4">
    <p v-if="error" role="alert" class="v-error">{{ error }}</p>
    <p v-if="!groups.length && !reading && !bookError" class="v-box v-muted">
      清单里还没有对象。到“筛选对象”中勾选想调研的人或团队，调研理由和问题会一同保存。
    </p>
    <template v-if="groups.length">
      <div class="v-row">
        <span class="v-muted">{{ groups.length }} 个对象 · {{ liveRows.length }} 条记录</span>
        <span v-if="exporting" role="status" class="v-muted">正在导出…</span>
        <div role="group" aria-label="导出清单" class="v-row v-exports">
          <button type="button" class="v-link" :disabled="busy" @click="download('list')">导出拜访清单 PDF</button>
          <button type="button" class="v-link" :disabled="busy" @click="download('brief')">会见准备材料 PDF</button>
          <button type="button" class="v-link" :disabled="busy" @click="download('csv')">清单 CSV</button>
        </div>
      </div>
      <article v-for="g in groups" :key="g.id" class="v-box" :data-person="g.id">
        <header class="v-row">
          <h3 class="v-title">
            <button type="button" class="v-link" @click="openSubject(g.id)">{{ g.name }}</button>
          </h3>
          <span v-if="g.affiliation" class="v-muted">{{ g.affiliation }}</span>
        </header>
        <section v-for="{row, title, reason, questions, sources, materials} in g.items" :key="row.key"
          :id="'visit-' + row.key" :data-entry="row.key" class="v-item">
          <div class="v-row v-muted">
            <h4 class="flex-1">{{ [row.taskTitle, title].filter(Boolean).join(' · ') }}</h4>
            <button type="button" :disabled="busy" class="hover:underline" :aria-label="'移出' + g.name + '的' + (title || row.taskTitle)"
              @click="remove(row)">移出</button>
          </div>
          <dl class="v-details">
            <dt>调研理由</dt>
            <dd>
              <p class="whitespace-pre-line">{{ reason }}</p>
              <a v-for="s in sources" :key="s.url" :href="safeExternalUrl(s.url)" class="v-source" target="_blank"
                rel="noopener noreferrer">{{ s.title }} ↗</a>
            </dd>
            <dt>具体问题</dt>
            <dd>
              <ol :class="{ 'list-decimal pl-5': questions.length > 1 }">
                <li v-for="question in questions" :key="question">{{ question }}</li>
              </ol>
            </dd>
            <template v-if="materials.length">
              <dt class="v-muted">所需材料</dt>
              <dd class="v-muted">{{ materials.join('、') }}</dd>
            </template>
          </dl>
        </section>
      </article>
    </template>
  </section>
</template>
