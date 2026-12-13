<script setup lang="ts">
import { workspace } from '../workspace'
import { findSubject, openSubject, openSubjectName, refreshSubjects, type SubjectKind } from '../research-subjects'

const props = withDefaults(defineProps<{ name: string; context: string; kind?: SubjectKind; subjectId?: string;
  confirm?: boolean; remember?: boolean; affiliations?: string[] }>(), { remember: true })

async function open() {
  if (props.subjectId) {
    if (!findSubject(props.subjectId)) await refreshSubjects().catch(() => undefined)
    if (findSubject(props.subjectId)) {
      openSubject(props.subjectId)
      return
    }
  }
  await openSubjectName(props.name, props.context, props.kind,
    { confirm: props.confirm, remember: props.remember, affiliations: props.affiliations })
}
</script>

<template>
  <button v-if="workspace.domain === 'ic'" type="button" class="text-left text-accent hover:underline"
    @click="open">{{ name }}</button>
  <span v-else>{{ name }}</span>
</template>
