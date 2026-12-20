<script setup lang="ts">
import { safeExternalUrl } from '../api/discovery'
import { gradeLabel, type Evidence } from '../ic-judgment'

defineProps<{ sources: Evidence[] }>()
</script>

<template>
  <ul v-if="sources.length" class="space-y-1 text-sm">
    <li v-for="source in sources" :key="source.url + source.title" class="break-words">
      <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer"
        class="text-accent hover:underline">{{ source.title }} ↗</a>
      <span v-else>{{ source.title }}</span>
      <span v-if="source.grade" class="ml-2 text-xs">{{ gradeLabel(source.grade) }}</span>
      <template v-if="source.studyId && source.parties">
        <p class="mt-1"><strong>{{ source.trackName }}</strong> · {{ source.aiUse }}</p>
        <p class="mt-1 text-xs text-stone-600 dark:text-stone-300">
          {{ source.studyId.startsWith('arxiv:') ? '预印本' : '已发表论文' }} · {{ source.date }}
          <a v-if="safeExternalUrl(source.bylineUrl)" :href="safeExternalUrl(source.bylineUrl)" class="ml-2 text-accent hover:underline"
            target="_blank" rel="noopener noreferrer">核对作者和单位 ↗</a>
        </p>
        <ul class="my-1 text-xs leading-5">
          <li v-for="p in source.parties" :key="p.id">{{ p.name }} · {{ p.author }}（{{ p.affiliation }}）</li>
        </ul>
      </template>
    </li>
  </ul>
</template>
