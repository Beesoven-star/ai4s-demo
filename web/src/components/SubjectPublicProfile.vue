<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import { IS_STATIC } from '../static-mode'
import { checkPublicSubject, findSubject, openSubject, orderedProjects, publicSummary, refreshSubjects, selectedProjectQuery, selectedSubject } from '../research-subjects'
import type { PublicProject } from '../research-subjects'

const profile = computed(() => selectedSubject.value?.publicProfile)
const perPage = 4
const page = ref(0)
const projects = computed(() => orderedProjects(profile.value?.projects, selectedProjectQuery.value ?? '')
  .map(row => row.project))
const pages = computed(() => Math.ceil(projects.value.length / perPage))
const visibleProjects = computed(() => projects.value.slice(page.value * perPage, (page.value + 1) * perPage))
watch(() => selectedSubject.value?.id, () => { page.value = 0 })
watch(pages, count => { page.value = Math.min(page.value, Math.max(0, count - 1)) })

function attribution(project: PublicProject) {
  if (!project.awardKey) return project.role
  const side = project.side ?? ''
  const lead = project.leadRole ?? '项目负责人'
  if (project.role === '承担') {
    return side + '承担单位' + (project.principal ? ' · ' + lead + ' ' + project.principal : '')
  }
  return side + lead + (project.host ? ' · ' + project.host : '')
}
const receipt = computed(() => selectedSubject.value?.publicCheck)
const cached = computed(() => receipt.value && Date.parse(receipt.value.expires) > Date.now())
const pending = ref(false)
const error = ref('')
const reads = computed(() => Object.entries(receipt.value?.network.requests ?? {})
  .map(([label, n]) => label + ' ' + n + ' 次').join('，'))
const failed = computed(() => Object.values(receipt.value?.network.failed ?? {}).reduce((n, count) => n + count, 0))

async function check() {
  const id = selectedSubject.value?.id
  if (!id || pending.value) return
  pending.value = true
  error.value = ''
  try {
    await checkPublicSubject(id)
    await refreshSubjects()
    if (id === selectedSubject.value?.id && findSubject(id)) openSubject(id, selectedProjectQuery.value)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '暂无法核对公开资料'
  } finally {
    pending.value = false
  }
}
</script>

