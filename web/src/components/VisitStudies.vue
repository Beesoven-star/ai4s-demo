<script setup lang="ts">
import { ref } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { gradeLabel, contactLabels, visitForStudy, type Visit, type visitStudies } from '../ic-judgment'
import { openSubject } from '../research-subjects'
import { IS_STATIC } from '../static-mode'

const props = defineProps<{ studies: ReturnType<typeof visitStudies>; selected: Record<string, Visit> }>()
const emit = defineEmits<{ toggle: [row: Visit] }>()
const page = ref(1)
const size = 5
function step(delta: number) {
  page.value += delta
  document.getElementById('visits-priority')?.scrollIntoView({ block: 'start' })
}
</script>

<template>
  <p class="my-3 text-sm text-stone-600 dark:text-stone-300">每项研究只列一次。勾选同一研究下的多方，可一起准备会见材料。清单中每个对象只保留一份。</p>
  <ul class="divide-y divide-stone-200 text-sm dark:divide-stone-700">
    <li v-for="{ key, source, subjects } in props.studies.slice((page-1)*size, page*size)" :key="key" class="space-y-2 py-4">
      <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-xs text-stone-600 dark:text-stone-300">
        <strong v-if="source.trackName" class="text-teal-700 dark:text-teal-300">{{ source.trackName }}</strong>
        <span>{{ key.startsWith('arxiv:') ? '预印本' : key.startsWith('doi:') ? '已发表论文' : '合作记录' }} · {{ gradeLabel(source.grade) }}</span>
        <span>{{ source.date }}</span>
        <a v-if="safeExternalUrl(source.bylineUrl)" :href="safeExternalUrl(source.bylineUrl)" target="_blank"
          class="text-accent hover:underline" rel="noopener noreferrer">核对作者和单位 ↗</a>
      </div>
      <p v-if="source.aiUse" class="font-medium leading-6">{{ source.aiUse }}</p>
      <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank"
        class="block break-words text-accent hover:underline" rel="noopener noreferrer">{{ source.title }} ↗</a>
      <ul class="space-y-1 rounded-md bg-stone-50 px-3 py-2 dark:bg-stone-900">
        <li v-for="row in subjects" :key="row.id" class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 py-1">
          <div class="min-w-0 flex-1 basis-64">
            <button type="button" class="text-left font-medium hover:underline" @click="openSubject(row.id)">{{ row.name }}</button>
            <span class="ml-2 text-xs">{{ [source.parties?.find(p => p.id === row.id && p.author !== row.name)?.author, row.city,
              !IS_STATIC && contactLabels[row.contact.status]].filter(Boolean).join(' · ') }}</span>
          </div>
          <label><input type="checkbox" :checked="!!selected[row.id]" :aria-label="'将' + row.name + '加入拜访清单'"
            @change="emit('toggle', visitForStudy(row, source))"> {{ selected[row.id] ? '已在清单' : '加入拜访清单' }}</label>
        </li>
      </ul>
      <p v-if="source.question" class="leading-6"><strong>建议问</strong>　{{ source.question }}</p>
      <details v-if="source.parties?.length" class="text-xs leading-5 text-stone-600 dark:text-stone-300">
        <summary class="cursor-pointer">查看完整署名依据</summary>
        <p v-for="p in source.parties" :key="p.id">{{ p.name }} · {{ p.author }}（{{ p.affiliation }}）</p>
        <p>只核实公开合作。署名顺序不能证明负责人身份，具体分工和指标需另行确认。</p>
      </details>
    </li>
  </ul>
  <nav v-if="studies.length > size" class="flex items-center justify-end gap-3 text-sm" aria-label="合作研究分页">
    <button type="button" class="judgment-button" :disabled="page <= 1" @click="step(-1)">上一页</button>
    第 {{ page }} / {{ Math.ceil(studies.length / size) }} 页
    <button type="button" class="judgment-button" :disabled="page * size >= studies.length" @click="step(1)">下一页</button>
  </nav>
</template>
