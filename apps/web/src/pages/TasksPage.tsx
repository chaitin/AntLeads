import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CheckSquare, Plus, Search, X } from 'lucide-react'
import {
  fetchAllLeadsPages,
  fetchAllTasksPages,
  tasksApi,
  type AllLeadsResponse,
} from '../services/api'
import { useTranslation } from '../i18n'
import { ViewLayoutToggle } from '../components/ViewScopeToggle'
import {
  TASK_COLUMNS,
  isTaskOverdue,
  normalizeTaskSearch,
  parseTaskDate,
  searchLeadsForTask,
  sortTasks,
  taskColumnForStatus,
  type TaskColumnStatus,
} from '../data/tasks'
import { TaskStatus } from '../types'
import type { Lead, Task, TaskPriority, TaskType } from '../types'
import '../leads.css'
import '../tasks.css'

type TasksLayout = 'kanban' | 'list'

const TASKS_LAYOUT_KEY = 'antleads.tasksLayout'

export default function TasksPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [layout, setLayoutState] = useState<TasksLayout>(() => {
    try {
      return window.localStorage.getItem(TASKS_LAYOUT_KEY) === 'list' ? 'list' : 'kanban'
    } catch {
      return 'kanban'
    }
  })
  const [showModal, setShowModal] = useState(false)
  const [toast, setToast] = useState('')
  const toastTimer = useRef<number | null>(null)

  const notify = (message: string) => {
    setToast(message)
    if (toastTimer.current) window.clearTimeout(toastTimer.current)
    toastTimer.current = window.setTimeout(() => setToast(''), 2500)
  }

  useEffect(() => {
    return () => {
      if (toastTimer.current) window.clearTimeout(toastTimer.current)
    }
  }, [])

  const setLayout = (next: TasksLayout) => {
    setLayoutState(next)
    try {
      window.localStorage.setItem(TASKS_LAYOUT_KEY, next)
    } catch {
      // ignore storage errors
    }
  }

  const { data: tasks = [], isLoading } = useQuery<Task[]>({
    queryKey: ['tasks', 'all'],
    queryFn: fetchAllTasksPages,
  })

  const { data: leadsData } = useQuery<AllLeadsResponse>({
    queryKey: ['leads', 'all-pages'],
    queryFn: fetchAllLeadsPages,
    staleTime: 30_000,
  })

  const leads = useMemo(() => leadsData?.leads ?? [], [leadsData])
  const leadsById = useMemo(() => new Map(leads.map((lead) => [lead.id, lead])), [leads])
  const sortedTasks = useMemo(() => sortTasks(tasks), [tasks])
  const openCount = tasks.filter((task) => taskColumnForStatus(task.status) !== 'completed').length
  const overdueCount = tasks.filter((task) => isTaskOverdue(task)).length

  const updateMutation = useMutation({
    mutationFn: ({ id, updates }: { id: string; updates: Partial<Task> }) =>
      tasksApi.update(id, updates),
    onMutate: async ({ id, updates }) => {
      await queryClient.cancelQueries({ queryKey: ['tasks'] })
      const previous = queryClient.getQueryData<Task[]>(['tasks', 'all'])
      queryClient.setQueryData<Task[]>(['tasks', 'all'], (old) =>
        old?.map((task) => (task.id === id ? { ...task, ...updates } : task))
      )
      return { previous }
    },
    onError: (_error, _variables, context) => {
      if (context?.previous) {
        queryClient.setQueryData(['tasks', 'all'], context.previous)
      }
      notify(t('Could not update task'))
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ['tasks'] })
    },
  })

  const createMutation = useMutation({
    mutationFn: (task: Partial<Task>) => tasksApi.create(task),
  })

  const moveTask = (taskId: string, status: TaskColumnStatus) => {
    const task = tasks.find((item) => item.id === taskId)
    if (!task || task.status === status) return
    updateMutation.mutate({ id: taskId, updates: { status: status as TaskStatus } })
  }

  const handleCreate = async (payload: Partial<Task>) => {
    await createMutation.mutateAsync(payload)
    await queryClient.invalidateQueries({ queryKey: ['tasks'] })
    notify(t('Task created'))
  }

  return (
    <div className="lf-page tk-page">
      <div className="lf-wrap">
        <header className="lf-top">
          <div>
            <h1 className="lf-title">{t('Tasks')}</h1>
            <div className="lf-sub">
              {t('{{count}} tasks', { count: tasks.length })}
            </div>
          </div>
          <div className="lf-tools">
            <ViewLayoutToggle layout={layout} onChange={setLayout} />
            <button
              type="button"
              className="lf-btn lf-primary tk-add-btn"
              onClick={() => setShowModal(true)}
            >
              <Plus size={16} aria-hidden="true" />
              {t('Add Task')}
            </button>
          </div>
        </header>

        <div className="lf-summary">
          <span>
            {t('Open:')} <b>{openCount}</b>
          </span>
          <span>
            {t('Overdue:')}{' '}
            <b className={overdueCount > 0 ? 'lf-warn' : undefined}>{overdueCount}</b>
          </span>
        </div>

        <main aria-busy={isLoading}>
          {isLoading ? (
            <div className="lf-empty-state">
              <p>{t('Loading...')}</p>
            </div>
          ) : layout === 'kanban' ? (
            <TaskKanban
              tasks={sortedTasks}
              leadsById={leadsById}
              onMove={moveTask}
            />
          ) : (
            <TaskList tasks={sortedTasks} leadsById={leadsById} onMove={moveTask} />
          )}
        </main>
      </div>

      {showModal && (
        <AddTaskModal
          leads={leads}
          onClose={() => setShowModal(false)}
          onCreate={handleCreate}
        />
      )}

      <div className="lf-toast" role="status" aria-live="polite">
        {toast}
      </div>
    </div>
  )
}

