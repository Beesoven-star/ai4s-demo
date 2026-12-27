<script setup lang="ts">
import { computed } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { category, groupDeclarations, labels, sizeLabel, type Declaration, type PublicMaterial } from '../work-evidence'
const props = defineProps<{ assets?: PublicMaterial[]; declarations?: Declaration[] }>()
const people = computed(() => groupDeclarations(props.declarations ?? []))
const files = computed(() => {
  const verified = new Set((props.assets ?? []).filter(a => a.state === 'verified').map(a => a.kind))
  return (props.assets ?? []).filter(a => a.kind !== 'structured' && !(a.state === 'landing' && verified.has(a.kind)))
})
function refUrl(r: Declaration) {
  return safeExternalUrl(r.page ? r.url + '#page=' + r.page : r.url)
}
</script>

<template>
  <div v-if="files.length || people.length" class="material-files mt-3 grid gap-2 text-sm leading-6">
    <section v-if="files.length">
      <h4 class="font-semibold">附件与来源</h4>
      <div v-for="a in files" :key="a.sha + a.kind + a.source" class="mt-2 border-l-2 border-stone-300 pl-3 dark:border-stone-600">
        <div class="flex flex-wrap items-baseline gap-x-3">
          <a v-if="safeExternalUrl(a.source || a.url)" :href="safeExternalUrl(a.source || a.url)"
            target="_blank" rel="noopener noreferrer">{{ a.title || category[a.kind] || '相关材料' }} ↗</a>
          <span class="text-xs">{{ labels[a.state] || a.state }}</span>
          <a v-if="a.publicationUrl && safeExternalUrl(a.publicationUrl)" :href="safeExternalUrl(a.publicationUrl)"
            target="_blank" rel="noopener noreferrer">查看同题名论文 ↗</a>
          <span v-if="a.state === 'verified'" class="text-xs">{{ (a.package || a.format).toUpperCase() }} · {{ sizeLabel(a.size) }}</span>
          <span v-if="a.package === 'archive'" class="text-xs">包内 {{ a.files }} 份文件，其中 {{ a.dataFiles }} 份为数据格式</span>
        </div>
        <p v-if="a.sheets" class="text-xs">{{ a.sheets }} 张工作表<span v-if="a.range"> · sheet1 标注范围 {{ a.range }}</span></p>
        <details v-if="a.state === 'verified' && a.entries?.length" class="mt-1">
          <summary class="cursor-pointer">查看包内数据目录 · {{ a.entries.length }} / {{ a.dataFiles }}</summary>
          <p class="mt-1 text-xs">仅列文件名、大小和表格标注范围。未读取公式或认定实验值。最多显示 80 份。</p>
          <ul class="mt-2 max-h-64 overflow-y-auto text-xs leading-5">
            <li v-for="v in a.entries" :key="v.name" class="mb-2">
              <b>{{ v.name }}</b> · {{ sizeLabel(v.size) }}
              <span v-if="v.sheets"> · {{ v.sheets }} 张工作表</span>
              <span v-if="v.range"> · sheet1 {{ v.range }}</span>
            </li>
          </ul>
        </details>
        <p v-if="a.conclusion || a.excerpt">{{ a.conclusion || a.excerpt }}</p>
        <details v-if="a.excerpts?.length" class="mt-1">
          <summary class="cursor-pointer">补充文件原文 · {{ a.excerpts.length }} 条</summary>
          <div v-for="(v, idx) in a.excerpts" :key="idx" class="mt-2">
            <a v-if="v.page && safeExternalUrl(a.url)" :href="safeExternalUrl(a.url + '#page=' + v.page)"
              target="_blank" rel="noopener noreferrer">第 {{ v.page }} 页 ↗</a>
            <span v-if="v.kind === 'caption'"> 图表说明，供复核</span>
            <p>{{ v.quote }}</p>
          </div>
        </details>
        <p v-if="a.state === 'verified'" class="text-xs text-stone-500 dark:text-stone-400" :title="a.sha">
          SHA-256　{{ a.sha.slice(0, 16) }}…
        </p>
      </div>
    </section>
    <section v-if="people.length" class="mt-2">
      <h4 class="font-semibold">个人分工原文 · {{ people.length }} 人</h4>
      <p class="text-xs text-stone-600 dark:text-stone-400">文中明确列出的职责。撰写与经费支持不能证明负责实验，也不能据此推定整支队伍的分工。</p>
      <details v-for="g in people" :key="g.name" class="mt-2">
        <summary class="cursor-pointer"><b>{{ g.name }}</b>　{{ g.roles.join('、') }}</summary>
        <div v-for="v in g.entries" :key="v.url + v.quote" class="my-1 pl-3">
          <a v-if="refUrl(v)" :href="refUrl(v)" target="_blank" rel="noopener noreferrer">
            {{ v.page ? (v.via === 'declaration' ? '附件第 ' : '论文第 ') + v.page + ' 页' : v.via === 'xml' ? '出版方贡献声明' : '原始声明' }} ↗
          </a>　{{ v.quote }}
        </div>
      </details>
    </section>
  </div>
</template>

<style scoped>
.material-files { overflow-wrap: anywhere; }
.material-files a { font-weight: 550; text-decoration: underline; text-underline-offset: 3px; }
</style>
