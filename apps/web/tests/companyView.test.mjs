import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'

const source = readFileSync(new URL('../src/data/companyView.ts', import.meta.url), 'utf8')
const output = ts.transpileModule(source, {
  compilerOptions: {
    module: ts.ModuleKind.ESNext,
    target: ts.ScriptTarget.ES2020,
  },
}).outputText
const companyView = await import(
  `data:text/javascript;base64,${Buffer.from(output).toString('base64')}`
)
const { buildCompanyView, normalizeCompanyKey, NO_COMPANY_KEY, NO_COMPANY_NAME } = companyView

function lead(overrides = {}) {
  const base = {
    id: overrides.id ?? 'lead-1',
    name: 'Contato',
    source: 'linkedin',
    stage: 'new',
    priority: 'medium',
    score: 0,
    contact_info: {},
    tags: [],
    estimated_value: 0,
    next_action_date: null,
    next_message: null,
    owner: null,
    interactions: [],
    created_at: '2026-12-01T10:00:00',
    updated_at: '2026-12-01T10:00:00',
  }
  return {
    ...base,
    ...overrides,
    contact_info: { ...(base.contact_info ?? {}), ...(overrides.contact_info ?? {}) },
    interactions: overrides.interactions ?? [],
  }
}

test('normalizeCompanyKey trims, collapses spaces, lowercases, removes accents and keeps suffixes', () => {
  assert.equal(normalizeCompanyKey('  Lindoya   Verão  '), 'lindoya verao')
  assert.equal(normalizeCompanyKey('TIROLEZ'), 'tirolez')
  assert.equal(normalizeCompanyKey('Tirolez Ltda'), 'tirolez ltda')
  assert.notEqual(normalizeCompanyKey('Tirolez'), normalizeCompanyKey('Tirolez Ltda'))
  assert.equal(normalizeCompanyKey(''), NO_COMPANY_KEY)
  assert.equal(normalizeCompanyKey('   '), NO_COMPANY_KEY)
  assert.equal(normalizeCompanyKey(null), NO_COMPANY_KEY)
})

test('Tirolez group has 4 contacts, newest reference, most advanced stage, max value and consolidated timeline', () => {
  const leads = [
    lead({
      id: 'marcel',
      name: 'Marcel de Barros',
      stage: 'contacted',
      estimated_value: 10000,
      owner: 'rayol',
      next_action_date: '2026-12-30',
      next_message: 'Mensagem Marcel',
      contact_info: { company: 'Tirolez', email: 'marcel@tirolez.com' },
      updated_at: '2026-12-20T10:00:00',
      interactions: [
        { id: 'i1', type: 'email', date: '2026-11-30', summary: 'Email Marcel', text: 'Texto 1' },
      ],
    }),
    lead({
      id: 'milene',
      name: 'Milene Castilho',
      stage: 'proposal',
      estimated_value: 25000,
      owner: 'ana',
      next_action_date: '2026-12-28',
      next_message: 'Mensagem Milene',
      contact_info: { company: 'Tirolez' },
      updated_at: '2026-12-21T10:00:00',
      interactions: [
        { id: 'i2', type: 'linkedin', date: '2026-12-02', summary: 'LinkedIn Milene', text: 'Texto 2' },
        { id: 'i3', type: 'call', date: '2026-12-01', summary: '', text: 'Primeira linha\nSegunda linha' },
      ],
    }),
    lead({
      id: 'renata',
      name: 'Renata Ibiapim',
      stage: 'qualified',
      estimated_value: 15000,
      owner: 'rayol',
      contact_info: { company: 'Tirolez' },
      updated_at: '2026-12-19T10:00:00',
    }),
    lead({
      id: 'everson',
      name: 'Everson',
      stage: 'lost',
      estimated_value: 5000,
      contact_info: { company: 'Tirolez' },
      updated_at: '2026-12-18T10:00:00',
    }),
  ]
  const [company] = buildCompanyView(leads)
  assert.equal(company.name, 'Tirolez')
  assert.equal(company.contacts.length, 4)
  assert.equal(company.referenceContact.id, 'milene')
  assert.equal(company.stage, 'proposal')
  assert.equal(company.hasDivergentStages, true)
  assert.equal(company.estimatedValue, 25000)
  assert.deepEqual(company.owners, ['ana', 'rayol'])
  assert.equal(company.nextActionDate, '2026-12-28')
  assert.equal(company.nextMessage, 'Mensagem Milene')
  assert.equal(company.nextTouch, null)
  assert.equal(company.timeline.length, 3)
  assert.deepEqual(
    company.timeline.map((item) => [item.date, item.contactName, item.channel, item.summary]),
    [
      ['2026-12-02', 'Milene Castilho', 'linkedin', 'LinkedIn Milene'],
      ['2026-12-01', 'Milene Castilho', 'call', 'Primeira linha'],
      ['2026-11-30', 'Marcel de Barros', 'email', 'Email Marcel'],
    ]
  )
  assert.equal(company.timeline[1].text, 'Primeira linha\nSegunda linha')
})