function TaskKanban({
  tasks,
  leadsById,
  onMove,
}: {
  tasks: Task[]
  leadsById: Map<string, Lead>
  onMove: (taskId: string, status: TaskColumnStatus) => void
}) {
  const { t, locale } = useTranslation()
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [dragOverStatus, setDragOverStatus] = useState<TaskColumnStatus | null>(null)

  return (
    <div className="lf-board tk-board">
      {TASK_COLUMNS.map((column) => {
        const items = tasks.filter((task) => taskColumnForStatus(task.status) === column.status)
        return (
          <section
            key={column.status}
            className={`lf-col tk-col${dragOverStatus === column.status ? ' over' : ''}`}
            aria-label={column.label}
            onDragOver={(event) => {
              if (!draggingId) return
              event.preventDefault()
              event.dataTransfer.dropEffect = 'move'
              setDragOverStatus(column.status)
            }}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                setDragOverStatus(null)
              }
            }}
            onDrop={(event) => {
              event.preventDefault()
              const id = event.dataTransfer.getData('text/plain') || draggingId
              setDragOverStatus(null)
              setDraggingId(null)
              if (id) onMove(id, column.status)
            }}
          >
            <div className="lf-col-h">
              <h2>
                <span
                  className="lf-dot"
                  style={{ background: `var(${column.colorVar})` }}
                />
                {column.label}
              </h2>
              <span className="lf-n">{items.length}</span>
            </div>

            {items.length ? (
              items.map((task) => {
                const lead = leadsById.get(task.lead_id)
                const overdue = isTaskOverdue(task)
                const dueText = task.due_date
                  ? formatTaskDue(task.due_date, locale)
                  : ''
                const leadMeta = [lead?.contact_info?.title, lead?.contact_info?.company]
                  .filter(Boolean)
                  .join(' · ')
                return (
                  <article
                    key={task.id}
                    className={`lf-card tk-card${draggingId === task.id ? ' dragging' : ''}${overdue ? ' tk-card-overdue' : ''}`}
                    draggable
                    onDragStart={(event) => {
                      setDraggingId(task.id)
                      event.dataTransfer.setData('text/plain', task.id)
                      event.dataTransfer.effectAllowed = 'move'
                    }}
                    onDragEnd={() => {
                      setDraggingId(null)
                      setDragOverStatus(null)
                    }}
                  >
                    <div className="tk-card-head">
                      <span className="lf-t">{task.title}</span>
                      <PriorityTag priority={task.priority} />
                    </div>
                    {task.description && <p className="tk-desc">{task.description}</p>}
                    <div className="tk-card-meta">
                      <span className="tk-kind">{t(normalizeEnumKey(task.task_type))}</span>
                      {dueText && (
                        <span className={`tk-due${overdue ? ' overdue' : ''}`}>
                          {t('Due: {{date}}', { date: dueText })}
                        </span>
                      )}
                      {overdue && <span className="tk-overdue">{t('Overdue task')}</span>}
                      {task.status === 'cancelled' && (
                        <span className="tk-kind">{t('cancelled')}</span>
                      )}
                    </div>
                    <div className="tk-lead">
                      <span className="tk-lead-name">
                        {lead?.name ?? t('Unassigned')}
                      </span>
                      {leadMeta && <span className="tk-lead-meta">{leadMeta}</span>}
                    </div>
                  </article>
                )
              })
            ) : (
              <div className="lf-empty-col">{t('Drag a task here')}</div>
            )}
          </section>
        )
      })}
    </div>
  )
}

