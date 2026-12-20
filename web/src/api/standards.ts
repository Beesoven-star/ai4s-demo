import { IS_STATIC } from '../static-mode'
import { loadSnapshot } from './static-data'

export type Family = 'ucie' | 'pcie' | 'hbm' | 'ddr' | 'cxl' | 'nvlink' | 'lpddr' | 'gddr'
export type Status = 'released' | 'draft' | 'announced' | 'development' | 'generation'

export interface StandardUpdate {
  id: string; family: Family; date: string; title: string; url: string; source: string
  kind: string; document?: string
}

export interface Milestone {
  id: string; family: Family; version: string; status: Status; revision: string
  date: string; title: string; url: string; source: string
  document?: string; series?: string; edition?: string
}

export interface Standards {
  families: { id: Family; name: string; released: Milestone | null; preview: Milestone | null }[]
  events: Milestone[]
  updates: StandardUpdate[]
  last_checked_at: string | null
  last_added_at: string | null
  feeds: { id: string; label: string; url: string; checked_at?: string | null; success_at?: string | null; error?: string | null }[]
  snapshot_date: string | null
  exported_at?: string
}

export async function requestStandards(signal?: AbortSignal): Promise<Standards> {
  if (IS_STATIC) {
    const snapshot = await loadSnapshot(signal)
    if (!snapshot.standards) throw new Error('当前展示版本未包含标准进展')
    return { ...snapshot.standards, exported_at: snapshot.exported_at }
  }
  const response = await fetch('/api/standards', { cache: 'no-store', signal })
  if (!response.ok) throw new Error('暂时无法读取标准进展')
  return response.json()
}
