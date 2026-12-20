<script setup lang="ts">
import { IS_STATIC } from "./static-mode"
import { useRoute } from 'vue-router'
import AppSidebar from './components/AppSidebar.vue'
import SubjectLookup from './components/SubjectLookup.vue'
import { workspace } from './workspace'

const route = useRoute()
</script>

<template>
  <div class="min-h-screen lg:flex">
    <AppSidebar />
    <div class="min-w-0 flex-1">
      <main class="mx-auto px-4 py-8 sm:px-6" :class="['home','ic-exploration','planning','task-matching','in-progress-tasks','visit-screening','standards'].includes(String(route.name)) ? 'max-w-6xl' : 'max-w-4xl'">
        <SubjectLookup v-if="workspace.domain === 'ic'"
          :show-search="['home', 'ic-exploration', 'ic-technology-topic', 'in-progress-tasks'].includes(String(route.name))" />
        <p v-if="IS_STATIC && ['task-matching','subject-directory','in-progress-tasks','visit-screening'].includes(String(route.name))"
          class="mb-4 rounded border border-stone-200 p-3 text-sm dark:border-stone-700">
          公开演示 · 可使用 RTL 和 HBM 示例。承担队伍仅保存在此浏览器，导出时请选择“另存为 PDF”。新建任务、联网分析及入库请使用本地版。
        </p>
        <router-view :key="route.name" />
      </main>
    </div>
  </div>
</template>
