import { computed, onMounted, onUnmounted, ref, shallowRef, watch, type Ref } from 'vue'
import { judgment, type Capability, type SubjectProgress } from '../ic-judgment'
import { IS_STATIC } from '../static-mode'
import { followStoragePrefix } from './useTopicFollow'

// Keep source fingerprints and attained public levels only. Never persist
// names, contact records, interview notes, titles, URLs or full cards.
function eventKeys(event: SubjectProgress) {
  return [event.key, ...Array.from({ length: Math.min(16, Math.max(0, event.level || 0)) },
    (_, i) => event.key + ':' + (i + 1))]
}

export function unseenProgress(progress: SubjectProgress[], read?: string[]) {
  if (!read) return []
  const seen = new Set(read)
  return progress.filter(event => eventKeys(event).some(key => !seen.has(key)))
}

type Events = Record<string, SubjectProgress[]>
export function useSubjectFollow(id: Ref<string>, card: Ref<Capability | undefined>) {
  const prefix = followStoragePrefix('subject')
  const seen = shallowRef(new Map<string, string[]>())
  const items = shallowRef<Events>(Object.create(null))
  const error = ref('')
  const checking = ref(false)
  const following = computed(() => seen.value.has(id.value))
  const follows = computed(() => Array.from(seen.value, ([subjectId, keys]) => ({
    id: subjectId, unread: unseenProgress(items.value[subjectId] || [], keys),
  })).sort((a, b) => b.unread.length - a.unread.length))
  const count = computed(() => follows.value.reduce((n, row) => n + row.unread.length, 0))
  // A foreground refresh may be newer than the card that is still open.
  const current = computed(() => items.value[id.value] ?? card.value?.progress)
  const unread = computed(() => unseenProgress(current.value || [], seen.value.get(id.value)))
  let pending: AbortController | undefined

  function read() {
    const values = new Map<string, string[]>()
    try {
      for (const key of Object.keys(localStorage)) {
        if (!key.startsWith(prefix)) continue
        const keys = JSON.parse(localStorage.getItem(key) || 'null')
        if (Array.isArray(keys) && keys.every(k => typeof k === 'string')) values.set(key.slice(prefix.length), keys)
      }
      seen.value = values
      return true
    } catch {
      error.value = '无法读取本浏览器的关注记录，请检查网站存储设置。'
      return false
    }
  }
  function save(subjectId: string, progress?: SubjectProgress[]) {
    if (!subjectId || !read()) return
    try {
      const key = prefix + subjectId
      if (!progress) localStorage.removeItem(key)
      else {
        const keys = new Set([...(seen.value.get(subjectId) || []), ...progress.flatMap(eventKeys)])
        localStorage.setItem(key, JSON.stringify([...keys]))
        items.value = { ...items.value, [subjectId]: progress }
      }
      error.value = ''
      read()
    } catch { error.value = '关注记录保存失败，请检查浏览器的网站存储设置。' }
  }
  function markViewed() {
    if (id.value && current.value && read() && seen.value.has(id.value)) save(id.value, current.value)
  }
  async function refresh() {
    pending?.abort()
    checking.value = false
    if (!read() || !seen.value.size) return
    const request = pending = new AbortController()
    checking.value = true
    try {
      const ids = Array.from(seen.value.keys())
      const result: Events = Object.create(null)
      while (ids.length) {
        const query = new URLSearchParams()
        for (const key of ids.splice(0, 24)) query.append('ids', key)
        Object.assign(result, await judgment<Events>('/subject-updates?' + query, 'GET', undefined, request.signal))
      }
      if (request.signal.aborted) return
      if (id.value && card.value?.progress && !result[id.value]) result[id.value] = card.value.progress
      items.value = result
      error.value = ''
    } catch {
      if (!request.signal.aborted) error.value = '进展暂时无法更新，已保留原有关注记录。'
    } finally {
      if (!request.signal.aborted) checking.value = false
    }
  }
  function sync(event: StorageEvent) {
    if (!event.key || event.key.startsWith(prefix)) void refresh()
  }
  function foreground() {
    if (document.visibilityState === 'visible') void refresh()
  }
  watch(card, data => {
    if (data?.progress && id.value && following.value) items.value = { ...items.value, [id.value]: data.progress }
  })
  onMounted(() => {
    if (IS_STATIC) return
    void refresh()
    window.addEventListener('storage', sync)
    document.addEventListener('visibilitychange', foreground)
  })
  onUnmounted(() => {
    pending?.abort()
    window.removeEventListener('storage', sync)
    document.removeEventListener('visibilitychange', foreground)
  })
  return { following, follows, count, unread, error, checking, refresh, save, markViewed }
}
