import axios from 'axios'
import type {
  AppSettings,
  CompanyDetail,
  CompanyListResponse,
  CompanySummary,
  Lead,
  LeadInteraction,
  LeadStats,
  FunnelData,
  Task,
  User,
  LinkedInAction,
  LinkedInActionCreatePayload,
  LinkedInCandidate,
  LinkedInConversation,
  LinkedInNewLead,
  LinkedInSettings,
  LinkedInStatus,
} from '../types'

const api = axios.create({
  baseURL: '/api/v1',
  headers: {
    'Content-Type': 'application/json',
  },
})

api.interceptors.response.use(
  (response) => response,
  (error) => {
    const url: string = error.config?.url ?? ''
    if (error.response?.status === 401 && !url.startsWith('/auth/')) {
      window.location.reload()
    }
    return Promise.reject(error)
  }
)

export const authApi = {
  me: async () => {
    const { data } = await api.get<{ user: User }>('/auth/me')
    return data.user
  },

  login: async (username: string, password: string) => {
    const { data } = await api.post<{ user: User }>('/auth/login', { username, password })
    return data.user
  },

  logout: async () => {
    await api.post('/auth/logout')
  },

  changePassword: async (currentPassword: string, newPassword: string) => {
    await api.post('/auth/change-password', {
      current_password: currentPassword,
      new_password: newPassword,
    })
  },
}

export const settingsApi = {
  get: async () => {
    const { data } = await api.get<AppSettings>('/settings')
    return data
  },

  update: async (updates: Partial<AppSettings>) => {
    const { data } = await api.patch<AppSettings>('/settings', updates)
    return data
  },
}

export const adminApi = {
  listUsers: async () => {
    const { data } = await api.get<{ users: User[] }>('/admin/users')
    return data.users
  },

  createUser: async (payload: { username: string; password: string; is_admin?: boolean }) => {
    const { data } = await api.post<{ user: User }>('/admin/users', payload)
    return data.user
  },

  updateUser: async (
    id: string,
    payload: { password?: string; is_active?: boolean; is_admin?: boolean }
  ) => {
    const { data } = await api.patch<{ user: User }>(`/admin/users/${id}`, payload)
    return data.user
  },

  deleteUser: async (id: string) => {
    await api.delete(`/admin/users/${id}`)
  },
}

