import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'

const source = readFileSync(new URL('../src/data/tasks.ts', import.meta.url), 'utf8')
const output = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2020,
  },
}).outputText
const tasksData = await import(
  `data:text/javascript;base64,${Buffer.from(output).toString('base64')}`
)
const {
  isTaskOverdue,
  parseTaskDate,
  searchLeadsForTask,
  sortTasks,
  taskColumnForStatus,
} = tasksData

function makeLead(overrides = {}) {
  return {
    id: overrides.id ?? 'lead-1',
    name: 'Maria Silva',
    source: 'linkedin',
    stage: 'new',
    priority: 'medium',
    score: 0,
    contact_info: {
      title: 'Gerente de Compras',
      company: 'Agro Norte',
      email: 'maria@agro.com',
    },
    tags: [],
    created_at: '2026-12-01T10:00:00',
    updated_at: '2026-12-01T10:00:00',
    ...overrides,
  }
}

function makeTask(overrides = {}) {
  return {
    id: overrides.id ?? 'task-1',
    lead_id: 'lead-1',
    title: 'Ligar',
    task_type: 'call',
    status: 'pending',
    priority: 'medium',
    created_at: '2026-12-01T10:00:00',
    updated_at: '2026-12-01T10:00:00',
    ...overrides,
  }
}

test('searches leads by name, title and company with accent-insensitive matching', () => {
  const leads = [
    makeLead(),
    makeLead({
      id: 'lead-2',
      name: 'José Souza',
      contact_info: { title: 'Diretor', company: 'Cooperativa Sul' },
    }),
  ]

  assert.equal(searchLeadsForTask(leads, 'mar')[0].id, 'lead-1')
  assert.equal(searchLeadsForTask(leads, 'compras')[0].id, 'lead-1')
  assert.equal(searchLeadsForTask(leads, 'agro')[0].id, 'lead-1')
  assert.equal(searchLeadsForTask(leads, 'jose')[0].id, 'lead-2')
  assert.equal(searchLeadsForTask(leads, 'cooperativa')[0].id, 'lead-2')
  assert.deepEqual(searchLeadsForTask(leads, '   '), [])
})

test('sorts tasks by priority, then due date, then creation date', () => {
  const tasks = [
    makeTask({ id: 'low', priority: 'low', due_date: '2026-12-20T10:00:00' }),
    makeTask({ id: 'medium', priority: 'medium', due_date: '2026-12-22T10:00:00' }),
    makeTask({ id: 'urgent-late', priority: 'urgent', due_date: '2026-12-25T10:00:00' }),
    makeTask({ id: 'urgent-early', priority: 'urgent', due_date: '2026-12-21T10:00:00' }),
    makeTask({ id: 'urgent-no-date', priority: 'urgent' }),
  ]

  assert.deepEqual(
    sortTasks(tasks).map((task) => task.id),
    ['urgent-early', 'urgent-late', 'urgent-no-date', 'medium', 'low']
  )
})

test('marks non-completed past-due tasks as overdue and parses naive UTC dates', () => {
  const now = Date.parse('2026-12-22T12:00:00Z')
  const naiveDate = parseTaskDate('2026-12-22T11:00:00')
  assert.equal(naiveDate?.toISOString(), '2026-12-22T11:00:00.000Z')

  assert.equal(
    isTaskOverdue(
      makeTask({ status: 'pending', due_date: '2026-12-22T11:00:00' }),
      now
    ),
    true
  )
  assert.equal(
    isTaskOverdue(
      makeTask({ status: 'in_progress', due_date: '2026-12-22T13:00:00' }),
      now
    ),
    false
  )
  assert.equal(
    isTaskOverdue(
      makeTask({ status: 'completed', due_date: '2026-12-21T11:00:00' }),
      now
    ),
    false
  )
  assert.equal(
    isTaskOverdue(
      makeTask({ status: 'pending', due_date: '2026-12-22T13:00:00' }),
      now
    ),
    false
  )
})

test('maps statuses into the three board columns', () => {
  assert.equal(taskColumnForStatus('pending'), 'pending')
  assert.equal(taskColumnForStatus('in_progress'), 'in_progress')
  assert.equal(taskColumnForStatus('completed'), 'completed')
  assert.equal(taskColumnForStatus('cancelled'), 'completed')
})
