import type { Lead, Task } from '../types'

export type TaskColumnStatus = 'pending' | 'in_progress' | 'completed'

export const TASK_COLUMNS: {
  status: TaskColumnStatus
  label: string
  colorVar: string
}[] = [
  { status: 'pending', label: 'To Do', colorVar: '--tk-todo' },
  { status: 'in_progress', label: 'Doing', colorVar: '--tk-doing' },
  { status: 'completed', label: 'Done', colorVar: '--tk-done' },
]

const PRIORITY_RANK: Record<string, number> = {
  urgent: 4,
  high: 3,
  medium: 2,
  low: 1,
}

export function normalizeTaskSearch(value: string): string {
  return value
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .trim()
}

export function searchLeadsForTask(leads: Lead[], query: string, limit = 12): Lead[] {
  const normalized = normalizeTaskSearch(query)
  if (!normalized) return []
  const terms = normalized.split(/\s+/).filter(Boolean)
  const matches: Lead[] = []
  for (const lead of leads) {
    const haystack = normalizeTaskSearch(
      [lead.name, lead.contact_info?.title, lead.contact_info?.company]
        .filter(Boolean)
        .join(' ')
    )
    if (terms.every((term) => haystack.includes(term))) {
      matches.push(lead)
      if (matches.length >= limit) break
    }
  }
  return matches
}

export function parseTaskDate(value?: string | null): Date | null {
  if (!value) return null
  const hasZone = /[zZ]$|[+-]\d{2}:?\d{2}$/.test(value)
  const date = new Date(hasZone ? value : `${value}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

export function taskPriorityRank(priority?: string | null): number {
  return PRIORITY_RANK[(priority ?? '').toLowerCase()] ?? 0
}

export function sortTasks(tasks: Task[]): Task[] {
  return [...tasks].sort((a, b) => {
    const priorityDiff = taskPriorityRank(b.priority) - taskPriorityRank(a.priority)
    if (priorityDiff !== 0) return priorityDiff

    const aDate = parseTaskDate(a.due_date)
    const bDate = parseTaskDate(b.due_date)
    if (aDate && bDate) {
      const dateDiff = aDate.getTime() - bDate.getTime()
      if (dateDiff !== 0) return dateDiff
    } else if (aDate) {
      return -1
    } else if (bDate) {
      return 1
    }

    return (b.created_at ?? '').localeCompare(a.created_at ?? '')
  })
}

export function isTaskOverdue(task: Task, now: number = Date.now()): boolean {
  if (!task.due_date) return false
  if (task.status === 'completed' || task.status === 'cancelled') return false
  const due = parseTaskDate(task.due_date)
  return Boolean(due && due.getTime() < now)
}

export function taskColumnForStatus(status?: string | null): TaskColumnStatus {
  if (status === 'in_progress') return 'in_progress'
  if (status === 'completed' || status === 'cancelled') return 'completed'
  return 'pending'
}
