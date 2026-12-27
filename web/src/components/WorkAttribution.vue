<script setup lang="ts">
import { computed } from 'vue'
import type { WorkAttribution } from '../ic-judgment'
import { safeExternalUrl } from '../api/discovery'

const props = defineProps<{ proof: WorkAttribution; subject?: string }>()
const people = computed(() => props.proof.people.filter(p => p.contact || p.name !== props.subject)
  .sort((a, b) => Number(!!b.contact) - Number(!!a.contact)).slice(0, 4))
const statements = computed(() => {
  const groups = new Map<string, { role: string; quote: string; url: string; page?: number; names: string[] }>()
  for (const r of props.proof.roles) {
    if (!r.execution || !safeExternalUrl(r.url)) continue
    const key = JSON.stringify([r.role, r.url, r.page, r.quote])
    const group = groups.get(key) ?? { ...r, names: [] as string[] }
    if (!group.names.includes(r.name)) group.names.push(r.name)
    groups.set(key, group)
  }
  return [...groups.values()].slice(0, 3)
})
</script>

<template>
  <div v-if="statements.length || people.length || proof.projectEvidence" class="work-attribution space-y-1 break-words text-sm leading-6 text-stone-700 dark:text-stone-300">
    <p v-if="proof.projectEvidence && safeExternalUrl(proof.projectEvidence.url)">
      <a :href="safeExternalUrl(proof.projectEvidence.catalogue)" target="_blank" rel="noopener noreferrer" class="hover:underline">项目引用 ↗</a>　
      <a :href="safeExternalUrl(proof.projectEvidence.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline" :title="proof.projectEvidence.quote">
        {{ proof.projectEvidence.marker }} · 论文{{ proof.projectEvidence.location }} ↗</a>　仅作方法参考
    </p>
    <p v-for="s in statements" :key="s.quote + s.url + s.role">
      <strong>论文分工　</strong>{{ s.names.join('、') }}　{{ s.role }}
      <a :href="safeExternalUrl(s.url)" :title="s.quote" class="ml-1 text-accent hover:underline" target="_blank" rel="noopener noreferrer">
        {{ s.page ? '原文第 ' + s.page + ' 页' : '贡献声明' }} ↗
      </a>
    </p>
    <p v-if="people.length">
      <strong>关联作者　</strong>
      <template v-for="(p, i) in people" :key="p.id">
        <span v-if="i">、</span>{{ p.name }}<a v-if="p.contact && p.contact.name !== subject && safeExternalUrl(p.contact.url)"
          :href="safeExternalUrl(p.contact.url)" :title="'联系单位核对日期 ' + p.contact.reviewed"
          class="text-accent hover:underline" target="_blank" rel="noopener noreferrer">（{{ p.contact.name }} ↗）</a>
      </template>
      <span v-if="!statements.length" class="text-xs">　具体实验分工待核</span>
    </p>
  </div>
</template>
