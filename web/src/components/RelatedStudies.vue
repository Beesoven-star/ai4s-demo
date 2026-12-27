<script setup lang="ts">
import { safeExternalUrl } from '../api/discovery'
import { sizeLabel, type CollectedWork } from '../work-evidence'
import PaperEvidence from './PaperEvidence.vue'

defineProps<{ record: CollectedWork }>()
</script>

<template>
  <div v-if="record.projectPapers?.length || record.contributionIndex?.length"
    class="my-2 min-w-0 space-y-2 border-l-2 border-teal-600/50 pl-3 text-xs leading-5 [overflow-wrap:anywhere]">
    <details v-if="record.projectPapers?.length" class="project-studies">
      <summary class="cursor-pointer font-medium text-teal-800 dark:text-teal-300">
        项目引用 {{ record.projectPapers.length }} 篇论文 · 可读 {{ record.projectPapers.filter(p => p.document).length }} 篇
      </summary>
      <p class="mt-1 text-stone-600 dark:text-stone-400">单独核对引用关系，未计作登记成果本身的正文或验收材料。</p>
      <section v-for="p in record.projectPapers" :key="p.doi" class="mt-2">
        <b>{{ p.title }}</b>
        <div class="flex flex-wrap gap-x-3 font-medium text-teal-800 dark:text-teal-300">
          <a v-if="safeExternalUrl(p.source)" :href="safeExternalUrl(p.source)" target="_blank" rel="noopener noreferrer">
            {{ p.reviewedOn ? '机构报道' : '引用位置' }} ↗
          </a>
          <a v-if="safeExternalUrl(p.catalogue)" :href="safeExternalUrl(p.catalogue)" target="_blank" rel="noopener noreferrer">项目论文目录 ↗</a>
          <a v-if="safeExternalUrl(p.landing)" :href="safeExternalUrl(p.landing)" target="_blank" rel="noopener noreferrer">出版页 ↗</a>
          <a v-if="safeExternalUrl(p.articleUrl)" :href="safeExternalUrl(p.articleUrl)" target="_blank" rel="noopener noreferrer">原文 {{ p.total }} 页 ↗</a>
          <PaperEvidence v-if="p.document" :document-id="p.document">查看原文证据 →</PaperEvidence>
        </div>
        <p v-if="p.document && p.pages?.length">{{ p.marker }} 见第 {{ p.pages.join('、') }} 页</p>
        <p v-else>已核题录，尚未取得正文。</p>
        <div v-for="a in p.archives" :key="a.doi" class="mt-1 rounded bg-stone-100 px-2 py-1 dark:bg-stone-900">
          <a v-if="safeExternalUrl(a.url)" class="font-medium text-teal-800 dark:text-teal-300"
            :href="safeExternalUrl(a.url)" target="_blank" rel="noopener noreferrer">
            第 {{ a.page }} 页实验归档 · {{ a.doi }} ↗
          </a>
          <p v-for="f in a.files" :key="f.name">
            {{ f.name }} · {{ sizeLabel(f.size) }} · {{ f.state === 'checked' ? '文件完整性已核，未运行' : '仅核目录' }}
          </p>
        </div>
      </section>
    </details>
    <details v-for="n in record.contributionIndex" :key="n.doi" class="credit-preview">
      <summary class="cursor-pointer font-medium text-teal-800 dark:text-teal-300">出版页补充核对 · {{ n.people.length }} 人</summary>
      <p class="mt-1">{{ n.project ? '项目相关论文' : '登记论文' }} · {{ n.title }}</p>
      <p class="text-stone-600 dark:text-stone-400">
        {{ n.reviewedOn }} 据出版页可见的贡献声明整理，可能不完整。未计入自动提取的分工人数，不能推定具体实验或项目责任。
      </p>
      <a v-if="safeExternalUrl(n.url)" class="font-medium text-teal-800 dark:text-teal-300"
        :href="safeExternalUrl(n.url)" target="_blank" rel="noopener noreferrer">核对 CRediT 声明 ↗</a>
      <p v-for="person in n.people" :key="person.name"><b>{{ person.name }}</b>　{{ person.roles.join('、') }}</p>
    </details>
  </div>
</template>
