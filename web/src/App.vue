<script setup lang="ts">
import { useRoute } from 'vue-router'
import AppSidebar from './components/AppSidebar.vue'

const route = useRoute()
</script>

<template>
  <div class="min-h-screen lg:flex">
    <AppSidebar />
    <div class="min-w-0 flex-1">
      <main class="mx-auto px-4 py-8 sm:px-6" :class="['home','ic-exploration'].includes(String(route.name)) ? 'max-w-6xl' : 'max-w-4xl'">
        <router-view :key="route.name" />
      </main>
    </div>
  </div>
</template>
