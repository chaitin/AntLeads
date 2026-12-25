import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ChevronDown, ChevronUp, Eye, EyeOff, RefreshCw } from 'lucide-react'
import {
  LARGE_COMPANY_VIEW_THRESHOLD,
  authApi,
  companiesApi,
  fetchAllLeadsPages,
  leadsApi,
  teamApi,
  type AllLeadsResponse,
} from '../services/api'
import { useTranslation } from '../i18n'
import { buildCompanyView, type CompanyView } from '../data/companyView'
import CompanyPanel from '../components/CompanyPanel'
import {
  ViewLayoutToggle,
  ViewScopeToggle,
  useViewLayout,
  useViewScope,
} from '../components/ViewScopeToggle'
import {
  INITIAL_STAGES,
  LEAD_SOURCES,
  LEAD_STAGES,
  TOUCH_CHANNELS,
  formatBRL,
  formatDateBR,
  isOpenLead,
  isValidEmail,
  normalizeLinkedInUrl,
  normalizeWebsiteUrl,
  parseMoneyBR,
  todayISO,
  type LeadViewMode,
  type SortKey,
} from '../data/leads'
import type { CompanyListResponse, CompanySummary, InteractionType, Lead, User } from '../types'
import { captureLeadContactFromLinkedIn } from '../services/linkedinBridge'
import '../leads.css'

