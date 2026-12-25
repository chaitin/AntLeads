import { useEffect, useRef, useState, type FormEvent } from 'react'
import { RefreshCw } from 'lucide-react'
import { useTranslation } from '../i18n'
import type { CompanyView, CompanyTimelineItem } from '../data/companyView'
import { captureCompanyFromLinkedIn } from '../services/linkedinBridge'
import {
  LEAD_STAGES,
  TOUCH_CHANNELS,
  formatBRL,
  formatDateBR,
  normalizeLinkedInUrl,
  todayISO,
} from '../data/leads'
import { companiesApi } from '../services/api'
import type {
  CompanyDetail,
  CompanySummary,
  DecisionRole,
  Lead,
  LeadInteraction,
} from '../types'

const DECISION_ROLE_LABELS: Record<DecisionRole, string> = {
  decision_maker: 'Decisor',
  influencer: 'Influenciador',
  user: 'Usuário',
  other: 'Outro',
}

const DECISION_ROLES: DecisionRole[] = ['decision_maker', 'influencer', 'user', 'other']

function stageColorVar(stage: string): string {
  const match = LEAD_STAGES.find((item) => item.value === stage)
  return match ? `var(${match.colorVar})` : 'var(--lf-faint)'
}

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: string } } })?.response?.data?.detail
  return typeof detail === 'string' && detail.trim() ? detail : fallback
}

interface CompanyFormState {
  name: string
  sector: string
  city: string
  site: string
  linkedin: string
  stage: string
  owner: string
  estimated_value: string
  next_action_date: string
  next_message: string
  next_touch_date: string
  archived: boolean
}

interface ContactFormState {
  name: string
  title: string
  decision_role: DecisionRole
  email: string
  phone: string
  linkedin: string
  site: string
  website: string
  aniversario: string
  notes: string
}

function formFromSummary(summary: CompanySummary): CompanyFormState {
  return {
    name: summary.name ?? '',
    sector: summary.sector ?? '',
    city: summary.city ?? '',
    site: summary.site ?? '',
    linkedin: summary.linkedin ?? '',
    stage: summary.stage ?? 'new',
    owner: summary.owner ?? '',
    estimated_value:
      summary.estimated_value === null || summary.estimated_value === undefined
        ? ''
        : String(summary.estimated_value),
    next_action_date: summary.next_action_date ?? '',
    next_message: summary.next_message ?? '',
    next_touch_date: summary.next_touch_date ?? '',
    archived: Boolean(summary.archived_at),
  }
}

function formFromContact(contact: Lead): ContactFormState {
  const info = contact.contact_info ?? {}
  return {
    name: contact.name ?? '',
    title: info.title ?? '',
    decision_role: (contact.decision_role ?? 'other') as DecisionRole,
    email: info.email ?? '',
    phone: info.phone ?? '',
    linkedin: info.linkedin ?? '',
    site: info.site ?? '',
    website: info.website ?? '',
    aniversario: info.aniversario ?? '',
    notes: contact.notes ?? '',
  }
}

function timelineFromApi(detail: CompanyDetail): CompanyTimelineItem[] {
  return detail.timeline.map((item) => ({
    id: item.id,
    contactId: item.contact_id ?? '',
    contactName: item.contact_name || '—',
    channel: (item.channel || item.type || 'note') as LeadInteraction['type'],
    date: item.date ?? '',
    summary: item.summary ?? '',
    text: item.text ?? '',
    author: item.author ?? null,
    createdAt: item.created_at,
  }))
}

