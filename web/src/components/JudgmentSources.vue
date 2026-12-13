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
    </li>
  </ul>
</template>