function TaskList({
  tasks,
  leadsById,
  onMove,
}: {
  tasks: Task[]
  leadsById: Map<string, Lead>
  onMove: (taskId: string, status: TaskColumnStatus) => void
}) {
  const { t, locale } = useTranslation()

  if (!tasks.length) {
    return (
      <div className="lf-empty-state">
        <CheckSquare aria-hidden="true" size={28} />
        <h2>{t('No tasks found')}</h2>
      </div>
    )
  }

  return (
    <div className="lf-tbl tk-list">
      <table className="lf-table">
        <thead>
          <tr>
            <th>{t('Task')}</th>
            <th>{t('Lead')}</th>
            <th>{t('Priority')}</th>
            <th>{t('Due Date')}</th>
            <th>{t('Status')}</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task) => {
            const lead = leadsById.get(task.lead_id)
            const overdue = isTaskOverdue(task)
            const dueText = task.due_date ? formatTaskDue(task.due_date, locale) : ''
            const leadMeta = [lead?.contact_info?.title, lead?.contact_info?.company]
              .filter(Boolean)
              .join(' · ')
            return (
              <tr key={task.id} className={overdue ? 'tk-row-overdue' : undefined}>
                <td>
                  <div className="tk-task-title">{task.title}</div>
                  {task.description && <div className="tk-task-desc">{task.description}</div>}
                  <span className="tk-kind">{t(normalizeEnumKey(task.task_type))}</span>
                </td>
                <td>
                  <div className="tk-lead-name">{lead?.name ?? '—'}</div>
                  {leadMeta && <div className="tk-lead-meta">{leadMeta}</div>}
                  {lead?.contact_info?.email && (
                    <div className="tk-lead-meta">{lead.contact_info.email}</div>
                  )}
                </td>
                <td>
                  <PriorityTag priority={task.priority} />
                </td>
                <td>
                  <div className="tk-list-due">
                    {dueText && <span className="tk-due">{dueText}</span>}
                    {overdue && <span className="tk-overdue">{t('Overdue task')}</span>}
                    {!dueText && <span className="lf-c">—</span>}
                  </div>
                </td>
                <td>
                  <select
                    className="tk-status-select"
                    aria-label={t('Status')}
                    value={task.status}
                    onChange={(event) => onMove(task.id, event.target.value as TaskColumnStatus)}
                  >
                    <option value="pending">To Do</option>
                    <option value="in_progress">Doing</option>
                    <option value="completed">Done</option>
                    {task.status === 'cancelled' && (
                      <option value="cancelled">{t('cancelled')}</option>
                    )}
                  </select>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function AddTaskModal({
  leads,
  onClose,
  onCreate,
}: {
  leads: Lead[]
  onClose: () => void
  onCreate: (payload: Partial<Task>) => Promise<void>
}) {
  const { t } = useTranslation()
  const inputRef = useRef<HTMLInputElement>(null)
  const [leadQuery, setLeadQuery] = useState('')
  const [selectedLead, setSelectedLead] = useState<Lead | null>(null)
  const [suggestionsOpen, setSuggestionsOpen] = useState(false)
  const [activeIndex, setActiveIndex] = useState(0)
  const [leadError, setLeadError] = useState('')
  const [formError, setFormError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  const suggestions = useMemo(
    () => searchLeadsForTask(leads, leadQuery),
    [leads, leadQuery]
  )
  const safeIndex = Math.min(activeIndex, Math.max(suggestions.length - 1, 0))
  const showSuggestions = suggestionsOpen && normalizeTaskSearch(leadQuery).length > 0

  useEffect(() => {
    inputRef.current?.focus()
  }, [])

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [onClose])

  const chooseLead = (lead: Lead) => {
    setSelectedLead(lead)
    setLeadQuery(lead.name)
    setSuggestionsOpen(false)
    setActiveIndex(0)
    setLeadError('')
  }

  const clearLead = () => {
    setLeadQuery('')
    setSelectedLead(null)
    setSuggestionsOpen(false)
    setLeadError('')
    inputRef.current?.focus()
  }

  const handleLeadKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      if (suggestions.length) {
        setSuggestionsOpen(true)
        setActiveIndex((index) => Math.min(index + 1, suggestions.length - 1))
      }
    } else if (event.key === 'ArrowUp') {
      event.preventDefault()
      setActiveIndex((index) => Math.max(index - 1, 0))
    } else if (event.key === 'Enter' && showSuggestions && suggestions[safeIndex]) {
      event.preventDefault()
      chooseLead(suggestions[safeIndex])
    } else if (event.key === 'Escape') {
      setSuggestionsOpen(false)
    }
  }

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selectedLead) {
      setLeadError(t('Select a lead from the list.'))
      inputRef.current?.focus()
      return
    }

    const form = new FormData(event.currentTarget)
    const title = String(form.get('title') ?? '').trim()
    if (!title) return
    const dueValue = String(form.get('due_date') ?? '')

    const payload: Partial<Task> = {
      lead_id: selectedLead.id,
      title,
      description: String(form.get('description') ?? '').trim() || undefined,
      task_type: String(form.get('task_type')) as TaskType,
      priority: String(form.get('priority')) as TaskPriority,
      due_date: dueValue ? new Date(dueValue).toISOString() : undefined,
    }

    setSubmitting(true)
    setFormError('')
    try {
      await onCreate(payload)
      onClose()
    } catch {
      setFormError(t('Could not create task'))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div
      className="lf-modal"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <form
        className="lf-dialog tk-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="tk-add-title"
        onSubmit={(event) => void handleSubmit(event)}
      >
        <div className="lf-dhead tk-dialog-head">
          <h2 id="tk-add-title">{t('Add New Task')}</h2>
          <button
            type="button"
            className="tk-close"
            aria-label={t('Close modal')}
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div className="lf-fields">
          <div className="lf-full tk-lead-picker">
            <label htmlFor="task-lead-search">
              {t('Lead')} <span className="lf-req">*</span>
            </label>
            <div className="tk-combo-wrap">
              <div className="tk-combo">
                <Search className="tk-combo-icon" size={15} aria-hidden="true" />
                <input
                  id="task-lead-search"
                  ref={inputRef}
                  type="text"
                  autoComplete="off"
                  role="combobox"
                  aria-expanded={showSuggestions}
                  aria-controls="task-lead-suggestions"
                  aria-autocomplete="list"
                  aria-invalid={leadError ? true : undefined}
                  placeholder={t('Search by lead name, title or company')}
                  value={leadQuery}
                  onChange={(event) => {
                    const value = event.target.value
                    setLeadQuery(value)
                    setSelectedLead(null)
                    setActiveIndex(0)
                    setSuggestionsOpen(Boolean(normalizeTaskSearch(value)))
                    setLeadError('')
                  }}
                  onFocus={() => {
                    if (!selectedLead && normalizeTaskSearch(leadQuery)) {
                      setSuggestionsOpen(true)
                    }
                  }}
                  onKeyDown={handleLeadKeyDown}
                />
                {leadQuery && (
                  <button
                    type="button"
                    className="tk-combo-clear"
                    aria-label={t('Clear lead search')}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={clearLead}
                  >
                    <X size={14} aria-hidden="true" />
                  </button>
                )}
              </div>

              {showSuggestions && (
                <ul
                  id="task-lead-suggestions"
                  className={`tk-suggestions${suggestions.length ? '' : ' tk-suggestions-empty'}`}
                  role="listbox"
                >
                  {suggestions.length ? (
                    suggestions.map((lead, index) => {
                      const meta = [lead.contact_info?.title, lead.contact_info?.company]
                        .filter(Boolean)
                        .join(' · ')
                      return (
                        <li key={lead.id} role="option" aria-selected={index === safeIndex}>
                          <button
                            type="button"
                            className={`tk-suggestion${index === safeIndex ? ' active' : ''}`}
                            onMouseEnter={() => setActiveIndex(index)}
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={() => chooseLead(lead)}
                          >
                            <span className="tk-sug-name">{lead.name}</span>
                            <span className="tk-sug-meta">{meta || t('No Company')}</span>
                          </button>
                        </li>
                      )
                    })
                  ) : (
                    <li className="tk-no-results">{t('No leads found')}</li>
                  )}
                </ul>
              )}
            </div>
            <div className="tk-hint">
              {t('Type 1 or 2 characters to see suggestions')}
            </div>
            {leadError && <div className="lf-err">{leadError}</div>}

            {selectedLead && (
              <div className="tk-loaded lf-grid2" aria-live="polite">
                <div>
                  <label htmlFor="task-lead-title">{t('Title')}</label>
                  <input
                    id="task-lead-title"
                    className="tk-readonly"
                    readOnly
                    value={selectedLead.contact_info?.title ?? ''}
                    placeholder="—"
                  />
                </div>
                <div>
                  <label htmlFor="task-lead-company">{t('Company')}</label>
                  <input
                    id="task-lead-company"
                    className="tk-readonly"
                    readOnly
                    value={selectedLead.contact_info?.company ?? ''}
                    placeholder="—"
                  />
                </div>
                <div className="lf-full">
                  <label htmlFor="task-lead-email">{t('Email')}</label>
                  <input
                    id="task-lead-email"
                    className="tk-readonly"
                    readOnly
                    value={selectedLead.contact_info?.email ?? ''}
                    placeholder="—"
                  />
                </div>
              </div>
            )}
          </div>

          <div className="lf-full">
            <label htmlFor="task-title">
              {t('Title')} <span className="lf-req">*</span>
            </label>
            <input id="task-title" name="title" required maxLength={200} />
          </div>

          <div className="lf-full">
            <label htmlFor="task-description">{t('Description')}</label>
            <textarea id="task-description" name="description" rows={3} />
          </div>

          <div>
            <label htmlFor="task-type">
              {t('Task Type')} <span className="lf-req">*</span>
            </label>
            <select id="task-type" name="task_type" required defaultValue="call">
              <option value="call">{t('call')}</option>
              <option value="email">{t('email')}</option>
              <option value="meeting">{t('meeting')}</option>
              <option value="follow_up">{t('follow_up')}</option>
              <option value="demo">{t('demo')}</option>
              <option value="proposal">{t('proposal')}</option>
              <option value="reminder">{t('reminder')}</option>
              <option value="other">{t('other')}</option>
            </select>
          </div>

          <div>
            <label htmlFor="task-priority">
              {t('Priority')} <span className="lf-req">*</span>
            </label>
            <select id="task-priority" name="priority" required defaultValue="medium">
              <option value="low">{t('low')}</option>
              <option value="medium">{t('medium')}</option>
              <option value="high">{t('high')}</option>
              <option value="urgent">{t('urgent')}</option>
            </select>
          </div>

          <div className="lf-full">
            <label htmlFor="task-due-date">{t('Due Date')}</label>
            <input id="task-due-date" type="datetime-local" name="due_date" />
          </div>
        </div>

        {formError && (
          <div className="lf-alert lf-alert-warning" role="alert">
            {formError}
          </div>
        )}

        <div className="lf-actions">
          <button type="button" className="lf-btn lf-ghost" onClick={onClose}>
            {t('Cancel')}
          </button>
          <button type="submit" className="lf-btn lf-primary" disabled={submitting}>
            {submitting ? t('Creating...') : t('Create Task')}
          </button>
        </div>
      </form>
    </div>
  )
}

function PriorityTag({ priority }: { priority: string }) {
  const { t } = useTranslation()
  const key = normalizeEnumKey(priority)
  return (
    <span className={`tk-priority tk-priority-${key}`}>
      {t(key)}
    </span>
  )
}

function formatTaskDue(value: string, locale: string): string {
  const date = parseTaskDate(value)
  if (!date) return ''
  return date.toLocaleString(locale, {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

function normalizeEnumKey(value: string): string {
  return value.split('.').pop()?.toLowerCase() ?? value.toLowerCase()
}
