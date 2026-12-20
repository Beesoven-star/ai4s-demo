import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { states, type State } from './planning'
import { IS_STATIC } from './static-mode'

type Page = '' | 'evidence' | 'papers' | 'leads' | 'tasks' | 'task' | 'review' | 'method' | 'brief'
type Context = { days?: number; status?: State | ''; topic?: string; taskId?: string; lead?: string }

export function usePlanningNav() {
  const route = useRoute()
  const param = (key: string) => typeof route.query[key] === 'string' ? route.query[key] as string : ''
  const days = computed(() => param('days') === '7' ? 7 : 30)
  const status = computed<State | ''>(() => Object.prototype.hasOwnProperty.call(states, param('status')) ? param('status') as State : '')
  const topic = computed(() => param('topic'))
  const view = computed(() => param('view'))
  const taskId = computed(() => param('taskId'))
  const leadId = computed(() => param('lead'))

  // Keep the topic list distinct from the private model-assisted problem list.
  function page(view: Page = '', context: Context = {}) {
    const target = context.topic ?? topic.value
    const task = context.taskId ?? (target && target === topic.value ? taskId.value : '')
    return { name: 'planning', query: {
      days: String(context.days ?? days.value),
      status: context.status === '' ? 'all' : context.status || (param('status') === 'all' ? 'all' : status.value || undefined),
      topic: target || undefined, view: view || (!target && !IS_STATIC ? 'directions' : undefined),
      taskId: task || undefined, lead: context.lead || undefined,
    } }
  }
  return { days, status, topic, view, taskId, leadId, page }
}