interface LeadPageResponse {
  leads: Lead[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export interface AllLeadsResponse {
  leads: Lead[]
  total: number
  pages_loaded: number
  total_pages: number
  truncated: boolean
}

export const COMPANY_VIEW_PAGE_SIZE = 500
export const LARGE_COMPANY_VIEW_THRESHOLD = 2000
const MAX_COMPANY_VIEW_PAGES = 200

/** Fetch every page of /leads/ for company grouping instead of only the first 500 leads. */
export async function fetchAllLeadsPages(): Promise<AllLeadsResponse> {
  const leads: Lead[] = []
  let page = 1
  let totalPages = 1
  let total = 0
  let pagesLoaded = 0
  let truncated = false

  while (page <= totalPages) {
    const { data } = await api.get<LeadPageResponse>('/leads/', {
      params: { page, page_size: COMPANY_VIEW_PAGE_SIZE },
    })
    leads.push(...(data.leads ?? []))
    total = Number(data.total) || leads.length
    totalPages = Number(data.total_pages) || 1
    pagesLoaded += 1
    if (page >= MAX_COMPANY_VIEW_PAGES && page < totalPages) {
      truncated = true
      break
    }
    if (!data.leads?.length) break
    page += 1
  }

  return {
    leads,
    total,
    pages_loaded: pagesLoaded,
    total_pages: totalPages,
    truncated,
  }
}

export const leadsApi = {
  getAll: async (params?: { page?: number; page_size?: number; stage?: string; search?: string }) => {
    const { data } = await api.get('/leads/', { params })
    return data
  },

  getById: async (id: string) => {
    const { data } = await api.get<Lead>(`/leads/${id}`)
    return data
  },

  create: async (lead: Partial<Lead>) => {
    const { data } = await api.post<Lead>('/leads/', lead)
    return data
  },

  update: async (id: string, updates: Partial<Lead>) => {
    const { data } = await api.patch<Lead>(`/leads/${id}`, updates)
    return data
  },

  delete: async (id: string) => {
    await api.delete(`/leads/${id}`)
  },

  addInteraction: async (
    leadId: string,
    payload: { type: string; text: string; date?: string; summary?: string | null }
  ) => {
    const { data } = await api.post<LeadInteraction>(`/leads/${leadId}/interactions`, payload)
    return data
  },

  getStats: async () => {
    const { data } = await api.get<LeadStats>('/leads/stats/overview')
    return data
  },

  importLeads: async (leads: Partial<Lead>[]) => {
    const { data } = await api.post('/leads/import', { leads, source: 'import' })
    return data
  },
}

export const companiesApi = {
  list: async () => {
    const { data } = await api.get<CompanyListResponse>('/companies')
    return data
  },

  get: async (id: string) => {
    const { data } = await api.get<CompanyDetail>(`/companies/${id}`)
    return data
  },

  create: async (payload: Partial<CompanySummary>) => {
    const { data } = await api.post<CompanySummary>('/companies', payload)
    return data
  },

  update: async (id: string, updates: Partial<CompanySummary>) => {
    const { data } = await api.patch<CompanySummary>(`/companies/${id}`, updates)
    return data
  },

  addContact: async (companyId: string, payload: Partial<Lead> & { decision_role?: string }) => {
    const { data } = await api.post<Lead>(`/companies/${companyId}/contacts`, payload)
    return data
  },

  updateContact: async (companyId: string, contactId: string, updates: Record<string, unknown>) => {
    const { data } = await api.patch<Lead>(
      `/companies/${companyId}/contacts/${contactId}`,
      updates
    )
    return data
  },

  addTouch: async (
    companyId: string,
    payload: {
      channel: string
      contact_id?: string
      date?: string
      summary?: string
      text: string
    }
  ) => {
    const { data } = await api.post<LeadInteraction>(`/companies/${companyId}/touches`, payload)
    return data
  },
}

export const funnelApi = {
  get: async (params?: { start_date?: string; end_date?: string }) => {
    const { data } = await api.get<FunnelData>('/funnel/', { params })
    return data
  },
}

interface TaskPageResponse {
  tasks: Task[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export async function fetchAllTasksPages(): Promise<Task[]> {
  const tasks: Task[] = []
  let page = 1
  let totalPages = 1

  while (page <= totalPages) {
    const { data } = await api.get<TaskPageResponse>('/tasks/', {
      params: { page, page_size: 100 },
    })
    tasks.push(...(data.tasks ?? []))
    totalPages = Number(data.total_pages) || 1
    if (!data.tasks?.length) break
    page += 1
    if (page > 200 && page <= totalPages) break
  }

  return tasks
}

export const tasksApi = {
  getAll: async (params?: {
    page?: number
    page_size?: number
    lead_id?: string
    status?: string
    assigned_to?: string
  }) => {
    const { data } = await api.get('/tasks/', { params })
    return data
  },

  getById: async (id: string) => {
    const { data } = await api.get<Task>(`/tasks/${id}`)
    return data
  },

  create: async (task: Partial<Task>) => {
    const { data } = await api.post<Task>('/tasks/', task)
    return data
  },

  update: async (id: string, updates: Partial<Task>) => {
    const { data } = await api.patch<Task>(`/tasks/${id}`, updates)
    return data
  },

  delete: async (id: string) => {
    await api.delete(`/tasks/${id}`)
  },
}

export const automationApi = {
  getOverdueTasks: async () => {
    const { data } = await api.get<Task[]>('/automation/overdue')
    return data
  },

  getTasksNeedingReminders: async () => {
    const { data } = await api.get<Task[]>('/automation/reminders')
    return data
  },

  createStaleLeadTasks: async (daysInactive: number = 7) => {
    const { data } = await api.post<Task[]>('/automation/stale-leads', null, {
      params: { days_inactive: daysInactive },
    })
    return data
  },
}

const rawApi = axios.create({
  baseURL: '/api/v1',
})

rawApi.interceptors.response.use(
  (response) => response,
  (error) => {
    const url: string = error.config?.url ?? ''
    if (error.response?.status === 401 && !url.startsWith('/auth/')) {
      window.location.reload()
    }
    return Promise.reject(error)
  }
)

function filenameFromDisposition(disposition: string | undefined, fallback: string): string {
  if (!disposition) return fallback
  const match = /filename\*?=(?:UTF-8''|")?([^";]+)/i.exec(disposition)
  return match ? decodeURIComponent(match[1].replace(/"/g, '')) : fallback
}

export interface ExportFiltersPayload {
  search?: string
  owner?: string
}

export const dataApi = {
  template: async () => {
    const response = await rawApi.get('/data/template', { responseType: 'blob' })
    return {
      blob: response.data as Blob,
      filename: filenameFromDisposition(
        response.headers['content-disposition'],
        'modelo-importacao-leads.csv'
      ),
    }
  },

  exportPreview: async (filters: ExportFiltersPayload | undefined, scope: string) => {
    const { data } = await rawApi.post<{ count: number }>('/data/export/preview', {
      filters,
      scope,
    })
    return data
  },

  exportLeads: async (payload: {
    format: 'csv' | 'json'
    scope: 'all' | 'filtered'
    filters?: ExportFiltersPayload
    fields: string[]
  }) => {
    const response = await rawApi.post('/data/export', payload, { responseType: 'blob' })
    return {
      blob: response.data as Blob,
      filename: filenameFromDisposition(
        response.headers['content-disposition'],
        `voxxone-leads.${payload.format}`
      ),
    }
  },

  importPreview: async (
    file: File,
    mapping: Record<string, string | null> | null,
    duplicateMode: string
  ) => {
    const form = new FormData()
    form.append('file', file)
    if (mapping) form.append('mapping', JSON.stringify(mapping))
    form.append('duplicate_mode', duplicateMode)
    const { data } = await rawApi.post('/data/import/preview', form)
    return data
  },

  importCommit: async (
    file: File,
    mapping: Record<string, string | null> | null,
    duplicateMode: string
  ) => {
    const form = new FormData()
    form.append('file', file)
    if (mapping) form.append('mapping', JSON.stringify(mapping))
    form.append('duplicate_mode', duplicateMode)
    const { data } = await rawApi.post('/data/import/commit', form)
    return data
  },
}

export interface McpApiKeyItem {
  id: string
  name: string
  prefix: string
  scopes?: string[]
  kid?: string
  rate_limit_per_minute: number
  created_at: string | null
  expires_at: string | null
  last_used_at: string | null
  revoked_at: string | null
  status: 'active' | 'expired' | 'revoked'
}

export const mcpApi = {
  listKeys: async () => {
    const { data } = await api.get<{ keys: McpApiKeyItem[] }>('/mcp/keys')
    return data.keys
  },

  createKey: async (payload: { name: string; expires_in_days?: number | null; rate_limit_per_minute: number; scopes?: string[] }) => {
    const { data } = await api.post<{ key: McpApiKeyItem; token: string }>('/mcp/keys', payload)
    return data
  },

  rotateKey: async (id: string, payload: { expires_in_days?: number | null } = {}) => {
    const { data } = await api.post<{ key: McpApiKeyItem; token: string }>(`/mcp/keys/${id}/rotate`, payload)
    return data
  },

  revokeKey: async (id: string) => {
    const { data } = await api.post<{ key: McpApiKeyItem }>(`/mcp/keys/${id}/revoke`)
    return data.key
  },

  deleteKey: async (id: string) => {
    const { data } = await api.delete<{ deleted: boolean; id: string }>(`/mcp/keys/${id}`)
    return data
  },
}

export const teamApi = {
  list: async () => {
    const { data } = await api.get<{ users: string[] }>('/team/users')
    return data.users
  },
}

export const linkedinApi = {
  status: async () => {
    const { data } = await api.get<LinkedInStatus>('/linkedin/status')
    return data
  },

  getSettings: async () => {
    const { data } = await api.get<LinkedInSettings>('/linkedin/settings')
    return data
  },

  updateSettings: async (updates: Partial<LinkedInSettings>) => {
    const { data } = await api.patch<LinkedInSettings>('/linkedin/settings', updates)
    return data
  },

  listConversations: async (params?: { only_network?: boolean }) => {
    const { data } = await api.get<{ conversations: LinkedInConversation[] }>(
      '/linkedin/conversations',
      { params }
    )
    return data.conversations
  },

  getConversation: async (id: string) => {
    const { data } = await api.get<LinkedInConversation>(`/linkedin/conversations/${id}`)
    return data
  },

  importConversation: async (id: string) => {
    const { data } = await api.post<{ lead_id: string; name: string }>(
      `/linkedin/conversations/${id}/import`
    )
    return data
  },

  listActions: async (params?: { status?: string; action_type?: string }) => {
    const { data } = await api.get<{ actions: LinkedInAction[] }>('/linkedin/actions', {
      params,
    })
    return data.actions
  },

  createAction: async (payload: LinkedInActionCreatePayload) => {
    const { data } = await api.post<LinkedInAction>('/linkedin/actions', payload)
    return data
  },

  approveAction: async (id: string) => {
    const { data } = await api.post<LinkedInAction>(`/linkedin/actions/${id}/approve`)
    return data
  },

  cancelAction: async (id: string) => {
    const { data } = await api.post<LinkedInAction>(`/linkedin/actions/${id}/cancel`)
    return data
  },

  listNewLeads: async () => {
    const { data } = await api.get<{ leads: LinkedInNewLead[] }>('/linkedin/new-leads')
    return data.leads
  },

  listDiscoveries: async (params?: { status?: string }) => {
    const { data } = await api.get<{ discoveries: LinkedInCandidate[] }>(
      '/linkedin/discoveries',
      { params }
    )
    return data.discoveries
  },

  importDiscovery: async (id: string) => {
    const { data } = await api.post<{ lead_id: string; name: string }>(
      `/linkedin/discoveries/${id}/import`
    )
    return data
  },

  dismissDiscovery: async (id: string) => {
    const { data } = await api.post<LinkedInCandidate>(
      `/linkedin/discoveries/${id}/dismiss`
    )
    return data
  },

  inviteDiscovery: async (id: string, payload: { note?: string; auto_approve?: boolean }) => {
    const { data } = await api.post<{ action: LinkedInAction; lead_id: string }>(
      `/linkedin/discoveries/${id}/invite`,
      payload
    )
    return data
  },
}