interface LeadsResponse {
  leads: Lead[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

type SortState = { key: SortKey | null; dir: 1 | -1 }
type LeadStageDef = (typeof LEAD_STAGES)[number]

const KANBAN_COLLAPSED_KEY = 'antleads.kanbanCollapsedStages'
const KANBAN_HIDDEN_KEY = 'antleads.kanbanHiddenStages'
const VALID_STAGE_VALUES = new Set<string>(LEAD_STAGES.map((stage) => stage.value))

function readStageList(key: string): string[] {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return []
    return parsed.filter(
      (value): value is string => typeof value === 'string' && VALID_STAGE_VALUES.has(value)
    )
  } catch {
    return []
  }
}

const stageColorVar = (stage: string): string => {
  const match = LEAD_STAGES.find((item) => item.value === stage)
  return match ? `var(${match.colorVar})` : 'var(--lf-faint)'
}

export default function LeadsPage() {
  const { t, locale } = useTranslation()
  const queryClient = useQueryClient()
  const [searchParams] = useSearchParams()
  const [scope, setScope] = useViewScope()
  const [view, setView] = useViewLayout()
  const [search, setSearch] = useState('')
  const [collapsedStages, setCollapsedStages] = useState<string[]>(() =>
    readStageList(KANBAN_COLLAPSED_KEY)
  )
  const [hiddenStages, setHiddenStages] = useState<string[]>(() => readStageList(KANBAN_HIDDEN_KEY))
  const [openId, setOpenId] = useState<string | null>(null)
  const [activeCompanyKey, setActiveCompanyKey] = useState<string | null>(null)
  const [draggingId, setDraggingId] = useState<string | null>(null)
  const [dragOverStage, setDragOverStage] = useState<string | null>(null)
  const [sort, setSort] = useState<SortState>({ key: null, dir: 1 })
  const [showNew, setShowNew] = useState(false)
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

  useEffect(() => {
    try {
      window.sessionStorage.setItem('antleads:leadsFilters', JSON.stringify({ search }))
    } catch {
      // ignore storage errors
    }
  }, [search])

  useEffect(() => {
    try {
      window.localStorage.setItem(KANBAN_COLLAPSED_KEY, JSON.stringify(collapsedStages))
    } catch {
      // ignore storage errors
    }
  }, [collapsedStages])

  useEffect(() => {
    try {
      window.localStorage.setItem(KANBAN_HIDDEN_KEY, JSON.stringify(hiddenStages))
    } catch {
      // ignore storage errors
    }
  }, [hiddenStages])

  const { data: currentUser } = useQuery<User>({
    queryKey: ['auth'],
    queryFn: authApi.me,
    retry: false,
  })

  const { data: teamUsers = [] } = useQuery<string[]>({
    queryKey: ['team-users'],
    queryFn: teamApi.list,
    retry: false,
  })

  const { data: peopleData, isLoading: peopleLoading } = useQuery<LeadsResponse>({
    queryKey: ['leads', 'all'],
    queryFn: async () => {
      const response = await leadsApi.getAll({ page: 1, page_size: 500 })
      return response as LeadsResponse
    },
    enabled: scope === 'people',
    refetchOnWindowFocus: true,
  })

  const { data: companyData, isLoading: companyLoading } = useQuery<AllLeadsResponse>({
    queryKey: ['leads', 'all-pages'],
    queryFn: fetchAllLeadsPages,
    enabled: scope === 'companies',
    refetchOnWindowFocus: true,
  })

  const { data: companiesData } = useQuery<CompanyListResponse>({
    queryKey: ['companies'],
    queryFn: companiesApi.list,
    enabled: scope === 'companies',
    refetchOnWindowFocus: true,
  })
  const persistedCompanies = useMemo(
    () => new Map((companiesData?.companies ?? []).map((item) => [item.id, item])),
    [companiesData]
  )

  const leads = scope === 'companies' ? companyData?.leads ?? [] : peopleData?.leads ?? []
  const isLoading = scope === 'companies' ? companyLoading : peopleLoading

  const setLeads = (updater: (current: Lead[]) => Lead[]) => {
    queryClient.setQueryData<LeadsResponse>(['leads', 'all'], (old) =>
      old ? { ...old, leads: updater(old.leads) } : old
    )
    queryClient.setQueryData<AllLeadsResponse>(['leads', 'all-pages'], (old) =>
      old ? { ...old, leads: updater(old.leads) } : old
    )
  }

  const invalidateLeads = () => {
    queryClient.invalidateQueries({ queryKey: ['leads'] })
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
  }

  const updateLeadRequest = async (id: string, updates: Partial<Lead>) => {
    const updated = (await leadsApi.update(id, updates)) as Lead
    setLeads((current) => current.map((lead) => (lead.id === id ? updated : lead)))
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    return updated
  }

  const refreshLead = async (id: string): Promise<Lead> => {
    const fresh = (await leadsApi.getById(id)) as Lead
    setLeads((current) => current.map((lead) => (lead.id === id ? fresh : lead)))
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    queryClient.invalidateQueries({ queryKey: ['funnel'] })
    return fresh
  }

  const moveLead = async (leadId: string, stage: string) => {
    const lead = leads.find((item) => item.id === leadId)
    if (!lead || lead.stage === stage) return
    setLeads((current) =>
      current.map((item) => (item.id === leadId ? { ...item, stage: stage as Lead['stage'] } : item))
    )
    try {
      const updated = (await leadsApi.update(leadId, { stage: stage as Lead['stage'] })) as Lead
      setLeads((current) => current.map((item) => (item.id === leadId ? updated : item)))
      queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
      notify(t('{{name}} moved to {{stage}}', { name: lead.name, stage: t(stage) }))
    } catch {
      invalidateLeads()
      notify(t('Could not update lead'))
    }
  }

  const changeStage = async (lead: Lead, stage: string) => {
    if (lead.stage === stage) return
    setLeads((current) =>
      current.map((item) => (item.id === lead.id ? { ...item, stage: stage as Lead['stage'] } : item))
    )
    try {
      await updateLeadRequest(lead.id, { stage: stage as Lead['stage'] })
      notify(t('Stage: {{stage}}', { stage: t(stage) }))
    } catch {
      invalidateLeads()
      notify(t('Could not update lead'))
    }
  }

  const createLead = async (payload: Partial<Lead>) => {
    const created = (await leadsApi.create(payload)) as Lead
    setLeads((current) => [created, ...current])
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    return created
  }

  const saveLead = async (id: string, updates: Partial<Lead>) => {
    await updateLeadRequest(id, updates)
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    queryClient.invalidateQueries({ queryKey: ['funnel'] })
    setOpenId(null)
    notify(t('Changes saved'))
  }

  const deleteLead = async (id: string) => {
    await leadsApi.delete(id)
    setLeads((current) => current.filter((lead) => lead.id !== id))
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    setOpenId(null)
    notify(t('Lead deleted'))
  }

  const addInteraction = async (
    id: string,
    payload: { type: InteractionType; text: string; date?: string; summary?: string | null }
  ) => {
    const interaction = await leadsApi.addInteraction(id, payload)
    setLeads((current) =>
      current.map((lead) =>
        lead.id === id
          ? { ...lead, interactions: [...(lead.interactions ?? []), interaction] }
          : lead
      )
    )
    notify(t('Touch logged'))
  }

  const ownerNames = useMemo(() => {
    const set = new Set<string>(teamUsers)
    if (currentUser?.username) set.add(currentUser.username)
    return Array.from(set)
  }, [teamUsers, currentUser])

  const filteredLeads = useMemo(() => {
    const query = search.trim().toLowerCase()
    return leads.filter((lead) => {
      if (!query) return true
      return [
        lead.name,
        lead.contact_info?.company,
        lead.contact_info?.email,
        lead.contact_info?.linkedin,
      ].some((value) => (value ?? '').toLowerCase().includes(query))
    })
  }, [leads, search])

  const companyViewsAll = useMemo(() => buildCompanyView(leads), [leads])
  const companyViewsFiltered = useMemo(
    () => buildCompanyView(filteredLeads),
    [filteredLeads]
  )
  const activeCompany = activeCompanyKey
    ? companyViewsAll.find((company) => company.key === activeCompanyKey) ?? null
    : null

  useEffect(() => {
    if (scope !== 'companies') setActiveCompanyKey(null)
  }, [scope])

  useEffect(() => {
    const leadParam = searchParams.get('lead')
    if (leadParam && leads.some((lead) => lead.id === leadParam)) {
      setOpenId(leadParam)
      setActiveCompanyKey(null)
    }
  }, [searchParams, leads])

  const sortedLeads = useMemo(() => {
    if (!sort.key) return filteredLeads
    const key = sort.key
    const getValue = (lead: Lead): string | number => {
      if (key === 'name') return lead.name
      if (key === 'company') return lead.contact_info?.company ?? ''
      if (key === 'score') return lead.score
      if (key === 'source') return t(lead.source)
      if (key === 'stage') return t(lead.stage)
      return lead.estimated_value ?? 0
    }
    return [...filteredLeads].sort((a, b) => {
      const x = getValue(a)
      const y = getValue(b)
      const result =
        typeof x === 'string' && typeof y === 'string'
          ? x.localeCompare(y, locale)
          : Number(x) - Number(y)
      return result * sort.dir
    })
  }, [filteredLeads, sort, locale, t])

  const openLeads = leads.filter((lead) => isOpenLead(lead.stage))
  const seenPipelineCompanies = new Set<string>()
  const countedOpenLeads = openLeads.filter((lead) => {
    if (!lead.company_id) return true
    if (seenPipelineCompanies.has(lead.company_id)) return false
    seenPipelineCompanies.add(lead.company_id)
    return true
  })
  const pipeline = countedOpenLeads.reduce((sum, lead) => sum + (lead.estimated_value ?? 0), 0)
  const weighted = Math.round(
    countedOpenLeads.reduce(
      (sum, lead) => sum + (lead.estimated_value ?? 0) * (lead.score / 100),
      0
    )
  )
  const today = todayISO()
  const lateCount = openLeads.filter(
    (lead) => lead.next_action_date && lead.next_action_date < today
  ).length
  const refreshCompanyData = () => {
    queryClient.invalidateQueries({ queryKey: ['leads'] })
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    queryClient.invalidateQueries({ queryKey: ['funnel'] })
  }
  const moveCompany = async (companyKey: string, stage: string) => {
    const company = companyViewsAll.find((item) => item.key === companyKey)
    if (!company || company.stage === stage || !company.companyId) return
    try {
      await companiesApi.update(company.companyId, { stage: stage as Lead['stage'] })
      refreshCompanyData()
      notify(t('{{name}} moved to {{stage}}', { name: company.name, stage: t(stage) }))
    } catch {
      refreshCompanyData()
      notify(t('Could not update company'))
    }
  }
  const companyPipeline = companyViewsAll.reduce((sum, company) => sum + company.estimatedValue, 0)
  const companyLateCount = companyViewsAll.filter(
    (company) => company.nextActionDate && company.nextActionDate < today
  ).length
  const hasFilters = Boolean(search.trim())
  const activeLead = openId ? leads.find((lead) => lead.id === openId) ?? null : null
  const visibleStages = LEAD_STAGES.filter((stage) => !hiddenStages.includes(stage.value))
  const hiddenStageDefs = LEAD_STAGES.filter((stage) => hiddenStages.includes(stage.value))
  const toggleCollapse = (stage: string) => {
    setCollapsedStages((current) =>
      current.includes(stage) ? current.filter((value) => value !== stage) : [...current, stage]
    )
  }
  const hideStage = (stage: string) => {
    setHiddenStages((current) => (current.includes(stage) ? current : [...current, stage]))
    setCollapsedStages((current) => current.filter((value) => value !== stage))
    setDragOverStage(null)
  }
  const showStage = (stage: string) => {
    setHiddenStages((current) => current.filter((value) => value !== stage))
  }
  const showAllStages = () => setHiddenStages([])

  const handleSort = (key: SortKey) => {
    setSort((current) => {
      if (current.key === key) return { key, dir: current.dir === 1 ? -1 : 1 }
      return { key, dir: key === 'score' || key === 'value' ? -1 : 1 }
    })
  }

  return (
    <div className="lf-page">
      <div className="lf-wrap">
        <header className="lf-top">
          <div>
            <h1 className="lf-title">{t('Lead funnel')}</h1>
            <div className="lf-sub">
              {scope === 'companies'
                ? t('{{count}} companies, {{contacts}} contacts', {
                    count: companyViewsAll.length,
                    contacts: leads.length,
                  })
                : t('{{count}} leads, {{open}} open', {
                    count: leads.length,
                    open: openLeads.length,
                  })}
            </div>
          </div>
          <div className="lf-tools">
            <input
              type="search"
              className="lf-search"
              placeholder={t('Search lead or company')}
              aria-label={t('Search')}
              value={search}
              onChange={(event) => setSearch(event.target.value)}
            />
            <ViewScopeToggle scope={scope} onChange={setScope} />
            <ViewLayoutToggle layout={view} onChange={setView} />
            <button
              type="button"
              className="lf-btn lf-primary"
              onClick={() => setShowNew(true)}
            >
              {t('+ New lead')}
            </button>
          </div>
        </header>

        <div className="lf-summary">
          {scope === 'companies' ? (
            <>
              <span>
                {t('Pipeline:')} <b>{formatBRL(companyPipeline)}</b>
              </span>
              <span>
                {t('Overdue actions:')}{' '}
                <b className={companyLateCount > 0 ? 'lf-warn' : undefined}>{companyLateCount}</b>
              </span>
            </>
          ) : (
            <>
              <span>
                {t('Pipeline:')} <b>{formatBRL(pipeline)}</b>
              </span>
              <span>
                {t('Weighted by score:')} <b>{formatBRL(weighted)}</b>
              </span>
              <span>
                {t('Overdue actions:')}{' '}
                <b className={lateCount > 0 ? 'lf-warn' : undefined}>{lateCount}</b>
              </span>
            </>
          )}
        </div>

        {scope === 'companies' && companyData?.truncated && (
          <div className="lf-alert lf-alert-warning" role="alert">
            {t('Some pages could not be loaded; company view may be incomplete.')}
          </div>
        )}
        {scope === 'companies' && !companyData?.truncated && leads.length > LARGE_COMPANY_VIEW_THRESHOLD && (
          <div className="lf-alert lf-alert-warning" role="note">
            {t('Lots of leads loaded ({{count}}); the company view may be slower.', {
              count: leads.length,
            })}
          </div>
        )}

        <main aria-busy={isLoading}>
          {view === 'kanban' && hiddenStageDefs.length > 0 && (
            <div className="lf-hidden-cols" role="region" aria-label={t('Hidden columns:')}>
              <span className="lf-hidden-label">{t('Hidden columns:')}</span>
              {hiddenStageDefs.map((stage) => (
                <button
                  key={stage.value}
                  type="button"
                  className="lf-hidden-chip"
                  title={`${t('Show column')}: ${t(stage.value)}`}
                  onClick={() => showStage(stage.value)}
                >
                  <Eye size={12} aria-hidden="true" />
                  {t(stage.value)}
                </button>
              ))}
              <button
                type="button"
                className="lf-hidden-chip lf-hidden-all"
                onClick={showAllStages}
              >
                {t('Show all')}
              </button>
            </div>
          )}
          {isLoading ? (
            <LeadsSkeleton view={view} />
          ) : view === 'kanban' && visibleStages.length === 0 ? (
            <div className="lf-empty-state">
              <p>{t('All columns are hidden')}</p>
            </div>
          ) : scope === 'companies' ? (
            companyViewsAll.length === 0 ? (
              <div className="lf-empty-state">
                <h2>{t('Your funnel is empty')}</h2>
                <p>{t('Use "+ New lead" to get started')}</p>
              </div>
            ) : companyViewsFiltered.length === 0 ? (
              <div className="lf-empty-state">
                <p>{t('No leads match these filters')}</p>
              </div>
            ) : view === 'kanban' ? (
              <CompanyKanban
                companies={companyViewsFiltered}
                persistedCompanies={persistedCompanies}
                onOpenCompany={setActiveCompanyKey}
                onChangeStage={moveCompany}
                stages={visibleStages}
                collapsedStages={collapsedStages}
                onToggleCollapse={toggleCollapse}
                onHideStage={hideStage}
              />
            ) : (
              <div className="lf-tbl">
                <table className="lf-table">
                  <thead>
                    <tr>
                      <th>{t('Company')}</th>
                      <th>{t('Contacts')}</th>
                      <th>{t('Stage')}</th>
                      <th>{t('Responsible')}</th>
                      <th className="lf-num">{t('Value')}</th>
                      <th>{t('Next action')}</th>
                      <th>{t('Next touch')}</th>
                      <th>{t('Next message')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {companyViewsFiltered.map((company) => (
                      <tr
                        key={company.key}
                        tabIndex={0}
                        onClick={() => setActiveCompanyKey(company.key)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter') {
                            event.preventDefault()
                            setActiveCompanyKey(company.key)
                          }
                        }}
                      >
                        <td>
                          <b>{company.isNoCompany ? t('No company') : company.name}</b>
                          {company.nameVariants.length > 1 && (
                            <div className="lf-cargo">{company.nameVariants.join(' · ')}</div>
                          )}
                          {company.needsReview && (
                            <div className="lf-warn lf-cargo">{t('Needs review')}</div>
                          )}
                        </td>
                        <td>{company.contacts.length}</td>
                        <td>
                          <span
                            className="lf-stage"
                            style={{
                              background: stageColorVar(company.stage),
                              color: 'var(--lf-bg)',
                            }}
                          >
                            {t(company.stage)}
                          </span>
                          {company.hasDivergentStages && (
                            <div className="lf-warn lf-cargo">{t('Divergent stages')}</div>
                          )}
                        </td>
                        <td>{company.owners.length ? company.owners.join(', ') : t('Unassigned')}</td>
                        <td className="lf-num">{formatBRL(company.estimatedValue)}</td>
                        <td>
                          {company.nextActionDate
                            ? formatDateBR(company.nextActionDate)
                            : t('No action')}
                        </td>
                        <td>
                          {company.companyId &&
                          persistedCompanies.get(company.companyId)?.next_touch_date
                            ? formatDateBR(
                                persistedCompanies.get(company.companyId)?.next_touch_date ?? ''
                              )
                            : '—'}
                        </td>
                        <td>
                          <span
                            className="lf-comp-next-msg"
                            title={company.nextMessage ?? ''}
                          >
                            {company.nextMessage || '—'}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          ) : leads.length === 0 ? (
            <div className="lf-empty-state">
              <h2>{t('Your funnel is empty')}</h2>
              <p>{t('Use "+ New lead" to get started')}</p>
            </div>
          ) : view === 'kanban' ? (
            filteredLeads.length === 0 ? (
              <div className="lf-empty-state">
                <p>{t('No leads match these filters')}</p>
              </div>
            ) : (
              <div className="lf-board">
                {visibleStages.map((stage) => {
                  const items = filteredLeads.filter((lead) => lead.stage === stage.value)
                  const sum = items.reduce((total, lead) => total + (lead.estimated_value ?? 0), 0)
                  const collapsed = collapsedStages.includes(stage.value)
                  return (
                    <section
                      key={stage.value}
                      className={`lf-col${collapsed ? ' collapsed' : ''}${dragOverStage === stage.value ? ' over' : ''}`}
                      aria-label={t(stage.value)}
                      onDragOver={(event) => {
                        event.preventDefault()
                        if (draggingId) setDragOverStage(stage.value)
                      }}
                      onDragLeave={(event) => {
                        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                          setDragOverStage(null)
                        }
                      }}
                      onDrop={(event) => {
                        event.preventDefault()
                        const id = event.dataTransfer.getData('text/plain') || draggingId
                        setDragOverStage(null)
                        setDraggingId(null)
                        if (id) void moveLead(id, stage.value)
                      }}
                    >
                      <KanbanColumnHeader
                        stage={stage}
                        title={t(stage.value)}
                        count={items.length}
                        collapsed={collapsed}
                        onToggleCollapse={() => toggleCollapse(stage.value)}
                        onHide={() => hideStage(stage.value)}
                      />
                      {!collapsed && (
                        <>
                          <div className="lf-col-sum">{formatBRL(sum)}</div>
                          {items.length ? (
                            items.map((lead) => {
                          const late =
                            Boolean(lead.next_action_date) &&
                            (lead.next_action_date as string) < today &&
                            isOpenLead(lead.stage)
                          const company = lead.contact_info?.company ?? ''
                          const city = lead.contact_info?.city ?? ''
                          return (
                            <div
                              key={lead.id}
                              className={`lf-card${draggingId === lead.id ? ' dragging' : ''}`}
                              draggable
                              tabIndex={0}
                              role="button"
                              aria-label={`${lead.name}, ${company}`}
                              onClick={() => setOpenId(lead.id)}
                              onKeyDown={(event) => {
                                if (event.key === 'Enter') {
                                  event.preventDefault()
                                  setOpenId(lead.id)
                                }
                              }}
                              onDragStart={(event) => {
                                setDraggingId(lead.id)
                                event.dataTransfer.setData('text/plain', lead.id)
                              }}
                              onDragEnd={() => {
                                setDraggingId(null)
                                setDragOverStage(null)
                              }}
                            >
                              <div className="lf-row">
                                <span className="lf-t">{lead.name}</span>
                                <span
                                  className={`lf-pts${lead.score >= 75 ? ' hi' : ''}`}
                                  title={t('Score for fit')}
                                >
                                  {lead.score}
                                </span>
                              </div>
                              <div className="lf-c">
                                {[company, city].filter(Boolean).join(' · ')}
                              </div>
                              <div className="lf-row">
                                <span className="lf-val">{formatBRL(lead.estimated_value)}</span>
                                <span className={`lf-next${late ? ' late' : ''}`}>
                                  {late ? `${t('Overdue')} · ` : ''}
                                  {lead.next_action_date
                                    ? formatDateBR(lead.next_action_date)
                                    : t('No action')}
                                </span>
                              </div>
                              <div className="lf-c">{lead.owner || t('Unassigned')}</div>
                            </div>
                          )
                        })
                          ) : (
                            <div className="lf-empty-col">{t('Drag a lead here')}</div>
                          )}
                        </>
                      )}
                    </section>
                  )
                })}
              </div>
            )
          ) : (
            <div className="lf-tbl">
              <table className="lf-table">
                <thead>
                  <tr>
                    <SortableHeader
                      label={t('Name and role')}
                      sortKey="name"
                      sort={sort}
                      onSort={handleSort}
                    />
                    <SortableHeader
                      label={t('Company')}
                      sortKey="company"
                      sort={sort}
                      onSort={handleSort}
                    />
                    <SortableHeader
                      label={t('Source')}
                      sortKey="source"
                      sort={sort}
                      onSort={handleSort}
                    />
                    <SortableHeader
                      label={t('Score')}
                      sortKey="score"
                      sort={sort}
                      onSort={handleSort}
                    />
                    <SortableHeader
                      label={t('Value')}
                      sortKey="value"
                      sort={sort}
                      onSort={handleSort}
                      numeric
                    />
                    <SortableHeader
                      label={t('Stage')}
                      sortKey="stage"
                      sort={sort}
                      onSort={handleSort}
                    />
                    <th>{t('Tags')}</th>
                  </tr>
                </thead>
                <tbody>
                  {sortedLeads.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="lf-vazio">
                        {hasFilters ? t('No leads match these filters') : t('No leads found.')}
                      </td>
                    </tr>
                  ) : (
                    sortedLeads.map((lead) => {
                      const stageLabel = t(lead.stage)
                      return (
                        <tr
                          key={lead.id}
                          tabIndex={0}
                          onClick={() => setOpenId(lead.id)}
                          onKeyDown={(event) => {
                            if (event.key === 'Enter') {
                              event.preventDefault()
                              setOpenId(lead.id)
                            }
                          }}
                        >
                          <td>
                            <b>{lead.name}</b>
                            <div className="lf-cargo">{lead.contact_info?.title ?? ''}</div>
                          </td>
                          <td>{lead.contact_info?.company ?? ''}</td>
                          <td>{t(lead.source)}</td>
                          <td>
                            <span className={`lf-pts${lead.score >= 75 ? ' hi' : ''}`}>
                              {lead.score}
                            </span>
                          </td>
                          <td className="lf-num">{formatBRL(lead.estimated_value)}</td>
                          <td>
                            <span
                              className="lf-stage"
                              style={{
                                background: stageColorVar(lead.stage),
                                color: 'var(--lf-bg)',
                              }}
                            >
                              {stageLabel}
                            </span>
                          </td>
                          <td>
                            <div className="lf-tags">
                              {(lead.tags ?? []).map((tag) => (
                                <span className="lf-tag" key={tag}>
                                  {tag}
                                </span>
                              ))}
                            </div>
                          </td>
                        </tr>
                      )
                    })
                  )}
                </tbody>
              </table>
            </div>
          )}
        </main>
      </div>

      {scope === 'companies' && activeCompany && (
        <CompanyPanel
          company={activeCompany}
          onClose={() => setActiveCompanyKey(null)}
          onOpenContact={(contactId) => setOpenId(contactId)}
          onCompanyChanged={refreshCompanyData}
          notify={notify}
        />
      )}

      {activeLead && (
        <LeadDrawer
          key={activeLead.id}
          lead={activeLead}
          responsibles={ownerNames}
          defaultOwner={currentUser?.username ?? ''}
          onClose={() => setOpenId(null)}
          onSave={saveLead}
          onDelete={deleteLead}
          onRefreshLead={refreshLead}
          onChangeStage={changeStage}
          onAddInteraction={addInteraction}
          notify={notify}
        />
      )}

      {showNew && (
        <NewLeadModal
          onClose={() => setShowNew(false)}
          onCreate={createLead}
          responsibles={ownerNames}
          defaultOwner={currentUser?.username ?? ''}
          notify={notify}
        />
      )}

      <div className="lf-toast" role="status" aria-live="polite">
        {toast}
      </div>
    </div>
  )
}

function KanbanColumnHeader({
  stage,
  title,
  count,
  collapsed,
  onToggleCollapse,
  onHide,
}: {
  stage: LeadStageDef
  title: string
  count: number
  collapsed: boolean
  onToggleCollapse: () => void
  onHide: () => void
}) {
  const { t } = useTranslation()
  const toggleLabel = collapsed ? t('Expand column') : t('Collapse column')
  return (
    <div className="lf-col-h">
      <button
        type="button"
        className="lf-col-toggle"
        onClick={onToggleCollapse}
        aria-expanded={!collapsed}
        aria-label={`${toggleLabel}: ${title}`}
        title={`${toggleLabel}: ${title}`}
      >
        <span className="lf-dot" style={{ background: `var(${stage.colorVar})` }} />
        <span className="lf-col-title">{title}</span>
        <span className="lf-n">{count}</span>
      </button>
      <div className="lf-col-actions">
        <button
          type="button"
          className="lf-col-icon"
          onClick={onToggleCollapse}
          aria-expanded={!collapsed}
          aria-label={`${toggleLabel}: ${title}`}
          title={toggleLabel}
        >
          {collapsed ? (
            <ChevronDown size={14} aria-hidden="true" />
          ) : (
            <ChevronUp size={14} aria-hidden="true" />
          )}
        </button>
        <button
          type="button"
          className="lf-col-icon"
          onClick={onHide}
          aria-label={`${t('Hide column')}: ${title}`}
          title={t('Hide column')}
        >
          <EyeOff size={14} aria-hidden="true" />
        </button>
      </div>
    </div>
  )
}

function CompanyKanban({
  companies,
  persistedCompanies,
  onOpenCompany,
  onChangeStage,
  stages,
  collapsedStages,
  onToggleCollapse,
  onHideStage,
}: {
  companies: CompanyView[]
  persistedCompanies: Map<string, CompanySummary>
  onOpenCompany: (key: string) => void
  onChangeStage: (companyKey: string, stage: string) => void | Promise<void>
  stages: readonly LeadStageDef[]
  collapsedStages: string[]
  onToggleCollapse: (stage: string) => void
  onHideStage: (stage: string) => void
}) {
  const { t } = useTranslation()
  const [draggingKey, setDraggingKey] = useState<string | null>(null)
  const [dragOverStage, setDragOverStage] = useState<string | null>(null)

  return (
    <div className="lf-board">
      {stages.map((stage) => {
        const items = companies.filter((company) => company.stage === stage.value)
        const sum = items.reduce((total, company) => total + company.estimatedValue, 0)
        const collapsed = collapsedStages.includes(stage.value)
        return (
          <section
            key={stage.value}
            className={`lf-col${collapsed ? ' collapsed' : ''}${dragOverStage === stage.value ? ' over' : ''}`}
            aria-label={t(stage.value)}
            onDragOver={(event) => {
              if (!draggingKey) return
              event.preventDefault()
              setDragOverStage(stage.value)
            }}
            onDragLeave={(event) => {
              if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
                setDragOverStage(null)
              }
            }}
            onDrop={(event) => {
              event.preventDefault()
              const key = event.dataTransfer.getData('text/plain') || draggingKey
              setDragOverStage(null)
              setDraggingKey(null)
              if (key) void onChangeStage(key, stage.value)
            }}
          >
            <KanbanColumnHeader
              stage={stage}
              title={t(stage.value)}
              count={items.length}
              collapsed={collapsed}
              onToggleCollapse={() => onToggleCollapse(stage.value)}
              onHide={() => onHideStage(stage.value)}
            />
            {!collapsed && (
              <>
                <div className="lf-col-sum">{formatBRL(sum)}</div>
                {items.length ? (
                  items.map((company) => {
                    const persisted = company.companyId
                      ? persistedCompanies.get(company.companyId)
                      : undefined
                    const draggable = Boolean(company.companyId)
                    return (
                      <article
                        key={company.key}
                        className={`lf-card lf-company-card${draggingKey === company.key ? ' dragging' : ''}`}
                        draggable={draggable}
                        tabIndex={0}
                        role="button"
                        aria-label={company.isNoCompany ? t('No company') : company.name}
                        onClick={() => onOpenCompany(company.key)}
                        onKeyDown={(event) => {
                          if (event.key === 'Enter') {
                            event.preventDefault()
                            onOpenCompany(company.key)
                          }
                        }}
                        onDragStart={(event) => {
                          if (!draggable) {
                            event.preventDefault()
                            return
                          }
                          setDraggingKey(company.key)
                          event.dataTransfer.setData('text/plain', company.key)
                          event.dataTransfer.effectAllowed = 'move'
                        }}
                        onDragEnd={() => {
                          setDraggingKey(null)
                          setDragOverStage(null)
                        }}
                      >
                        <div className="lf-row">
                          <span className="lf-t">
                            {company.isNoCompany ? t('No company') : company.name}
                          </span>
                          <span className="lf-n">{company.contacts.length}</span>
                        </div>
                        {company.hasDivergentStages && (
                          <div className="lf-warn lf-hint">{t('Divergent stages')}</div>
                        )}
                        {company.needsReview && (
                          <div className="lf-warn lf-hint">{t('Needs review')}</div>
                        )}
                        <div className="lf-c">
                          {company.owners.length ? company.owners.join(', ') : t('Unassigned')}
                        </div>
                        <div className="lf-row">
                          <span className="lf-val">{formatBRL(company.estimatedValue)}</span>
                          <span className="lf-next">
                            {company.nextActionDate
                              ? formatDateBR(company.nextActionDate)
                              : t('No action')}
                          </span>
                        </div>
                        {company.nextMessage && (
                          <div className="lf-c lf-company-msg" title={company.nextMessage}>
                            {company.nextMessage}
                          </div>
                        )}
                        <div className="lf-c">
                          {t('Next touch')}:{' '}
                          {persisted?.next_touch_date
                            ? formatDateBR(persisted.next_touch_date)
                            : '—'}
                        </div>
                      </article>
                    )
                  })
                ) : (
                  <div className="lf-empty-col">{t('Drag a company here')}</div>
                )}
              </>
            )}
          </section>
        )
      })}
    </div>
  )
}

function SortableHeader({
  label,
  sortKey,
  sort,
  onSort,
  numeric = false,
}: {
  label: string
  sortKey: SortKey
  sort: SortState
  onSort: (key: SortKey) => void
  numeric?: boolean
}) {
  const active = sort.key === sortKey
  const direction = active ? (sort.dir === 1 ? 'ascending' : 'descending') : 'none'
  const arrow = active ? (sort.dir === 1 ? '↑' : '↓') : '↕'
  return (
    <th
      className={numeric ? 'lf-num' : undefined}
      aria-sort={direction as 'ascending' | 'descending' | 'none'}
    >
      <button type="button" className="lf-ord" onClick={() => onSort(sortKey)}>
        {label} <span className="lf-arr">{arrow}</span>
      </button>
    </th>
  )
}

function LeadsSkeleton({ view }: { view: LeadViewMode }) {
  const { t } = useTranslation()
  if (view === 'kanban') {
    return (
      <div className="lf-board" aria-hidden="true">
        {LEAD_STAGES.map((stage) => (
          <div className="lf-col" key={stage.value}>
            <div className="lf-col-h">
              <span className="lf-skel" style={{ width: 90, height: 14 }} />
              <span className="lf-skel" style={{ width: 20, height: 14 }} />
            </div>
            <span className="lf-skel" style={{ width: 64, height: 12 }} />
            {[0, 1].map((item) => (
              <div className="lf-card" key={item}>
                <span className="lf-skel" style={{ width: '70%', height: 14 }} />
                <span className="lf-skel" style={{ width: '50%', height: 11 }} />
                <span className="lf-skel" style={{ width: '85%', height: 11 }} />
              </div>
            ))}
          </div>
        ))}
        <span className="sr-only">{t('Loading...')}</span>
      </div>
    )
  }
  return (
    <div className="lf-tbl" aria-hidden="true">
      <div className="lf-skel-table">
        <div className="lf-skel-row lf-skel-head">
          {Array.from({ length: 7 }).map((_, index) => (
            <span className="lf-skel" key={index} style={{ height: 12 }} />
          ))}
        </div>
        {Array.from({ length: 5 }).map((_, row) => (
          <div className="lf-skel-row" key={row}>
            {Array.from({ length: 7 }).map((_, index) => (
              <span className="lf-skel" key={index} style={{ height: 14 }} />
            ))}
          </div>
        ))}
      </div>
      <span className="sr-only">{t('Loading...')}</span>
    </div>
  )
}

function useFocusTrap(
  active: boolean,
  containerRef: RefObject<HTMLElement | null>,
  initialFocusRef: RefObject<HTMLElement | null>,
  onClose: () => void
) {
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!active) return
    const container = containerRef.current
    if (!container) return
    const previous = document.activeElement as HTMLElement | null
    const initial =
      initialFocusRef.current ??
      container.querySelector<HTMLElement>(
        'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
      )
    initial?.focus()

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      const focusables = Array.from(
        container.querySelectorAll<HTMLElement>(
          'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((element) => element.offsetParent !== null)
      if (!focusables.length) return
      const first = focusables[0]
      const last = focusables[focusables.length - 1]
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault()
        last.focus()
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault()
        first.focus()
      }
    }

    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      previous?.focus?.()
    }
  }, [active, containerRef, initialFocusRef])
}

