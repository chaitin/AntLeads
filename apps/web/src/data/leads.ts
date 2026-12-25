export type LeadViewMode = 'kanban' | 'list'
export type SortKey = 'name' | 'company' | 'score' | 'value' | 'source' | 'stage'

export const LEAD_STAGES = [
  { value: 'new', colorVar: '--lf-stage-new' },
  { value: 'contacted', colorVar: '--lf-stage-contacted' },
  { value: 'qualified', colorVar: '--lf-stage-qualified' },
  { value: 'proposal', colorVar: '--lf-stage-proposal' },
  { value: 'won', colorVar: '--lf-stage-won' },
  { value: 'lost', colorVar: '--lf-stage-lost' },
] as const

export const INITIAL_STAGES = LEAD_STAGES.slice(0, 4)

export const LEAD_SOURCES = [
  'web_form',
  'referral',
  'event',
  'google_ads',
  'linkedin',
  'landing_page',
] as const

export const INTERACTION_TYPES = [
  'call',
  'email',
  'whatsapp',
  'linkedin',
  'meeting',
  'note',
] as const

export const TOUCH_CHANNELS = [
  'linkedin',
  'linkedin_inmail',
  'email',
  'whatsapp',
  'phone',
  'meeting',
] as const

export function todayISO(): string {
  return new Date().toISOString().slice(0, 10)
}

export function formatBRL(value: number | null | undefined): string {
  if (!value) return 'R$ 0'
  return value.toLocaleString('pt-BR', {
    style: 'currency',
    currency: 'BRL',
    maximumFractionDigits: 0,
  })
}

export function formatDateBR(iso?: string | null): string {
  return iso ? iso.split('-').reverse().join('/') : ''
}

export function normalizeLinkedInUrl(value: string): string {
  const trimmed = value.trim()
  if (!trimmed) return ''
  const candidate = /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`
  try {
    const url = new URL(candidate)
    const host = url.hostname.toLowerCase().replace(/^www\./, '')
    url.protocol = 'https:'
    if (host === 'linkedin.com') url.hostname = 'www.linkedin.com'
    return url.toString()
  } catch {
    return candidate
  }
}

export function normalizeWebsiteUrl(value: string): string {
  const trimmed = value.trim()
  if (!trimmed) return ''
  const explicitHttp = /^https?:\/\//i.test(trimmed)
  const hasOtherScheme =
    !explicitHttp &&
    /^[a-z][a-z0-9+.-]*:/i.test(trimmed) &&
    !/^[^/:]+:\d+(?:[/?#]|$)/.test(trimmed)
  if (hasOtherScheme) return ''
  const candidate = explicitHttp
    ? trimmed
    : trimmed.startsWith('//')
      ? `https:${trimmed}`
      : `https://${trimmed}`
  try {
    const url = new URL(candidate)
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return ''
    if (!url.hostname) return ''
    return url.toString()
  } catch {
    return ''
  }
}

export function parseMoneyBR(value: string | number | null | undefined): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : 0
  const raw = String(value ?? '').trim()
  if (!raw) return 0
  const normalized = raw.replace(/\./g, '').replace(',', '.')
  const parsed = parseFloat(normalized)
  return Number.isNaN(parsed) ? 0 : parsed
}

export function isValidEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value)
}

export function isOpenLead(stage: string): boolean {
  return stage !== 'won' && stage !== 'lost'
}