<template>
  <details v-if="profile || !IS_STATIC" :open="selectedProjectQuery !== null" class="group rounded-md border border-stone-200 text-sm leading-6 dark:border-stone-700">
    <summary class="flex cursor-pointer list-none flex-wrap items-center gap-x-3 gap-y-1 px-3 py-3 hover:text-accent">
      <span class="font-semibold">公开资料</span>
      <span class="text-xs text-stone-600 dark:text-stone-300">{{ receipt?.blocked && !projects.length ? '身份待核' :
        publicSummary(profile) || (pending ? '正在核对…' : receipt ? '暂无可补充资料' : '可联网核对') }}</span>
      <span aria-hidden="true" class="ml-auto text-lg text-stone-500 group-open:rotate-90">›</span>
    </summary>
    <div class="mx-3 space-y-4 border-t border-stone-200 py-3 [overflow-wrap:anywhere] dark:border-stone-700">
      <p v-if="receipt?.blocked && selectedSubject?.leadReview?.issue === '单位待核' && projects.some(p => p.awardKey)"
         class="text-xs leading-5 text-stone-600 dark:text-stone-300">以下项目依据公开的承担单位名单独立核实。</p>
      <p v-else-if="receipt?.warnings?.length" class="text-xs leading-5 text-amber-800 dark:text-amber-300"><span v-if="projects.length">上次核对主页与论文时，</span>{{ receipt.warnings.join('。') }}。</p>
      <section v-if="profile?.sites.length">
        <ul class="space-y-2">
          <li v-for="site in profile.sites" :key="site.url">
            <a :href="safeExternalUrl(site.url)" target="_blank" rel="noopener noreferrer" class="font-medium text-accent hover:underline">
              {{ site.kind }} · {{ site.title.split('--')[0].split('|')[0].trim().slice(0, 42) }} ↗
            </a>
            <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">{{ site.basis }}
              <a v-if="site.via" :href="safeExternalUrl(site.via)" target="_blank" rel="noopener noreferrer" class="underline">来源</a>
              <a v-if="site.memberUrl" :href="safeExternalUrl(site.memberUrl)" target="_blank" rel="noopener noreferrer" class="ml-1 underline">成员页</a>
            </p>
          </li>
        </ul>
      </section>
      <section v-if="projects.length">
        <div class="flex flex-wrap items-baseline justify-between gap-2">
          <h3 class="font-semibold">科研项目 <span class="font-normal text-stone-500">{{ projects.length }}</span></h3>
          <nav v-if="pages > 1" aria-label="科研项目分页" class="flex items-center gap-3 text-xs">
            <button type="button" :disabled="page === 0" class="hover:underline disabled:opacity-40" @click="page--">上一页</button>
            <span aria-live="polite">{{ page + 1 }} / {{ pages }}</span>
            <button type="button" :disabled="page + 1 === pages" class="hover:underline disabled:opacity-40" @click="page++">下一页</button>
          </nav>
        </div>
        <ul class="mt-1 divide-y divide-stone-200 dark:divide-stone-700">
          <li v-for="project in visibleProjects" :key="project.awardKey ?? project.title + project.period" class="py-2 last:pb-0">
            <a :href="safeExternalUrl(project.source)" target="_blank" rel="noopener noreferrer"
              :title="project.basis" class="font-medium hover:text-accent hover:underline">{{ project.title }} ↗</a>
            <p class="text-xs leading-5">
              <span :class="project.role.includes('未说明') ? 'text-stone-600 dark:text-stone-300' : 'text-teal-700 dark:text-teal-300'">{{ attribution(project) }}</span>
              <span v-if="project.approvedYear"> · {{ project.approvedYear }} 年批准</span>
              <span v-if="project.period"> · {{ project.approvedYear ? '实施期 ' : '' }}{{ project.period }}</span>
            </p>
            <p class="text-xs leading-5 text-stone-600 dark:text-stone-400">
              {{ project.sponsor }}<span v-if="project.grantId"> · {{ project.grantId }}</span>
              <span v-else-if="project.awardKey"> · 校方资料未列编号</span>
              <span v-if="project.authority === 'corroborated'"> · 公开索引交叉核对</span>
              <a v-if="project.authority === 'corroborated' && project.otherSources?.[0]"
                :href="safeExternalUrl(project.otherSources[0])" target="_blank" rel="noopener noreferrer"
                class="ml-1 underline underline-offset-2">另一份公开索引</a>
            </p>
          </li>
        </ul>
      </section>
      <section v-if="profile?.papers.length">
        <h3 class="font-semibold">补充的署名论文</h3>
        <ul class="mt-2 space-y-2">
          <li v-for="paper in profile.papers" :key="paper.url">
            <a :href="safeExternalUrl(paper.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ paper.title }} ↗</a>
          </li>
        </ul>
      </section>
      <section v-if="profile?.notices.length">
        <h3 class="font-semibold">官网公布的论文</h3>
        <p class="text-xs text-stone-600 dark:text-stone-400">已核对官网公告，出版记录仍待确认。</p>
        <ul class="mt-1 space-y-2">
          <li v-for="item in profile.notices" :key="item.title">
            <a :href="safeExternalUrl(item.source)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">{{ item.title }} ↗</a>
          </li>
        </ul>
      </section>
      <div v-if="receipt" class="text-xs leading-5 text-stone-600 dark:text-stone-400">
        <p>上次主页与论文核对 {{ receipt.checked.slice(0, 10) }}<template v-if="!receipt.blocked">，查阅 {{ receipt.stats.pages }} 个网页，交叉核对 {{ receipt.stats.checked }} 篇论文。</template></p>
        <p v-if="reads">{{ reads }}<template v-if="failed">，其中 {{ failed }} 次未成功</template>。</p>
        <p v-if="receipt.usage.calls">卡片复核 · {{ receipt.model }} · {{ receipt.usage.calls }} 次调用 · {{ receipt.usage.total_tokens == null ? '未返回用量' : receipt.usage.total_tokens.toLocaleString() + ' tokens' }}</p>
        <p v-if="receipt.reviewedOffline">部分补查论文已按题名、摘要和作者署名离线复核。</p>
        <p v-if="receipt.stats.inserted">另有 {{ receipt.stats.inserted }} 篇新入库论文，文库生成阅读要点的用量单独计算。</p>
        <p v-if="receipt.network.openAlexUsd">OpenAlex 额度用量 {{ receipt.network.openAlexUsd }} 美元{{ receipt.network.unpriced ? '，部分请求未返回用量' : '' }}</p>
        <p v-if="cached && !receipt.blocked">近期已核对，重复查看不调用模型。</p>
      </div>
      <div v-if="!IS_STATIC && (!cached || pending)">
        <p class="mb-2 text-xs leading-5 text-stone-600 dark:text-stone-400">沿署名和来源核对主页、项目与论文，核实后补入。仅发送公开科研材料，卡片复核和文库阅读分别计量。</p>
        <button type="button" class="judgment-button" :disabled="pending" @click="check">{{ pending ? '正在联网核对…' : '联网核对这张卡片' }}</button>
      </div>
      <p v-if="error" role="alert" class="text-sm text-red-700 dark:text-red-300">{{ error }}</p>
    </div>
  </details>
</template>
