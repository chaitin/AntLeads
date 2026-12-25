import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import {
  LARGE_COMPANY_VIEW_THRESHOLD,
  companiesApi,
  fetchAllLeadsPages,
  funnelApi,
  type AllLeadsResponse,
} from '../services/api'
import type { CompanyListResponse, CompanySummary, FunnelData, Lead } from '../types'
import { BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Cell } from 'recharts'
import { TrendingDown } from 'lucide-react'
import { useTranslation } from '../i18n'
import { useSettings } from '../settings'
import { buildCompanyView, type CompanyView } from '../data/companyView'
import { LEAD_STAGES, formatBRL, formatDateBR, isOpenLead } from '../data/leads'
import {
  ViewLayoutToggle,
  ViewScopeToggle,
  useViewLayout,
  useViewScope,
} from '../components/ViewScopeToggle'
import CompanyPanel from '../components/CompanyPanel'
import '../leads.css'

const stageColorVar = (stage: string): string => {
  const match = LEAD_STAGES.find((item) => item.value === stage)
  return match ? `var(${match.colorVar})` : 'var(--lf-faint)'
}

export default function FunnelPage() {
  const { t } = useTranslation()
  const { theme } = useSettings()
  const isDark = theme === 'dark'
  const [scope, setScope] = useViewScope()
  const [view, setView] = useViewLayout()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [activeCompanyKey, setActiveCompanyKey] = useState<string | null>(null)
  const { data, isLoading } = useQuery<FunnelData>({
    queryKey: ['funnel'],
    queryFn: () => funnelApi.get(),
    enabled: scope === 'people',
  })
  const { data: companyData, isLoading: companyLoading } = useQuery<AllLeadsResponse>({
    queryKey: ['leads', 'all-pages'],
    queryFn: fetchAllLeadsPages,
  })
  const { data: companiesData } = useQuery<CompanyListResponse>({
    queryKey: ['companies'],
    queryFn: companiesApi.list,
    enabled: scope === 'companies',
  })
  const companyLeads = companyData?.leads ?? []
  const companyViews = useMemo(() => buildCompanyView(companyLeads), [companyLeads])
  const persistedCompanies = useMemo(
    () => new Map((companiesData?.companies ?? []).map((item) => [item.id, item])),
    [companiesData]
  )
  const activeCompany = activeCompanyKey
    ? companyViews.find((company) => company.key === activeCompanyKey) ?? null
    : null
  const refreshCompanyData = () => {
    queryClient.invalidateQueries({ queryKey: ['leads'] })
    queryClient.invalidateQueries({ queryKey: ['lead-stats'] })
    queryClient.invalidateQueries({ queryKey: ['companies'] })
    queryClient.invalidateQueries({ queryKey: ['funnel'] })
  }
  const companyPipeline = useMemo(
    () => companyViews.reduce((sum, company) => sum + company.estimatedValue, 0),
    [companyViews]
  )

  if (scope === 'companies') {
    const today = new Date().toISOString().slice(0, 10)
    const openCompanies = companyViews.filter((company) => isOpenLead(company.stage))
    const overdue = openCompanies.filter(
      (company) => company.nextActionDate && company.nextActionDate < today
    ).length
    return (
      <div className="lf-page">
        <div className="lf-wrap">
          <header className="lf-top">
            <div>
              <h1 className="lf-title">{t('Sales Funnel')}</h1>
              <div className="lf-sub">
                {t('{{count}} companies, {{contacts}} contacts', {
                  count: companyViews.length,
                  contacts: companyLeads.length,
                })}
              </div>
            </div>
            <div className="lf-tools">
              <ViewScopeToggle scope={scope} onChange={setScope} />
              <ViewLayoutToggle layout={view} onChange={setView} />
            </div>
          </header>

          <div className="lf-summary">
            <span>
              {t('Pipeline:')} <b>{formatBRL(companyPipeline)}</b>
            </span>
            <span>
              {t('Overdue actions:')}{' '}
              <b className={overdue > 0 ? 'lf-warn' : undefined}>{overdue}</b>
            </span>
          </div>

          {companyData?.truncated && (
            <div className="lf-alert lf-alert-warning" role="alert">
              {t('Some pages could not be loaded; company view may be incomplete.')}
            </div>
          )}
          {!companyData?.truncated && companyLeads.length > LARGE_COMPANY_VIEW_THRESHOLD && (
            <div className="lf-alert lf-alert-warning" role="note">
              {t('Lots of leads loaded ({{count}}); the company view may be slower.', {
                count: companyLeads.length,
              })}
            </div>
          )}

          {companyLoading ? (
            <div className="lf-empty-state">
              <p>{t('Loading...')}</p>
            </div>
          ) : companyViews.length === 0 ? (
            <div className="lf-empty-state">
              <h2>{t('Your funnel is empty')}</h2>
              <p>{t('Use "+ New lead" to get started')}</p>
            </div>
          ) : view === 'kanban' ? (
            <div className="lf-board">
              {LEAD_STAGES.map((stage) => {
                const items = companyViews.filter((company) => company.stage === stage.value)
                const sum = items.reduce((total, company) => total + company.estimatedValue, 0)
                return (
                  <section
                    key={stage.value}
                    className="lf-col"
                    aria-label={t(stage.value)}
                  >
                    <div className="lf-col-h">
                      <h2>
                        <span
                          className="lf-dot"
                          style={{ background: `var(${stage.colorVar})` }}
                        />
                        {t(stage.value)}
                      </h2>
                      <span className="lf-n">{items.length}</span>
                    </div>
                    <div className="lf-col-sum">{formatBRL(sum)}</div>
                    {items.length ? (
                      items.map((company) => {
                        const persisted = company.companyId
                          ? persistedCompanies.get(company.companyId)
                          : undefined
                        return (
                        <article
                          className="lf-card lf-company-card"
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
                  </section>
                )
              })}
            </div>
          ) : (
            <CompanyListTable
              companies={companyViews}
              persistedCompanies={persistedCompanies}
              onOpenCompany={setActiveCompanyKey}
            />
          )}
        </div>
        {activeCompany && (
          <CompanyPanel
            company={activeCompany}
            onClose={() => setActiveCompanyKey(null)}
            onOpenContact={(contactId) => {
            setActiveCompanyKey(null)
            navigate(`/leads?lead=${encodeURIComponent(contactId)}`)
          }}
            onCompanyChanged={refreshCompanyData}
          />
        )}
      </div>
    )
  }

  const chartData = data?.stages.map((stage) => ({
    stage: t(stage.stage).toUpperCase(),
    count: stage.count,
    value: stage.total_value,
    conversionRate: stage.conversion_rate,
  }))

  const colors: Record<string, string> = {
    new: '#3b82f6',
    contacted: '#06b6d4',
    qualified: '#8b5cf6',
    proposal: '#eab308',
    won: '#10b981',
    lost: '#ef4444',
  }

  const axisColor = isDark ? '#9ca3af' : '#6b7280'
  const gridColor = isDark ? '#374151' : '#e5e7eb'

  return (
    <div className="container mx-auto px-4 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4 mb-8">
        <h1 className="text-3xl font-bold text-gray-900">{t('Sales Funnel')}</h1>
        <div className="flex flex-wrap items-center gap-2">
          <ViewScopeToggle scope={scope} onChange={setScope} />
          <ViewLayoutToggle layout={view} onChange={setView} />
        </div>
      </div>

      {/* Summary Stats */}
      {data && (
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6 mb-8">
          <div className="card">
            <p className="text-sm font-medium text-gray-600 mb-1">{t('Total Leads')}</p>
            <p className="text-3xl font-bold text-gray-900">{data.total_leads}</p>
          </div>
          <div className="card">
            <p className="text-sm font-medium text-gray-600 mb-1">{t('Pipeline Value')}</p>
            <p className="text-3xl font-bold text-gray-900">
              ${(data.total_value / 1000).toFixed(0)}K
            </p>
          </div>
          <div className="card">
            <p className="text-sm font-medium text-gray-600 mb-1">{t('Conversion Rate')}</p>
            <p className="text-3xl font-bold text-gray-900">
              {data.overall_conversion_rate.toFixed(1)}%
            </p>
          </div>
        </div>
      )}

      {/* Funnel Visualization */}
      <div className="card mb-8">
        <h2 className="text-lg font-semibold text-gray-900 mb-6">{t('Lead Count by Stage')}</h2>
        {isLoading ? (
          <div className="text-center py-12 text-gray-500">{t('Loading...')}</div>
        ) : chartData && chartData.length > 0 ? (
          <ResponsiveContainer width="100%" height={400}>
            <BarChart
              data={chartData}
              layout="vertical"
              margin={{ top: 20, right: 30, left: 20, bottom: 5 }}
            >
              <CartesianGrid strokeDasharray="3 3" stroke={gridColor} />
              <XAxis
                type="number"
                tick={{ fill: axisColor, fontSize: 12 }}
                tickLine={{ stroke: gridColor }}
              />
              <YAxis
                dataKey="stage"
                type="category"
                width={100}
                tick={{ fill: axisColor, fontSize: 12 }}
                tickLine={{ stroke: gridColor }}
              />
              <Tooltip
                contentStyle={{
                  backgroundColor: isDark ? '#111827' : 'white',
                  border: `1px solid ${isDark ? '#374151' : '#e5e7eb'}`,
                  borderRadius: '8px',
                  boxShadow: '0 4px 6px -1px rgba(0, 0, 0, 0.1)',
                }}
                labelStyle={{
                  fontWeight: 600,
                  color: isDark ? '#f9fafb' : '#111827',
                  marginBottom: '4px',
                }}
              />
              <Bar
                dataKey="count"
                radius={[0, 8, 8, 0]}
                animationDuration={800}
                animationBegin={100}
                animationEasing="ease-out"
              >
                {chartData?.map((_entry, index) => {
                  const stageKey = data?.stages[index].stage as keyof typeof colors
                  return <Cell key={`cell-${index}`} fill={colors[stageKey] || '#6b7280'} />
                })}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
        ) : (
          <div className="text-center py-12 text-gray-500">{t('No data available')}</div>
        )}
      </div>

      {/* Stage Details */}
      <div className="card">
        <h2 className="text-lg font-semibold text-gray-900 mb-4">{t('Stage Breakdown')}</h2>
        <div className="space-y-4">
          {data?.stages.map((stage) => {
            const stageKey = stage.stage as keyof typeof colors
            return (
              <div key={stage.stage} className="relative">
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-3">
                    <div
                      className="w-3 h-3 rounded-full"
                      style={{ backgroundColor: colors[stageKey] || '#6b7280' }}
                    />
                    <span className="font-medium text-gray-900 capitalize">
                      {t(stage.stage)}
                    </span>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className="text-sm text-gray-600">
                      {t('{{count}} leads', { count: stage.count })}
                    </span>
                    <span className="text-sm font-semibold text-gray-900">
                      ${(stage.total_value / 1000).toFixed(0)}K
                    </span>
                    {stage.conversion_rate !== null && stage.conversion_rate !== undefined && (
                      <div className="flex items-center gap-1 text-sm text-gray-600">
                        <TrendingDown size={14} />
                        {stage.conversion_rate.toFixed(1)}%
                      </div>
                    )}
                  </div>
                </div>
                <div className="h-2 bg-gray-100 rounded-full overflow-hidden">
                  <div
                    className="h-full transition-all"
                    style={{
                      width: `${(stage.count / (data.total_leads || 1)) * 100}%`,
                      backgroundColor: colors[stageKey] || '#6b7280',
                    }}
                  />
                </div>
              </div>
            )
          })}
        </div>
      </div>

      <div className="lf-page lf-embed">
        <div className="lf-wrap">
          <h2 className="lf-title" style={{ fontSize: '20px' }}>
            {t('Leads')}
          </h2>
          {companyLoading ? (
            <div className="lf-empty-state">
              <p>{t('Loading...')}</p>
            </div>
          ) : companyLeads.length === 0 ? (
            <div className="lf-empty-state">
              <p>{t('No leads found.')}</p>
            </div>
          ) : view === 'kanban' ? (
            <PeopleKanban
              leads={companyLeads}
              onOpenLead={(id) => navigate(`/leads?lead=${encodeURIComponent(id)}`)}
            />
          ) : (
            <PeopleTable
              leads={companyLeads}
              onOpenLead={(id) => navigate(`/leads?lead=${encodeURIComponent(id)}`)}
            />
          )}
        </div>
      </div>
    </div>
  )
}

function CompanyListTable({
  companies,
  persistedCompanies,
  onOpenCompany,
}: {
  companies: CompanyView[]
  persistedCompanies: Map<string, CompanySummary>
  onOpenCompany: (key: string) => void
}) {
  const { t } = useTranslation()
  return (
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
          {companies.map((company) => (
            <tr
              key={company.key}
              tabIndex={0}
              onClick={() => onOpenCompany(company.key)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  onOpenCompany(company.key)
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
                <span className="lf-comp-next-msg" title={company.nextMessage ?? ''}>
                  {company.nextMessage || '—'}
                </span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function PeopleKanban({
  leads,
  onOpenLead,
}: {
  leads: Lead[]
  onOpenLead: (id: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="lf-board">
      {LEAD_STAGES.map((stage) => {
        const items = leads.filter((lead) => lead.stage === stage.value)
        const sum = items.reduce((total, lead) => total + (lead.estimated_value ?? 0), 0)
        return (
          <section key={stage.value} className="lf-col" aria-label={t(stage.value)}>
            <div className="lf-col-h">
              <h2>
                <span
                  className="lf-dot"
                  style={{ background: `var(${stage.colorVar})` }}
                />
                {t(stage.value)}
              </h2>
              <span className="lf-n">{items.length}</span>
            </div>
            <div className="lf-col-sum">{formatBRL(sum)}</div>
            {items.length ? (
              items.map((lead) => (
                <article
                  key={lead.id}
                  className="lf-card"
                  tabIndex={0}
                  role="button"
                  onClick={() => onOpenLead(lead.id)}
                  onKeyDown={(event) => {
                    if (event.key === 'Enter') {
                      event.preventDefault()
                      onOpenLead(lead.id)
                    }
                  }}
                >
                  <div className="lf-row">
                    <span className="lf-t">{lead.name}</span>
                    <span className={`lf-pts${lead.score >= 75 ? ' hi' : ''}`}>
                      {lead.score}
                    </span>
                  </div>
                  <div className="lf-c">
                    {[
                      lead.contact_info?.company,
                      lead.contact_info?.city,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                  <div className="lf-row">
                    <span className="lf-val">{formatBRL(lead.estimated_value)}</span>
                    <span className="lf-next">
                      {lead.next_action_date
                        ? formatDateBR(lead.next_action_date)
                        : t('No action')}
                    </span>
                  </div>
                  <div className="lf-c">{lead.owner || t('Unassigned')}</div>
                </article>
              ))
            ) : (
              <div className="lf-empty-col">{t('No leads found.')}</div>
            )}
          </section>
        )
      })}
    </div>
  )
}

function PeopleTable({
  leads,
  onOpenLead,
}: {
  leads: Lead[]
  onOpenLead: (id: string) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="lf-tbl">
      <table className="lf-table">
        <thead>
          <tr>
            <th>{t('Name and role')}</th>
            <th>{t('Company')}</th>
            <th>{t('Stage')}</th>
            <th className="lf-num">{t('Value')}</th>
            <th>{t('Next action')}</th>
            <th>{t('Responsible')}</th>
          </tr>
        </thead>
        <tbody>
          {leads.map((lead) => (
            <tr
              key={lead.id}
              tabIndex={0}
              onClick={() => onOpenLead(lead.id)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') {
                  event.preventDefault()
                  onOpenLead(lead.id)
                }
              }}
            >
              <td>
                <b>{lead.name}</b>
                <div className="lf-cargo">{lead.contact_info?.title ?? ''}</div>
              </td>
              <td>{lead.contact_info?.company ?? ''}</td>
              <td>
                <span
                  className="lf-stage"
                  style={{
                    background: stageColorVar(lead.stage),
                    color: 'var(--lf-bg)',
                  }}
                >
                  {t(lead.stage)}
                </span>
              </td>
              <td className="lf-num">{formatBRL(lead.estimated_value)}</td>
              <td>
                {lead.next_action_date
                  ? formatDateBR(lead.next_action_date)
                  : t('No action')}
              </td>
              <td>{lead.owner || t('Unassigned')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