function LeadDrawer({
  lead,
  responsibles,
  defaultOwner,
  onClose,
  onSave,
  onDelete,
  onRefreshLead,
  onChangeStage,
  onAddInteraction,
  notify,
}: {
  lead: Lead
  responsibles: string[]
  defaultOwner: string
  onClose: () => void
  onSave: (id: string, updates: Partial<Lead>) => Promise<void>
  onDelete: (id: string) => Promise<void>
  onRefreshLead: (id: string) => Promise<Lead>
  onChangeStage: (lead: Lead, stage: string) => Promise<void>
  onAddInteraction: (
    id: string,
    payload: { type: InteractionType; text: string; date?: string; summary?: string | null }
  ) => Promise<void>
  notify: (message: string) => void
}) {
  const { t } = useTranslation()
  const drawerRef = useRef<HTMLElement>(null)
  const closeButtonRef = useRef<HTMLButtonElement>(null)
  const [nextAction, setNextAction] = useState(lead.next_action_date ?? '')
  const [owner, setOwner] = useState(lead.owner || defaultOwner || responsibles[0] || '')
  const ownerOptions = Array.from(new Set([defaultOwner, ...responsibles].filter(Boolean) as string[]))
  const [value, setValue] = useState(
    lead.estimated_value ? String(lead.estimated_value) : ''
  )
  const [score, setScore] = useState(String(lead.score))
  const [leadName, setLeadName] = useState(lead.name ?? '')
  const [jobTitle, setJobTitle] = useState(lead.contact_info?.title ?? '')
  const [companyName, setCompanyName] = useState(lead.contact_info?.company ?? '')
  const [email, setEmail] = useState(lead.contact_info?.email ?? '')
  const [phone, setPhone] = useState(lead.contact_info?.phone ?? '')
  const [sector, setSector] = useState(lead.contact_info?.sector ?? '')
  const [city, setCity] = useState(lead.contact_info?.city ?? '')
  const [linkedin, setLinkedin] = useState(lead.contact_info?.linkedin ?? '')
  const [site, setSite] = useState(lead.contact_info?.site ?? lead.contact_info?.website ?? '')
  const [aniversario, setAniversario] = useState(lead.contact_info?.aniversario ?? '')
  const [nextMessage, setNextMessage] = useState(lead.next_message ?? '')
  const [notes, setNotes] = useState(lead.notes ?? '')
  const [emailError, setEmailError] = useState('')
  const [showTouchForm, setShowTouchForm] = useState(false)
  const [touchChannel, setTouchChannel] = useState<InteractionType>('linkedin')
  const [touchDate, setTouchDate] = useState(todayISO())
  const [touchSummary, setTouchSummary] = useState('')
  const [touchText, setTouchText] = useState('')
  const [touchError, setTouchError] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [saving, setSaving] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [savingInteraction, setSavingInteraction] = useState(false)

  useFocusTrap(true, drawerRef, closeButtonRef, onClose)

  const interactions = [...(lead.interactions ?? [])].sort((a, b) => {
    const aKey = `${a.date}T${a.created_at ?? ''}`
    const bKey = `${b.date}T${b.created_at ?? ''}`
    return bKey.localeCompare(aKey)
  })

  const handleSave = async () => {
    const trimmedName = leadName.trim()
    if (!trimmedName) {
      notify(t('Enter the lead name.'))
      return
    }
    const trimmedEmail = email.trim()
    if (trimmedEmail && !isValidEmail(trimmedEmail)) {
      setEmailError(t('Enter a valid email address.'))
      return
    }
    setEmailError('')

    const parsedScore = parseInt(score, 10)
    if (Number.isNaN(parsedScore) || parsedScore < 0 || parsedScore > 100) {
      notify(t('Score must be between 0 and 100'))
      return
    }

    setSaving(true)
    try {
      await onSave(lead.id, {
        name: trimmedName,
        next_action_date: nextAction || null,
        owner: owner || null,
        estimated_value: parseMoneyBR(value),
        score: parsedScore,
        contact_info: {
          ...lead.contact_info,
          title: jobTitle.trim(),
          company: companyName.trim(),
          email: trimmedEmail,
          phone: phone.trim(),
          sector: sector.trim(),
          city: city.trim(),
          linkedin: normalizeLinkedInUrl(linkedin),
          site: site.trim(),
          aniversario: aniversario.trim(),
        },
        next_message: nextMessage.trim() ? nextMessage : null,
        notes,
      })
    } catch {
      notify(t('Could not update lead'))
    } finally {
      setSaving(false)
    }
  }

  const handleRefreshFromLinkedIn = async () => {
    const profileUrl = normalizeLinkedInUrl(linkedin)
    if (!profileUrl || !/linkedin\.com\/in\//i.test(profileUrl)) {
      notify(t('Enter the LinkedIn profile URL first.'))
      return
    }
    setRefreshing(true)
    try {
      const result = await captureLeadContactFromLinkedIn({
        leadId: lead.id,
        profileUrl,
        leadName: leadName.trim(),
      })
      if (!result.matched) {
        throw new Error(result.detail || t('Could not refresh lead from LinkedIn'))
      }
      if (result.skipped) {
        notify(result.detail || t('Profile is not a 1st-degree connection; capture skipped.'))
        await onRefreshLead(lead.id)
        return
      }
      const fresh = await onRefreshLead(lead.id)
      const info = fresh.contact_info ?? {}
      setLeadName(fresh.name ?? '')
      setJobTitle(info.title ?? '')
      setCompanyName(info.company ?? '')
      setEmail(info.email ?? '')
      setPhone(info.phone ?? '')
      setSector(info.sector ?? '')
      setCity(info.city ?? '')
      setLinkedin(info.linkedin ?? '')
      setSite(info.site ?? info.website ?? '')
      setAniversario(info.aniversario ?? '')
      setEmailError('')
      const updated = (result.updated_fields || []).filter(Boolean)
      notify(
        updated.length
          ? t('Lead refreshed from LinkedIn ({{fields}})', { fields: updated.join(', ') })
          : t('Lead refreshed from LinkedIn')
      )
    } catch (error) {
      notify(error instanceof Error ? error.message : t('Could not refresh lead from LinkedIn'))
    } finally {
      setRefreshing(false)
    }
  }

  const handleDelete = async () => {
    if (!confirmDelete) {
      setConfirmDelete(true)
      return
    }
    setDeleting(true)
    try {
      await onDelete(lead.id)
    } catch {
      notify(t('Could not delete lead'))
    } finally {
      setDeleting(false)
    }
  }

  const handleAddTouch = async (event: React.FormEvent) => {
    event.preventDefault()
    const summary = touchSummary.trim()
    const text = touchText.trim()
    if (!summary && !text) {
      setTouchError(true)
      return
    }
    setSavingInteraction(true)
    try {
      await onAddInteraction(lead.id, {
        type: touchChannel,
        date: touchDate || todayISO(),
        summary: summary || null,
        text,
      })
      setTouchSummary('')
      setTouchText('')
      setTouchDate(todayISO())
      setTouchError(false)
      setShowTouchForm(false)
    } catch {
      notify(t('Could not add touch'))
    } finally {
      setSavingInteraction(false)
    }
  }

  const openExternal = (url: string) => {
    const target = normalizeWebsiteUrl(url)
    if (!target) return
    window.open(target, '_blank', 'noopener,noreferrer')
  }

  const titleId = `lf-lead-title-${lead.id}`

  return (
    <>
      <div className="lf-scrim" onClick={onClose} />
      <aside
        className="lf-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        ref={drawerRef}
      >
        <div className="lf-dhead">
          <div>
            <h2 id={titleId}>{lead.name}</h2>
            <div className="lf-sub">
              {[lead.contact_info?.title, lead.contact_info?.company].filter(Boolean).join(' · ')}
            </div>
          </div>
          <button
            type="button"
            className="lf-btn lf-ghost"
            onClick={onClose}
            ref={closeButtonRef}
          >
            {t('Close')}
          </button>
        </div>

        <div className="lf-section lf-first-section">
          <h3>{t('Stage')}</h3>
          <div className="lf-stages" role="group" aria-label={t('Change stage')}>
            {LEAD_STAGES.map((stage) => (
              <button
                key={stage.value}
                type="button"
                aria-pressed={lead.stage === stage.value}
                onClick={() => void onChangeStage(lead, stage.value)}
              >
                {t(stage.value)}
              </button>
            ))}
          </div>
        </div>

        <div className="lf-grid2 lf-drawer-grid">
          <div>
            <label htmlFor="d-prox">{t('Next action')}</label>
            <input
              id="d-prox"
              type="date"
              value={nextAction}
              onChange={(event) => setNextAction(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="d-resp">{t('Responsible')}</label>
            <select id="d-resp" value={owner} onChange={(event) => setOwner(event.target.value)}>
              {ownerOptions.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </div>
          <div style={{ gridColumn: '1 / -1' }}>
            <label htmlFor="d-next-message">{t('Next message')}</label>
            <textarea
              id="d-next-message"
              value={nextMessage}
              maxLength={2000}
              rows={3}
              onChange={(event) => setNextMessage(event.target.value)}
            />
            <div className="lf-counter" aria-live="polite">
              {nextMessage.length}/2000
            </div>
          </div>
          <div>
            <label htmlFor="d-valor">{t('Value (R$)')}</label>
            <input
              id="d-valor"
              inputMode="decimal"
              value={value}
              onChange={(event) => setValue(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="d-score">{t('Score (0 to 100)')}</label>
            <input
              id="d-score"
              inputMode="numeric"
              value={score}
              onChange={(event) => setScore(event.target.value)}
            />
          </div>
        </div>

        <div className="lf-section">
          <div className="lf-section-head">
            <h3>{t('Contact')}</h3>
            <button
              type="button"
              className="lf-btn"
              onClick={() => void handleRefreshFromLinkedIn()}
              disabled={refreshing || !linkedin.trim()}
              title={t('Refresh from LinkedIn')}
            >
              <RefreshCw size={14} aria-hidden="true" />
              {refreshing ? t('Refreshing...') : t('Refresh from LinkedIn')}
            </button>
          </div>
          <div className="lf-grid2">
            <div style={{ gridColumn: '1 / -1' }}>
              <label htmlFor="d-name">{t('Name')}</label>
              <input
                id="d-name"
                value={leadName}
                maxLength={200}
                onChange={(event) => setLeadName(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="d-cargo">{t('Title')}</label>
              <input
                id="d-cargo"
                value={jobTitle}
                maxLength={200}
                onChange={(event) => setJobTitle(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="d-company" className="lf-label-row">
                {t('Company')}
                <span
                  className="lf-help"
                  tabIndex={0}
                  role="note"
                  aria-label={t(
                    'Changing the company relinks this contact; previous touches remain with the old company.'
                  )}
                >
                  ?
                  <span className="lf-help-tip" role="tooltip">
                    {t(
                      'Changing the company relinks this contact; previous touches remain with the old company.'
                    )}
                  </span>
                </span>
              </label>
              <input
                id="d-company"
                value={companyName}
                maxLength={255}
                onChange={(event) => setCompanyName(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="d-email">{t('Email')}</label>
              <input
                id="d-email"
                type="email"
                value={email}
                aria-invalid={emailError ? true : undefined}
                aria-describedby={emailError ? 'd-e-email' : undefined}
                onChange={(event) => {
                  setEmail(event.target.value)
                  if (emailError) setEmailError('')
                }}
              />
              <div className="lf-err" id="d-e-email">
                {emailError}
              </div>
            </div>
            <div>
              <label htmlFor="d-tel">{t('Phone')}</label>
              <input id="d-tel" value={phone} onChange={(event) => setPhone(event.target.value)} />
            </div>
            <div>
              <label htmlFor="d-setor">{t('Sector')}</label>
              <input
                id="d-setor"
                value={sector}
                onChange={(event) => setSector(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="d-cidade">{t('City')}</label>
              <input id="d-cidade" value={city} onChange={(event) => setCity(event.target.value)} />
            </div>
            <div>
              <label htmlFor="d-aniversario">{t('Birthday')}</label>
              <input
                id="d-aniversario"
                type="text"
                placeholder={t('e.g. October 16')}
                value={aniversario}
                onChange={(event) => setAniversario(event.target.value)}
              />
            </div>
            <div>
              <label htmlFor="d-linkedin">LinkedIn</label>
              <div className="lf-link-row">
                <input
                  id="d-linkedin"
                  type="text"
                  inputMode="url"
                  placeholder="linkedin.com/in/..."
                  value={linkedin}
                  onChange={(event) => setLinkedin(event.target.value)}
                  onBlur={() => {
                    if (linkedin.trim()) setLinkedin(normalizeLinkedInUrl(linkedin))
                  }}
                />
                <button
                  type="button"
                  className="lf-btn"
                  disabled={!linkedin.trim()}
                  onClick={() => openExternal(normalizeLinkedInUrl(linkedin))}
                >
                  {t('Open on LinkedIn')}
                </button>
              </div>
            </div>
            <div>
              <label htmlFor="d-site">{t('Site')}</label>
              <div className="lf-link-row">
                <input
                  id="d-site"
                  type="url"
                  placeholder="https://"
                  value={site}
                  onChange={(event) => setSite(event.target.value)}
                  onBlur={() => {
                    const normalized = normalizeWebsiteUrl(site)
                    if (normalized) setSite(normalized)
                  }}
                />
                <button
                  type="button"
                  className="lf-btn"
                  disabled={!site.trim()}
                  onClick={() => openExternal(site)}
                >
                  {t('Open site')}
                </button>
              </div>
            </div>
          </div>
        </div>

        <div className="lf-section">
          <h3>{t('Notes')}</h3>
          <textarea id="d-notas" value={notes} onChange={(event) => setNotes(event.target.value)} />
        </div>

        <div className="lf-section">
          <div className="lf-section-head">
            <h3>{t('Touch history ({{count}})', { count: interactions.length })}</h3>
            <button
              type="button"
              className="lf-btn"
              aria-expanded={showTouchForm}
              onClick={() => {
                setShowTouchForm((open) => !open)
                setTouchError(false)
              }}
            >
              {t('Log touch')}
            </button>
          </div>
          {showTouchForm && (
            <form className="lf-touch-form" onSubmit={handleAddTouch}>
              <div className="lf-grid2">
                <div>
                  <label htmlFor="d-touch-channel">{t('Channel')}</label>
                  <select
                    id="d-touch-channel"
                    value={touchChannel}
                    onChange={(event) =>
                      setTouchChannel(event.target.value as InteractionType)
                    }
                  >
                    {TOUCH_CHANNELS.map((channel) => (
                      <option key={channel} value={channel}>
                        {t(channel)}
                      </option>
                    ))}
                    <option value="call">{t('call')}</option>
                    <option value="note">{t('note')}</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="d-touch-date">{t('Date')}</label>
                  <input
                    id="d-touch-date"
                    type="date"
                    value={touchDate}
                    onChange={(event) => setTouchDate(event.target.value)}
                  />
                </div>
              </div>
              <div>
                <label htmlFor="d-touch-summary">{t('Summary')}</label>
                <input
                  id="d-touch-summary"
                  type="text"
                  value={touchSummary}
                  onChange={(event) => {
                    setTouchSummary(event.target.value)
                    if (touchError && (event.target.value.trim() || touchText.trim())) {
                      setTouchError(false)
                    }
                  }}
                />
              </div>
              <div>
                <label htmlFor="d-touch-text">{t('Text')}</label>
                <textarea
                  id="d-touch-text"
                  value={touchText}
                  maxLength={4000}
                  rows={4}
                  aria-invalid={touchError ? true : undefined}
                  onChange={(event) => {
                    setTouchText(event.target.value)
                    if (touchError && (event.target.value.trim() || touchSummary.trim())) {
                      setTouchError(false)
                    }
                  }}
                />
              </div>
              {touchError && (
                <div className="lf-err" role="alert">
                  {t('Enter a summary or text.')}
                </div>
              )}
              <div className="lf-touch-actions">
                <button
                  type="button"
                  className="lf-btn"
                  onClick={() => {
                    setShowTouchForm(false)
                    setTouchError(false)
                  }}
                >
                  {t('Cancel')}
                </button>
                <button
                  type="submit"
                  className="lf-btn lf-primary"
                  disabled={savingInteraction}
                >
                  {savingInteraction ? t('Saving...') : t('Save touch')}
                </button>
              </div>
            </form>
          )}
          {interactions.length ? (
            <div className="lf-timeline">
              {interactions.map((interaction, index) => {
                const touchSummary =
                  (interaction.summary || '').trim() ||
                  (interaction.text || '').trim().split(/\r?\n/)[0]
                return (
                  <article
                    className="lf-evt"
                    key={interaction.id ?? `${interaction.date}-${index}`}
                  >
                    <small>
                      {formatDateBR(interaction.date)} · {t(interaction.type)}
                    </small>
                    {touchSummary && (
                      <p className="lf-touch-summary" title={touchSummary}>
                        {touchSummary}
                      </p>
                    )}
                    {interaction.text && (
                      <details className="lf-touch-details">
                        <summary>{t('View text')}</summary>
                        <div className="lf-touch-text">{interaction.text}</div>
                      </details>
                    )}
                  </article>
                )
              })}
            </div>
          ) : (
            <div className="lf-sub">{t('No touches recorded.')}</div>
          )}
        </div>

        <div className="lf-foot">
          <button
            type="button"
            className="lf-btn lf-danger"
            onClick={() => void handleDelete()}
            disabled={deleting}
          >
            {confirmDelete ? t('Confirm deletion') : t('Delete lead')}
          </button>
          <button
            type="button"
            className="lf-btn lf-primary"
            onClick={() => void handleSave()}
            disabled={saving}
          >
            {saving ? t('Saving...') : t('Save changes')}
          </button>
        </div>
      </aside>
    </>
  )
}

function NewLeadModal({
  onClose,
  onCreate,
  responsibles,
  defaultOwner,
  notify,
}: {
  onClose: () => void
  onCreate: (payload: Partial<Lead>) => Promise<Lead>
  responsibles: string[]
  defaultOwner: string
  notify: (message: string) => void
}) {
  const { t } = useTranslation()
  const navigate = useNavigate()
  const dialogRef = useRef<HTMLFormElement>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [source, setSource] = useState<string>(LEAD_SOURCES[0])
  const [email, setEmail] = useState('')
  const [phone, setPhone] = useState('')
  const [company, setCompany] = useState('')
  const [title, setTitle] = useState('')
  const [stage, setStage] = useState<string>(INITIAL_STAGES[0].value)
  const [owner, setOwner] = useState(defaultOwner || responsibles[0] || '')
  const ownerOptions = Array.from(new Set([defaultOwner, ...responsibles].filter(Boolean) as string[]))
  const [value, setValue] = useState('')
  const [nextAction, setNextAction] = useState('')
  const [tags, setTags] = useState('')
  const [notes, setNotes] = useState('')
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [submitting, setSubmitting] = useState(false)

  useFocusTrap(true, dialogRef, nameRef, onClose)

  const resetFields = () => {
    setName('')
    setEmail('')
    setPhone('')
    setCompany('')
    setTitle('')
    setValue('')
    setNextAction('')
    setTags('')
    setNotes('')
    setErrors({})
    nameRef.current?.focus()
  }

  const validate = () => {
    const nextErrors: Record<string, string> = {}
    if (!name.trim()) nextErrors.name = t('Enter the lead name.')
    if (!source) nextErrors.source = t('Select a source.')
    const trimmedEmail = email.trim()
    if (trimmedEmail && !isValidEmail(trimmedEmail)) {
      nextErrors.email = t('Use the format name@domain.com.')
    }
    const digits = phone.replace(/\D/g, '')
    if (phone.trim() && (digits.length < 10 || digits.length > 11)) {
      nextErrors.phone = t('Enter area code and number, with 10 or 11 digits.')
    }
    const trimmedValue = value.trim()
    if (
      trimmedValue &&
      (/[^\d.,\s]/.test(trimmedValue) ||
        Number.isNaN(parseFloat(trimmedValue.replace(/\./g, '').replace(',', '.'))))
    ) {
      nextErrors.value = t('Use numbers only, for example 12,500.00.')
    }
    setErrors(nextErrors)
    const order = ['name', 'source', 'email', 'phone', 'value']
    const firstInvalid = order.find((field) => nextErrors[field])
    if (firstInvalid) {
      document.getElementById(`f-${firstInvalid}`)?.focus()
      return false
    }
    return true
  }

  const submit = async (mode: 'close' | 'another') => {
    if (!validate()) return
    setSubmitting(true)
    try {
      await onCreate({
        name: name.trim(),
        source: source as Lead['source'],
        stage: stage as Lead['stage'],
        contact_info: {
          email: email.trim(),
          phone: phone.trim(),
          company: company.trim(),
          title: title.trim(),
        },
        tags: tags
          .split(',')
          .map((tag) => tag.trim())
          .filter(Boolean),
        estimated_value: value.trim() ? parseMoneyBR(value) : 0,
        next_action_date: nextAction || null,
        owner: owner || null,
        notes: notes.trim(),
      })
      setSubmitting(false)
      if (mode === 'another') {
        notify(t('Lead created. Fill in the next one.'))
        resetFields()
      } else {
        notify(t('Lead created'))
        onClose()
      }
    } catch {
      setSubmitting(false)
      notify(t('Could not create lead'))
    }
  }

  const fieldProps = (field: string) => ({
    'aria-invalid': errors[field] ? true : undefined,
    'aria-describedby': errors[field] ? `e-${field}` : undefined,
  })

  return (
    <div
      className="lf-modal"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <form
        className="lf-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="lf-new-title"
        ref={dialogRef}
        noValidate
        onSubmit={(event) => {
          event.preventDefault()
          void submit('close')
        }}
      >
        <h2 id="lf-new-title">{t('New lead')}</h2>
        <div className="lf-fields">
          <div>
            <label htmlFor="f-name">
              {t('Name')} <span className="lf-req">*</span>
            </label>
            <input
              id="f-name"
              ref={nameRef}
              value={name}
              onChange={(event) => setName(event.target.value)}
              {...fieldProps('name')}
            />
            <div className="lf-err" id="e-name">
              {errors.name}
            </div>
          </div>
          <div>
            <label htmlFor="f-source">
              {t('Source')} <span className="lf-req">*</span>
            </label>
            <select
              id="f-source"
              value={source}
              onChange={(event) => setSource(event.target.value)}
              {...fieldProps('source')}
            >
              {LEAD_SOURCES.map((item) => (
                <option key={item} value={item}>
                  {t(item)}
                </option>
              ))}
            </select>
            <div className="lf-err" id="e-source">
              {errors.source}
            </div>
          </div>
          <div>
            <label htmlFor="f-email">{t('Email')}</label>
            <input
              id="f-email"
              type="email"
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              {...fieldProps('email')}
            />
            <div className="lf-err" id="e-email">
              {errors.email}
            </div>
          </div>
          <div>
            <label htmlFor="f-phone">{t('Phone')}</label>
            <input
              id="f-phone"
              type="tel"
              placeholder="(11) 90000-0000"
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
              {...fieldProps('phone')}
            />
            <div className="lf-err" id="e-phone">
              {errors.phone}
            </div>
          </div>
          <div>
            <label htmlFor="f-company">{t('Company')}</label>
            <input
              id="f-company"
              value={company}
              onChange={(event) => setCompany(event.target.value)}
            />
          </div>
          <div>
            <label htmlFor="f-title">{t('Title')}</label>
            <input id="f-title" value={title} onChange={(event) => setTitle(event.target.value)} />
          </div>
          <div>
            <label htmlFor="f-stage">{t('Initial stage')}</label>
            <select id="f-stage" value={stage} onChange={(event) => setStage(event.target.value)}>
              {INITIAL_STAGES.map((item) => (
                <option key={item.value} value={item.value}>
                  {t(item.value)}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="f-owner">{t('Responsible')}</label>
            <select id="f-owner" value={owner} onChange={(event) => setOwner(event.target.value)}>
              {ownerOptions.map((person) => (
                <option key={person} value={person}>
                  {person}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label htmlFor="f-value">{t('Estimated value (R$)')}</label>
            <input
              id="f-value"
              inputMode="decimal"
              placeholder="0,00"
              value={value}
              onChange={(event) => setValue(event.target.value)}
              {...fieldProps('value')}
            />
            <div className="lf-err" id="e-value">
              {errors.value}
            </div>
          </div>
          <div>
            <label htmlFor="f-next">{t('Next action on')}</label>
            <input
              id="f-next"
              type="date"
              value={nextAction}
              onChange={(event) => setNextAction(event.target.value)}
            />
          </div>
          <div className="lf-full">
            <label htmlFor="f-tags">{t('Tags')}</label>
            <input
              id="f-tags"
              placeholder={t('e.g. Enterprise, Referral')}
              value={tags}
              onChange={(event) => setTags(event.target.value)}
            />
          </div>
          <div className="lf-full">
            <label htmlFor="f-notes">{t('Notes')}</label>
            <textarea
              id="f-notes"
              value={notes}
              onChange={(event) => setNotes(event.target.value)}
            />
          </div>
        </div>
        <div className="lf-actions">
          <button type="button" className="lf-btn lf-ghost" onClick={onClose}>
            {t('Cancel')}
          </button>
          <button
            type="button"
            className="lf-btn"
            onClick={() => {
              onClose()
              navigate('/import')
            }}
            disabled={submitting}
          >
            {t('Import')}
          </button>
          <button
            type="button"
            className="lf-btn"
            onClick={() => void submit('another')}
            disabled={submitting}
          >
            {t('Save and create another')}
          </button>
          <button type="submit" className="lf-btn lf-primary" disabled={submitting}>
            {submitting ? t('Saving...') : t('Save')}
          </button>
        </div>
      </form>
    </div>
  )
}
