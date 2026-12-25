import type { Lead, LeadInteraction } from '../types'

export const NO_COMPANY_KEY = '__no_company__'
export const NO_COMPANY_NAME = 'Sem empresa'

const STAGE_ORDER: Record<string, number> = {
  new: 0,
  contacted: 1,
  qualified: 2,
  proposal: 3,
  won: 4,
}

// Used only to flag similar company names for human review, never to merge groups.
const CORPORATE_SUFFIXES = new Set(['ltda', 'sa', 'eireli', 'me', 'epp', 'holding', 'grupo', 'group'])

export interface CompanyTimelineItem {
  id?: string
  contactId: string
  contactName: string
  channel: LeadInteraction['type']
  date: string
  summary: string
  text: string
  author?: string | null
  createdAt?: string
}

export interface CompanyView {
  key: string
  companyId: string | null
  name: string
  isNoCompany: boolean
  nameVariants: string[]
  needsReview: boolean
  contacts: Lead[]
  referenceContact: Lead | null
  stage: Lead['stage']
  hasDivergentStages: boolean
  estimatedValue: number
  owners: string[]
  nextActionDate: string | null
  nextMessage: string | null
  // No field exists in the current lead model; rendered as "—" until backend supports it.
  nextTouch: null
  timeline: CompanyTimelineItem[]
}

