<script setup lang="ts">
import { reactive, ref } from 'vue'
import { contactLabels, judgment, type Contact, type Visit } from '../ic-judgment'

const props = defineProps<{ row: Visit }>()
const emit = defineEmits<{ saved: [id: string, contact: Contact] }>()
const editing = ref(false)
const contact = reactive<Contact>({ status: 'unknown', date: '', contact: '' })
const busy = ref(false)
const error = ref('')

function toggle() {
  editing.value = !editing.value
  error.value = ''
  Object.assign(contact, props.row.contact)
}
async function save() {
  busy.value = true
  error.value = ''
  const id = props.row.id
  try {
    const saved = await judgment<Contact>('/contacts/' + encodeURIComponent(id), 'PUT',
      { status: contact.status, date: contact.date || null, contact: contact.contact })
    emit('saved', id, saved)
    editing.value = false
  } catch (cause) {
    error.value = (cause as Error).message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="flex flex-wrap items-center gap-3 text-xs text-stone-600 dark:text-stone-400">
    <span>{{ [contactLabels[row.contact.status], row.contact.date, row.contact.contact].filter(Boolean).join(' · ') }}</span>
    <button type="button" class="text-accent hover:underline" :aria-expanded="editing" @click="toggle">登记联系状态</button>
  </div>
  <form v-if="editing" class="flex flex-wrap items-end gap-2 rounded border p-3 dark:border-stone-700" @submit.prevent="save">
    <label>联系状态<select v-model="contact.status" class="judgment-field block">
      <option v-for="(label, id) in contactLabels" :key="id" :value="id">{{ label }}</option>
    </select></label>
    <label v-if="contact.status === 'contacted'">最近联系<input v-model="contact.date" required type="date" class="judgment-field block"></label>
    <label v-if="contact.status !== 'unknown'">内部经办人<input v-model="contact.contact" maxlength="80" class="judgment-field block"></label>
    <button type="submit" class="judgment-button" :disabled="busy">保存联系记录</button>
    <p v-if="error" role="alert" class="w-full text-red-700 dark:text-red-400">{{ error }}</p>
    <p class="w-full text-xs">仅供内部使用，六个月未更新会回到状态未知。只登记经办人，不填写私人联系方式。</p>
  </form>
</template>