export default function CompanyPanel({
  company,
  onClose,
  onOpenContact,
  onCompanyChanged,
  notify,
}: {
  company: CompanyView
  onClose: () => void
  onOpenContact: (contactId: string) => void
  onCompanyChanged?: () => void
  notify?: (message: string) => void
}) {
  const { t } = useTranslation()
  const closeRef = useRef<HTMLButtonElement>(null)
  const titleId = `lf-company-title-${company.key.replace(/[^a-zA-Z0-9_-]/g, '-')}`
  const companyId = company.companyId
  const canEdit = Boolean(companyId)
  const [detail, setDetail] = useState<CompanyDetail | null>(null)
  const [loadingDetail, setLoadingDetail] = useState(Boolean(companyId))
  const [error, setError] = useState('')
  const [editingCompany, setEditingCompany] = useState(false)
  const [savingCompany, setSavingCompany] = useState(false)
  const [refreshingCompany, setRefreshingCompany] = useState(false)
  const [companyForm, setCompanyForm] = useState<CompanyFormState | null>(null)
  const [editingContactId, setEditingContactId] = useState<string | null>(null)
  const [contactForm, setContactForm] = useState<ContactFormState | null>(null)
  const [savingContact, setSavingContact] = useState(false)
  const [touchChannel, setTouchChannel] = useState<string>(TOUCH_CHANNELS[0])
  const [touchContactId, setTouchContactId] = useState('')
  const [touchDate, setTouchDate] = useState(todayISO())
  const [touchSummary, setTouchSummary] = useState('')
  const [touchText, setTouchText] = useState('')
  const [savingTouch, setSavingTouch] = useState(false)

  const loadDetail = async () => {
    if (!companyId) return
    setLoadingDetail(true)
    try {
      const fresh = await companiesApi.get(companyId)
      setDetail(fresh)
      setError('')
    } catch (err) {
      setError(errorDetail(err, t('Could not load company')))
    } finally {
      setLoadingDetail(false)
    }
  }

  useEffect(() => {
    setDetail(null)
    setEditingCompany(false)
    setRefreshingCompany(false)
    setCompanyForm(null)
    setEditingContactId(null)
    setContactForm(null)
    if (companyId) {
      void loadDetail()
    } else {
      setLoadingDetail(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId])

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null
    closeRef.current?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && document.querySelectorAll('.lf-drawer').length === 1) {
        event.preventDefault()
        onClose()
      }
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      previous?.focus?.()
    }
  }, [onClose])

  const displayName = company.isNoCompany ? t('No company') : company.name
  const summary = detail?.company
  const contacts = detail?.contacts ?? company.contacts
  const timeline = detail ? timelineFromApi(detail) : company.timeline
  const displayStage = summary?.stage ?? company.stage
  const displayValue =
    summary?.estimated_value === null || summary?.estimated_value === undefined
      ? company.estimatedValue
      : Number(summary.estimated_value) || 0
  const displayOwner = summary?.owner ?? (company.owners.length ? company.owners.join(', ') : t('Unassigned'))
  const displayNextAction = summary?.next_action_date ?? company.nextActionDate
  const displayNextTouch = summary?.next_touch_date ?? null
  const displayNextMessage = summary?.next_message ?? company.nextMessage
  const isArchived = Boolean(summary?.archived_at)

  const startEditingCompany = () => {
    if (!summary) return
    setCompanyForm(formFromSummary(summary))
    setEditingCompany(true)
    setError('')
  }

  const saveCompany = async () => {
    if (!companyId || !companyForm) return
    setSavingCompany(true)
    setError('')
    try {
      const payload: Partial<CompanySummary> = {
        name: companyForm.name.trim(),
        sector: companyForm.sector.trim() || null,
        city: companyForm.city.trim() || null,
        site: companyForm.site.trim() || null,
        linkedin: companyForm.linkedin.trim()
          ? normalizeLinkedInUrl(companyForm.linkedin.trim())
          : null,
        stage: companyForm.stage as CompanySummary['stage'],
        owner: companyForm.owner.trim() || null,
        estimated_value:
          companyForm.estimated_value.trim() === ''
            ? null
            : Number(companyForm.estimated_value.replace(',', '.')),
        next_action_date: companyForm.next_action_date || null,
        next_message: companyForm.next_message.trim() || null,
        next_touch_date: companyForm.next_touch_date || null,
        archived_at: companyForm.archived
          ? summary?.archived_at ?? new Date().toISOString()
          : null,
      }
      await companiesApi.update(companyId, payload)
      await loadDetail()
      setEditingCompany(false)
      onCompanyChanged?.()
    } catch (err) {
      setError(errorDetail(err, t('Could not save changes')))
    } finally {
      setSavingCompany(false)
    }
  }

  const refreshCompanyFromLinkedIn = async () => {
    if (!companyId || !summary) return
    setRefreshingCompany(true)
    setError('')
    try {
      const result = await captureCompanyFromLinkedIn({
        companyId,
        companyName: summary.name || company.name,
        linkedinUrl: summary.linkedin || null,
      })
      if (!result.matched) {
        throw new Error(result.detail || t('Could not refresh company from LinkedIn'))
      }
      await loadDetail()
      onCompanyChanged?.()
      const changedLabels = (result.fields || [])
        .filter((field) => field.changed)
        .map((field) => field.label)
        .filter(Boolean)
      const updated = changedLabels.length
        ? changedLabels
        : (result.updated_fields || []).filter(Boolean)
      if (updated.length) {
        notify?.(
          t('Company refreshed from LinkedIn ({{fields}})', { fields: updated.join(', ') })
        )
      } else if (result.detail) {
        notify?.(result.detail)
      } else {
        notify?.(t('Company refreshed from LinkedIn'))
      }
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : errorDetail(err, t('Could not refresh company from LinkedIn'))
      )
    } finally {
      setRefreshingCompany(false)
    }
  }

  const startEditingContact = (contact: Lead) => {
    setEditingContactId(contact.id)
    setContactForm(formFromContact(contact))
    setError('')
  }

  const saveContact = async (contactId: string) => {
    if (!companyId || !contactForm) return
    if (!contactForm.name.trim()) {
      setError(t('Enter the lead name.'))
      return
    }
    setSavingContact(true)
    setError('')
    try {
      await companiesApi.updateContact(companyId, contactId, {
        name: contactForm.name.trim(),
        title: contactForm.title.trim() || null,
        decision_role: contactForm.decision_role,
        email: contactForm.email.trim() || null,
        phone: contactForm.phone.trim() || null,
        linkedin: contactForm.linkedin.trim() || null,
        site: contactForm.site.trim() || null,
        website: contactForm.website.trim() || null,
        aniversario: contactForm.aniversario.trim() || null,
        notes: contactForm.notes.trim() || null,
      })
      await loadDetail()
      setEditingContactId(null)
      setContactForm(null)
      onCompanyChanged?.()
    } catch (err) {
      setError(errorDetail(err, t('Could not save changes')))
    } finally {
      setSavingContact(false)
    }
  }

  const submitTouch = async (event: FormEvent) => {
    event.preventDefault()
    if (!companyId) return
    setSavingTouch(true)
    setError('')
    try {
      await companiesApi.addTouch(companyId, {
        channel: touchChannel,
        contact_id: touchContactId || undefined,
        date: touchDate || undefined,
        summary: touchSummary.trim() || undefined,
        text: touchText.trim(),
      })
      await loadDetail()
      setTouchSummary('')
      setTouchText('')
      onCompanyChanged?.()
    } catch (err) {
      setError(errorDetail(err, t('Could not save touch')))
    } finally {
      setSavingTouch(false)
    }
  }

  return (
    <>
      <div className="lf-scrim" onClick={onClose} />
      <aside
        className="lf-drawer lf-company-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="lf-dhead">
          <div>
            <h2 id={titleId}>{displayName}</h2>
            <div className="lf-sub">
              {t('{{count}} contacts', { count: contacts.length })}
              {isArchived && ` · ${t('Archived')}`}
            </div>
          </div>
          <button type="button" className="lf-btn lf-ghost" onClick={onClose} ref={closeRef}>
            {t('Close')}
          </button>
        </div>

        {company.nameVariants.length > 1 && (
          <div className="lf-comp-variants">
            <span className="lf-sub">{t('Name variants')}:</span>{' '}
            {company.nameVariants.map((variant) => (
              <span className="lf-tag" key={variant}>
                {variant}
              </span>
            ))}
          </div>
        )}
        {company.needsReview && (
          <div className="lf-alert lf-alert-warning" role="note">
            {t('Potential duplicate company name — review')}
          </div>
        )}
        {!canEdit && (
          <div className="lf-alert lf-alert-warning" role="note">
            {t('Contact without a persisted company. Link a company via lead edit.')}
          </div>
        )}
        {error && (
          <div className="lf-alert lf-alert-warning" role="alert">
            {error}
          </div>
        )}
        {loadingDetail && <div className="lf-sub">{t('Loading...')}</div>}

        <div className="lf-section lf-first-section">
          <div className="lf-section-head">
            <h3>{t('Company summary')}</h3>
            {canEdit && !editingCompany && (
              <div className="lf-company-head-actions">
                <button
                  type="button"
                  className="lf-btn"
                  onClick={() => void refreshCompanyFromLinkedIn()}
                  disabled={refreshingCompany || !summary}
                  title={t('Refresh from LinkedIn')}
                >
                  <RefreshCw size={14} aria-hidden="true" />
                  {refreshingCompany ? t('Refreshing...') : t('Refresh from LinkedIn')}
                </button>
                <button type="button" className="lf-btn" onClick={startEditingCompany}>
                  {t('Edit company')}
                </button>
              </div>
            )}
          </div>
          {editingCompany && companyForm ? (
            <form
              className="lf-company-form"
              onSubmit={(event) => {
                event.preventDefault()
                void saveCompany()
              }}
            >
              <label className="lf-field">
                <span className="lf-label">{t('Company')}</span>
                <input
                  className="lf-input"
                  value={companyForm.name}
                  onChange={(event) =>
                    setCompanyForm({ ...companyForm, name: event.target.value })
                  }
                  required
                  maxLength={255}
                />
              </label>
              <div className="lf-grid2">
                <label className="lf-field">
                  <span className="lf-label">{t('Sector')}</span>
                  <input
                    className="lf-input"
                    value={companyForm.sector}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, sector: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('City')}</span>
                  <input
                    className="lf-input"
                    value={companyForm.city}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, city: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Website')}</span>
                  <input
                    className="lf-input"
                    value={companyForm.site}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, site: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">LinkedIn</span>
                  <input
                    className="lf-input"
                    type="text"
                    inputMode="url"
                    placeholder="https://www.linkedin.com/company/..."
                    value={companyForm.linkedin}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, linkedin: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Stage')}</span>
                  <select
                    className="lf-select"
                    value={companyForm.stage}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, stage: event.target.value })
                    }
                  >
                    {LEAD_STAGES.map((stage) => (
                      <option key={stage.value} value={stage.value}>
                        {t(stage.value)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Responsible')}</span>
                  <input
                    className="lf-input"
                    value={companyForm.owner}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, owner: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Value')}</span>
                  <input
                    className="lf-input"
                    type="number"
                    min="0"
                    step="0.01"
                    value={companyForm.estimated_value}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, estimated_value: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Next action')}</span>
                  <input
                    className="lf-input"
                    type="date"
                    value={companyForm.next_action_date}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, next_action_date: event.target.value })
                    }
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Next touch')}</span>
                  <input
                    className="lf-input"
                    type="date"
                    value={companyForm.next_touch_date}
                    onChange={(event) =>
                      setCompanyForm({ ...companyForm, next_touch_date: event.target.value })
                    }
                  />
                </label>
              </div>
              <label className="lf-field">
                <span className="lf-label">{t('Next message')}</span>
                <textarea
                  className="lf-input lf-textarea"
                  rows={3}
                  maxLength={2000}
                  value={companyForm.next_message}
                  onChange={(event) =>
                    setCompanyForm({ ...companyForm, next_message: event.target.value })
                  }
                />
              </label>
              <label className="lf-check">
                <input
                  type="checkbox"
                  checked={companyForm.archived}
                  onChange={(event) =>
                    setCompanyForm({ ...companyForm, archived: event.target.checked })
                  }
                />
                {t('Archived (outside active funnel and stats)')}
              </label>
              <div className="lf-contact-actions">
                <button type="submit" className="lf-btn lf-primary" disabled={savingCompany}>
                  {savingCompany ? t('Saving...') : t('Save company')}
                </button>
                <button
                  type="button"
                  className="lf-btn"
                  onClick={() => setEditingCompany(false)}
                  disabled={savingCompany}
                >
                  {t('Cancel')}
                </button>
              </div>
            </form>
          ) : (
            <div className="lf-grid2">
              <div>
                <span className="lf-label">{t('Stage')}</span>
                <div>
                  <span
                    className="lf-stage"
                    style={{ background: stageColorVar(displayStage), color: 'var(--lf-bg)' }}
                  >
                    {t(displayStage)}
                  </span>
                </div>
                {company.hasDivergentStages && (
                  <div className="lf-warn lf-hint">{t('Divergent stages')}</div>
                )}
              </div>
              <div>
                <span className="lf-label">{t('Value')}</span>
                <div>{formatBRL(displayValue)}</div>
              </div>
              <div>
                <span className="lf-label">{t('Responsible')}</span>
                <div>{displayOwner}</div>
              </div>
              <div>
                <span className="lf-label">{t('Next action')}</span>
                <div>{displayNextAction ? formatDateBR(displayNextAction) : t('No action')}</div>
              </div>
              <div>
                <span className="lf-label">{t('Next touch')}</span>
                <div>{displayNextTouch ? formatDateBR(displayNextTouch) : '—'}</div>
              </div>
              {(summary?.sector || summary?.city || summary?.site) && (
                <div>
                  <span className="lf-label">{t('Company details')}</span>
                  <div>
                    {[summary?.sector, summary?.city, summary?.site].filter(Boolean).join(' · ')}
                  </div>
                </div>
              )}
              <div>
                <span className="lf-label">LinkedIn</span>
                <div>
                  {summary?.linkedin ? (
                    <a
                      href={normalizeLinkedInUrl(summary.linkedin)}
                      target="_blank"
                      rel="noopener noreferrer"
                    >
                      {summary.linkedin}
                    </a>
                  ) : (
                    '—'
                  )}
                </div>
              </div>
              <div className="lf-comp-message">
                <span className="lf-label">{t('Next message')}</span>
                <div>{displayNextMessage || '—'}</div>
              </div>
            </div>
          )}
        </div>

        <div className="lf-section">
          <h3>{t('Contacts ({{count}})', { count: contacts.length })}</h3>
          <div className="lf-comp-contacts">
            {contacts.map((contact) => {
              const info = contact.contact_info ?? {}
              const linkedin = info.linkedin ? normalizeLinkedInUrl(info.linkedin) : ''
              const role = (contact.decision_role ?? 'other') as DecisionRole
              const isEditing = editingContactId === contact.id && contactForm
              return (
                <article className="lf-contact-card" key={contact.id}>
                  <div className="lf-contact-head">
                    <div>
                      <b>{contact.name}</b>
                      {info.title && <div className="lf-sub">{info.title}</div>}
                      <div className="lf-role-badge">
                        {DECISION_ROLE_LABELS[role] ?? role}
                      </div>
                    </div>
                    <span
                      className="lf-stage"
                      style={{ background: stageColorVar(contact.stage), color: 'var(--lf-bg)' }}
                    >
                      {t(contact.stage)}
                    </span>
                  </div>
                  {isEditing && contactForm ? (
                    <form
                      className="lf-contact-form"
                      onSubmit={(event) => {
                        event.preventDefault()
                        void saveContact(contact.id)
                      }}
                    >
                      <div className="lf-grid2">
                        <label className="lf-field">
                          <span className="lf-label">{t('Name')}</span>
                          <input
                            className="lf-input"
                            value={contactForm.name}
                            required
                            maxLength={200}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, name: event.target.value })
                            }
                          />
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">{t('Title')}</span>
                          <input
                            className="lf-input"
                            value={contactForm.title}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, title: event.target.value })
                            }
                          />
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">{t('Decision role')}</span>
                          <select
                            className="lf-select"
                            value={contactForm.decision_role}
                            onChange={(event) =>
                              setContactForm({
                                ...contactForm,
                                decision_role: event.target.value as DecisionRole,
                              })
                            }
                          >
                            {DECISION_ROLES.map((item) => (
                              <option key={item} value={item}>
                                {DECISION_ROLE_LABELS[item]}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">{t('Email')}</span>
                          <input
                            className="lf-input"
                            type="email"
                            value={contactForm.email}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, email: event.target.value })
                            }
                          />
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">{t('Phone')}</span>
                          <input
                            className="lf-input"
                            value={contactForm.phone}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, phone: event.target.value })
                            }
                          />
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">LinkedIn</span>
                          <input
                            className="lf-input"
                            value={contactForm.linkedin}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, linkedin: event.target.value })
                            }
                          />
                        </label>
                        <label className="lf-field">
                          <span className="lf-label">{t('Birthday')}</span>
                          <input
                            className="lf-input"
                            value={contactForm.aniversario}
                            onChange={(event) =>
                              setContactForm({ ...contactForm, aniversario: event.target.value })
                            }
                          />
                        </label>
                      </div>
                      <label className="lf-field">
                        <span className="lf-label">{t('Notes')}</span>
                        <textarea
                          className="lf-input lf-textarea"
                          rows={2}
                          value={contactForm.notes}
                          onChange={(event) =>
                            setContactForm({ ...contactForm, notes: event.target.value })
                          }
                        />
                      </label>
                      <div className="lf-contact-actions">
                        <button
                          type="submit"
                          className="lf-btn lf-primary"
                          disabled={savingContact}
                        >
                          {savingContact ? t('Saving...') : t('Save contact')}
                        </button>
                        <button
                          type="button"
                          className="lf-btn"
                          onClick={() => {
                            setEditingContactId(null)
                            setContactForm(null)
                          }}
                          disabled={savingContact}
                        >
                          {t('Cancel')}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <>
                      <div className="lf-contact-links">
                        {info.email && (
                          <div>
                            <span className="lf-label">{t('Email')}:</span>{' '}
                            <a href={`mailto:${info.email}`}>{info.email}</a>
                          </div>
                        )}
                        {info.phone && (
                          <div>
                            <span className="lf-label">{t('Phone')}:</span> {info.phone}
                          </div>
                        )}
                        {linkedin && (
                          <div>
                            <span className="lf-label">LinkedIn:</span>{' '}
                            <a href={linkedin} target="_blank" rel="noopener noreferrer">
                              {info.linkedin}
                            </a>
                          </div>
                        )}
                        {info.aniversario && (
                          <div>
                            <span className="lf-label">{t('Birthday')}:</span>{' '}
                            {info.aniversario}
                          </div>
                        )}
                      </div>
                      <div className="lf-contact-actions">
                        {canEdit && (
                          <button
                            type="button"
                            className="lf-btn"
                            onClick={() => startEditingContact(contact)}
                          >
                            {t('Edit contact')}
                          </button>
                        )}
                        <button
                          type="button"
                          className="lf-btn"
                          onClick={() => onOpenContact(contact.id)}
                        >
                          {t('Open contact')}
                        </button>
                      </div>
                    </>
                  )}
                </article>
              )
            })}
          </div>
        </div>

        <div className="lf-section">
          <h3>{t('Touch history ({{count}})', { count: timeline.length })}</h3>
          {canEdit && (
            <form className="lf-touch-form" onSubmit={submitTouch}>
              <div className="lf-grid2">
                <label className="lf-field">
                  <span className="lf-label">{t('Channel')}</span>
                  <select
                    className="lf-select"
                    value={touchChannel}
                    onChange={(event) => setTouchChannel(event.target.value)}
                  >
                    {TOUCH_CHANNELS.map((channel) => (
                      <option key={channel} value={channel}>
                        {t(channel)}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Contact')}</span>
                  <select
                    className="lf-select"
                    value={touchContactId}
                    onChange={(event) => setTouchContactId(event.target.value)}
                  >
                    <option value="">{t('Company touch')}</option>
                    {contacts.map((contact) => (
                      <option key={contact.id} value={contact.id}>
                        {contact.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Date')}</span>
                  <input
                    className="lf-input"
                    type="date"
                    value={touchDate}
                    onChange={(event) => setTouchDate(event.target.value)}
                  />
                </label>
                <label className="lf-field">
                  <span className="lf-label">{t('Summary')}</span>
                  <input
                    className="lf-input"
                    value={touchSummary}
                    onChange={(event) => setTouchSummary(event.target.value)}
                    maxLength={200}
                  />
                </label>
              </div>
              <label className="lf-field">
                <span className="lf-label">{t('Touch text')}</span>
                <textarea
                  className="lf-input lf-textarea"
                  rows={2}
                  value={touchText}
                  onChange={(event) => setTouchText(event.target.value)}
                  disabled={savingTouch}
                />
              </label>
              <button
                type="submit"
                className="lf-btn lf-primary"
                disabled={savingTouch || (!touchText.trim() && !touchSummary.trim())}
              >
                {savingTouch ? t('Saving...') : t('Log touch')}
              </button>
            </form>
          )}
          {timeline.length ? (
            <div className="lf-timeline">
              {timeline.map((item, index) => (
                <article className="lf-evt" key={item.id ?? `${item.contactId}-${item.date}-${index}`}>
                  <small>
                    {formatDateBR(item.date)} · {t(item.channel)} · {item.contactName}
                    {item.author ? ` · ${item.author}` : ''}
                  </small>
                  {item.summary && (
                    <p className="lf-touch-summary" title={item.summary}>
                      {item.summary}
                    </p>
                  )}
                  {item.text && (
                    <details className="lf-touch-details">
                      <summary>{t('View text')}</summary>
                      <div className="lf-touch-text">{item.text}</div>
                    </details>
                  )}
                </article>
              ))}
            </div>
          ) : (
            <div className="lf-sub">{t('No touches recorded.')}</div>
          )}
        </div>
      </aside>
    </>
  )
}
