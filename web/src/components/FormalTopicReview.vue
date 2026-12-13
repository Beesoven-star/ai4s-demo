<script setup lang="ts">
import { ref } from 'vue'
import { getTechnologyTopics } from '../api/ic-editor'

const props = defineProps<{ itemId: string; selected: string[]; reason?: string }>()
const emit = defineEmits<{ saved: [] }>()
const editing = ref(false)
const options = ref<{ id: string; name: string }[]>([])
const selected = ref([...props.selected])
const reason = ref(props.reason ?? '')
const error = ref('')
const busy = ref(false)

async function start() {
  editing.value = !editing.value
  if (!editing.value || options.value.length) return
  try { options.value = (await getTechnologyTopics()).topics.filter(topic => topic.in_directory) }
  catch (cause) { error.value = (cause as Error).message }
}

async function save() {
  busy.value = true
  error.value = ''
  try {
    const response = await fetch('/api/ic-editor/material-topics/' + encodeURIComponent(props.itemId), {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ topics: selected.value, reason: reason.value.trim() }),
    })
    if (!response.ok) {
      const result = await response.json()
      throw new Error(typeof result.detail === 'string' ? result.detail : '请核对专题与归类依据。')
    }
    editing.value = false
    emit('saved')
  } catch (cause) { error.value = (cause as Error).message }
  finally { busy.value = false }
}
</script>

<template>
  <button type="button" class="text-accent hover:underline" :aria-expanded="editing"
    @click="start">{{ editing ? '收起复核' : '复核归类' }}</button>
  <form v-if="editing" class="basis-full space-y-3 border-t pt-3" @submit.prevent="save">
    <fieldset>
      <legend>对应专题（最多选 3 个，无专题时留空）</legend>
      <div class="mt-2 flex flex-wrap gap-3">
        <label v-for="topic in options" :key="topic.id"><input v-model="selected" type="checkbox" :value="topic.id"> {{ topic.name }}</label>
      </div>
    </fieldset>
    <label class="block">归类依据<input v-model="reason" required maxlength="500" class="judgment-field block w-full"></label>
    <p v-if="error" role="alert">{{ error }}</p>
    <button type="submit" class="judgment-button" :disabled="busy || selected.length > 3 || !reason.trim() || !options.length">保存复核</button>
  </form>
</template>
