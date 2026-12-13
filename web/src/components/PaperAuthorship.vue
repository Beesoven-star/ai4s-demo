<script setup lang="ts">
import { computed } from 'vue'
import { safeExternalUrl } from '../api/discovery'
import type { DiscoveryItem, PaperAuthor } from '../discovery-types'
import SubjectName from './SubjectName.vue'

const props = defineProps<{ item: DiscoveryItem }>()
const authors = computed<PaperAuthor[]>(() => props.item.authorships?.length
  ? props.item.authorships
  : (props.item.authors || []).filter(name => name.trim()).map(name => ({ name, affiliations: [] })))
const matchedAffiliations = computed(() => authors.value.some(author => author.affiliations.length))
const unassigned = computed(() => matchedAffiliations.value ? [] : [...new Set(props.item.affiliations || [])])
</script>

<template>
  <section class="mt-5 border-t border-stone-200 pt-4 dark:border-stone-800" aria-labelledby="paper-authorship-title">
    <h3 id="paper-authorship-title" class="font-serif text-lg font-semibold">作者与署名机构</h3>
    <p v-if="!authors.length" class="mt-2 text-sm">作者及署名机构待核实。</p>
    <template v-else>
      <p v-if="!matchedAffiliations" class="mt-2 text-sm text-stone-600 dark:text-stone-400">来源尚未给出可核实的逐作者署名机构。</p>
      <div class="mt-2 overflow-x-auto rounded-md border border-stone-200 dark:border-stone-800">
        <table class="w-full table-fixed border-collapse text-left text-sm" aria-labelledby="paper-authorship-title">
          <thead class="bg-stone-100 dark:bg-stone-800">
            <tr>
              <th scope="col" class="w-[27%] px-2 py-2.5 sm:px-3">作者</th>
              <th scope="col" class="w-[49%] px-2 py-2.5 sm:px-3">发表时署名机构</th>
              <th scope="col" class="w-[24%] px-2 py-2.5 sm:px-3">作者角色</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-stone-200 dark:divide-stone-800">
            <tr v-for="(author, index) in authors" :key="index" class="align-top">
              <th scope="row" class="break-words px-2 py-2 font-medium sm:px-3">
                <SubjectName :name="author.name" :context="author.identity_context || item.id"
                  kind="person" :subject-id="author.subject_id" confirm :remember="Boolean(author.identity_context)"
                  :affiliations="author.affiliations" />
              </th>
              <td class="break-words px-2 py-2 sm:px-3">
                <ul v-if="author.affiliations.length" class="space-y-0.5">
                  <li v-for="affiliation in author.affiliations" :key="affiliation">
                    <SubjectName :name="affiliation" :context="'material:' + item.id + ':affiliation'"
                      :subject-id="author.affiliation_subjects?.[affiliation]" confirm :remember="Boolean(author.identity_context)" />
                  </li>
                </ul>
                <span v-else class="text-stone-600 dark:text-stone-400">{{ author.affiliation_conflict ? '来源存在差异，待核实' : '待核实' }}</span>
                <p v-if="author.affiliation_partial" class="mt-1 text-xs text-stone-600 dark:text-stone-400">其余署名待核实</p>
              </td>
              <td class="px-2 py-2 sm:px-3">
                <ul v-if="author.first || author.co_first || author.corresponding || author.first_conflict" class="space-y-1">
                  <li v-if="author.co_first" class="font-medium">共同第一作者</li>
                  <li v-else-if="author.first" class="font-medium">第一作者</li>
                  <li v-if="author.corresponding" class="font-medium">通讯作者</li>
                  <li v-if="author.first_conflict && !author.co_first">第一作者待核实</li>
                </ul>
                <span v-else class="text-stone-600 dark:text-stone-400">待核实</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <details v-if="unassigned.length" class="mt-2 text-xs">
      <summary class="cursor-pointer">仅有机构名单，作者对应关系待核实</summary>
      <p class="mt-1">{{ unassigned.join('；') }}</p>
    </details>
    <p v-if="item.authorship_sources?.length" class="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-xs text-stone-600 dark:text-stone-400">
      <span>署名依据</span>
      <template v-for="source in item.authorship_sources" :key="source.url">
        <a v-if="safeExternalUrl(source.url)" :href="safeExternalUrl(source.url)" target="_blank" rel="noopener noreferrer" class="text-accent hover:underline">
          {{ source.label }} ↗
        </a>
      </template>
    </p>
  </section>
</template>