test('single contact company Lindoya Verão / Cesar Dib', () => {
  const [company] = buildCompanyView([
    lead({
      id: 'cesar',
      name: 'Cesar Dib',
      stage: 'contacted',
      estimated_value: 12000,
      owner: 'rayol',
      next_action_date: '2026-12-29',
      next_message: 'Follow-up Cesar',
      contact_info: {
        company: 'Lindoya Verão',
        email: 'cesar@lindoya.com',
        phone: '11999990000',
        linkedin: 'https://www.linkedin.com/in/cesar-dib-50bab532',
        aniversario: '16 de outubro',
      },
      interactions: [{ id: 't1', type: 'whatsapp', date: '2026-12-03', summary: 'Oi', text: 'Oi' }],
    }),
  ])
  assert.equal(company.name, 'Lindoya Verão')
  assert.equal(company.contacts.length, 1)
  assert.equal(company.referenceContact.name, 'Cesar Dib')
  assert.equal(company.stage, 'contacted')
  assert.equal(company.hasDivergentStages, false)
  assert.equal(company.estimatedValue, 12000)
  assert.equal(company.nextMessage, 'Follow-up Cesar')
  assert.equal(company.timeline.length, 1)
})

test('all lost contacts produce lost stage; empty company groups as Sem empresa', () => {
  const companies = buildCompanyView([
    lead({
      id: 'a',
      name: 'A',
      stage: 'lost',
      contact_info: { company: 'Perdida Ltda' },
      estimated_value: 100,
    }),
    lead({
      id: 'b',
      name: 'B',
      stage: 'lost',
      contact_info: { company: 'Perdida Ltda' },
      estimated_value: 300,
    }),
    lead({ id: 'c', name: 'Sem Empresa 1', contact_info: {} }),
    lead({ id: 'd', name: 'Sem Empresa 2', contact_info: { company: '   ' } }),
  ])
  const lost = companies.find((item) => item.name === 'Perdida Ltda')
  assert.equal(lost.stage, 'lost')
  assert.equal(lost.estimatedValue, 300)
  const noCompany = companies.find((item) => item.key === NO_COMPANY_KEY)
  assert.equal(noCompany.name, NO_COMPANY_NAME)
  assert.equal(noCompany.isNoCompany, true)
  assert.equal(noCompany.contacts.length, 2)
})

test('reference contact tie-breaks by created_at then id; next_message falls back to another contact', () => {
  const companies = buildCompanyView([
    lead({
      id: 'a',
      name: 'A',
      contact_info: { company: 'Empresa X' },
      updated_at: '2026-12-20T10:00:00',
      created_at: '2026-12-01T10:00:00',
    }),
    lead({
      id: 'b',
      name: 'B',
      contact_info: { company: 'Empresa X' },
      updated_at: '2026-12-20T10:00:00',
      created_at: '2026-12-02T10:00:00',
      next_message: 'Fallback message',
    }),
  ])
  assert.equal(companies[0].referenceContact.id, 'b')
  assert.equal(companies[0].nextMessage, 'Fallback message')
})

test('similar names are kept separate and flagged for review; same normalized key keeps name variants', () => {
  const companies = buildCompanyView([
    lead({ id: '1', name: 'A', contact_info: { company: 'Tirolez' } }),
    lead({ id: '2', name: 'B', contact_info: { company: 'Tirolez Ltda' } }),
    lead({ id: '3', name: 'C', contact_info: { company: 'Lindoya Verão' } }),
    lead({ id: '4', name: 'D', contact_info: { company: 'Lindoya Verao' } }),
  ])
  assert.equal(companies.length, 3)
  const tirolez = companies.find((item) => item.name === 'Tirolez')
  const tirolezLtda = companies.find((item) => item.name === 'Tirolez Ltda')
  assert.ok(tirolez)
  assert.ok(tirolezLtda)
  assert.equal(tirolez.needsReview, true)
  assert.equal(tirolezLtda.needsReview, true)
  assert.notEqual(tirolez.key, tirolezLtda.key)
  const lindoya = companies.find((item) => item.key === normalizeCompanyKey('Lindoya Verão'))
  assert.equal(lindoya.contacts.length, 2)
  assert.deepEqual(lindoya.nameVariants, ['Lindoya Verão', 'Lindoya Verao'])
})

test('uses company_id when present and falls back to normalized name when NULL', () => {
  const companies = buildCompanyView([
    lead({ id: 'a', name: 'A', company_id: 'company-1', contact_info: { company: 'Tirolez' } }),
    lead({ id: 'b', name: 'B', company_id: 'company-1', contact_info: { company: 'Tirolez Ltda' } }),
    lead({ id: 'c', name: 'C', company_id: null, contact_info: { company: 'Lindoya Verão' } }),
  ])
  const byId = companies.find((item) => item.key === 'id:company-1')
  assert.ok(byId)
  assert.equal(byId.contacts.length, 2)
  assert.equal(byId.referenceContact.id, 'b')
  const fallback = companies.find((item) => item.name === 'Lindoya Verão')
  assert.ok(fallback)
  assert.equal(fallback.key, normalizeCompanyKey('Lindoya Verão'))
})

test('timeline sorts same date by created_at descending', () => {
  const [company] = buildCompanyView([
    lead({
      id: 'a',
      name: 'A',
      contact_info: { company: 'Empresa' },
      interactions: [
        { id: 'old', type: 'email', date: '2026-12-01', text: 'old', created_at: '2026-12-01T09:00:00' },
        { id: 'new', type: 'email', date: '2026-12-01', text: 'new', created_at: '2026-12-01T10:00:00' },
      ],
    }),
  ])
  assert.deepEqual(
    company.timeline.map((item) => item.id),
    ['new', 'old']
  )
})