/** Normalize a company name for grouping without fuzzy matching or suffix removal. */
export function normalizeCompanyKey(value: string | null | undefined): string {
  const normalized = String(value ?? '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim()
    .replace(/\s+/g, ' ')
    .toLowerCase()
  return normalized || NO_COMPANY_KEY
}

function reviewBaseKey(key: string): string {
  if (key === NO_COMPANY_KEY) return key
  const tokens = key.split(' ').filter(Boolean)
  while (tokens.length > 1 && CORPORATE_SUFFIXES.has(tokens[tokens.length - 1])) {
    tokens.pop()
  }
  return tokens.join(' ')
}

function isPotentiallyAmbiguous(a: string, b: string): boolean {
  if (a === b || a === NO_COMPANY_KEY || b === NO_COMPANY_KEY) return false
  if (reviewBaseKey(a) === reviewBaseKey(b)) return true
  return a.startsWith(`${b} `) || b.startsWith(`${a} `)
}

function pickReferenceContact(contacts: Lead[]): Lead | null {
  if (!contacts.length) return null
  return [...contacts].sort((a, b) => {
    const updated = String(b.updated_at ?? '').localeCompare(String(a.updated_at ?? ''))
    if (updated !== 0) return updated
    const created = String(b.created_at ?? '').localeCompare(String(a.created_at ?? ''))
    if (created !== 0) return created
    return String(b.id).localeCompare(String(a.id))
  })[0]
}

function pickProvisionalStage(contacts: Lead[]): Lead['stage'] {
  if (!contacts.length) return 'new' as Lead['stage']
  if (contacts.every((lead) => lead.stage === 'lost')) return 'lost' as Lead['stage']
  const active = contacts.filter((lead) => lead.stage !== 'lost')
  return active.reduce<Lead['stage']>((best, lead) => {
    return (STAGE_ORDER[lead.stage] ?? 0) > (STAGE_ORDER[best] ?? 0) ? lead.stage : best
  }, active[0].stage)
}

function firstLine(value: string | null | undefined): string {
  return String(value ?? '')
    .trim()
    .split(/\r?\n/)[0]
    .trim()
}

function buildTimeline(contacts: Lead[]): CompanyTimelineItem[] {
  const raw = contacts.flatMap((lead) =>
    (lead.interactions ?? []).map((interaction) => {
      const text = String(interaction.text ?? '')
      return {
        id: interaction.id,
        contactId: lead.id,
        contactName: lead.name,
        channel: interaction.type,
        date: interaction.date ?? '',
        summary: String(interaction.summary ?? '').trim() || firstLine(text),
        text,
        author: interaction.author ?? null,
        createdAt: interaction.created_at,
      }
    })
  )
  return raw
    .map((item, index) => ({ item, index }))
    .sort((a, b) => {
      const byDate = b.item.date.localeCompare(a.item.date)
      if (byDate !== 0) return byDate
      const byCreated = String(b.item.createdAt ?? '').localeCompare(String(a.item.createdAt ?? ''))
      if (byCreated !== 0) return byCreated
      return a.index - b.index
    })
    .map(({ item }) => item)
}

function pickDisplayName(contacts: Lead[]): { name: string; variants: string[]; isNoCompany: boolean } {
  const variants: string[] = []
  const counts = new Map<string, number>()
  for (const lead of contacts) {
    const company = String(lead.contact_info?.company ?? '').trim()
    if (!company) continue
    if (!counts.has(company)) variants.push(company)
    counts.set(company, (counts.get(company) ?? 0) + 1)
  }
  if (!variants.length) {
    return { name: NO_COMPANY_NAME, variants: [], isNoCompany: true }
  }
  let best = variants[0]
  let bestCount = counts.get(best) ?? 0
  for (const variant of variants.slice(1)) {
    const count = counts.get(variant) ?? 0
    if (count > bestCount) {
      best = variant
      bestCount = count
    }
  }
  return { name: best, variants, isNoCompany: false }
}

/** Build company-grouped views from individual leads (pure, deterministic). */
export function buildCompanyView(leads: Lead[]): CompanyView[] {
  const groups = new Map<string, Lead[]>()
  const normalizedNameByKey = new Map<string, string>()
  for (const lead of leads ?? []) {
    const key = lead.company_id
      ? `id:${lead.company_id}`
      : normalizeCompanyKey(lead.contact_info?.company)
    if (!normalizedNameByKey.has(key)) {
      normalizedNameByKey.set(key, normalizeCompanyKey(lead.contact_info?.company))
    }
    const current = groups.get(key)
    if (current) current.push(lead)
    else groups.set(key, [lead])
  }

  const keys = Array.from(groups.keys())
  const ambiguous = new Set<string>()
  for (let i = 0; i < keys.length; i += 1) {
    for (let j = i + 1; j < keys.length; j += 1) {
      if (
        isPotentiallyAmbiguous(
          normalizedNameByKey.get(keys[i]) ?? NO_COMPANY_KEY,
          normalizedNameByKey.get(keys[j]) ?? NO_COMPANY_KEY
        )
      ) {
        ambiguous.add(keys[i])
        ambiguous.add(keys[j])
      }
    }
  }

  return keys
    .map((key) => {
      const contacts = groups.get(key) ?? []
      const referenceContact = pickReferenceContact(contacts)
      const display = pickDisplayName(contacts)
      const owners = Array.from(
        new Set(
          contacts
            .map((lead) => String(lead.owner ?? '').trim())
            .filter(Boolean)
        )
      ).sort((a, b) => a.localeCompare(b, 'pt-BR'))
      const nextActionDate =
        contacts
          .map((lead) => String(lead.next_action_date ?? '').trim())
          .filter(Boolean)
          .sort()[0] ?? null
      const referenceMessage = String(referenceContact?.next_message ?? '').trim()
      const nextMessage =
        referenceMessage ||
        contacts.map((lead) => String(lead.next_message ?? '').trim()).find(Boolean) ||
        null
      const stages = new Set(contacts.map((lead) => lead.stage))
      return {
        key,
        companyId: key.startsWith('id:') ? key.slice(3) : null,
        name: display.name,
        isNoCompany: display.isNoCompany,
        nameVariants: display.variants,
        needsReview: ambiguous.has(key),
        contacts,
        referenceContact,
        stage: pickProvisionalStage(contacts),
        hasDivergentStages: stages.size > 1,
        estimatedValue: contacts.reduce(
          (max, lead) => Math.max(max, Number(lead.estimated_value) || 0),
          0
        ),
        owners,
        nextActionDate,
        nextMessage,
        nextTouch: null,
        timeline: buildTimeline(contacts),
      }
    })
    .sort((a, b) => a.name.localeCompare(b.name, 'pt-BR'))
}
