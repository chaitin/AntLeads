export interface LinkedInCompanyRefreshField {
  field: string
  label: string
  current?: string | null
  captured?: string | null
  changed?: boolean
}

export interface LinkedInCompanyRefreshResult {
  matched?: boolean
  company_id?: string | null
  company_name?: string | null
  linkedin?: string | null
  fields?: LinkedInCompanyRefreshField[]
  captured?: Record<string, unknown>
  applied?: boolean
  updated_fields?: string[]
  detail?: string | null
}

export interface LinkedInContactRefreshField {
  field: string
  label: string
  current?: string | null
  captured?: string | null
  changed?: boolean
}

export interface LinkedInContactRefreshResult {
  matched?: boolean
  lead_id?: string | null
  lead_name?: string | null
  profile_url?: string
  fields?: LinkedInContactRefreshField[]
  captured?: Record<string, unknown>
  applied?: boolean
  skipped?: boolean
  updated_fields?: string[]
  detail?: string | null
}

const DASHBOARD_SOURCE = 'uplay-leads-dashboard'
const EXTENSION_SOURCE = 'uplay-leads-extension'

function newRequestId(): string {
  return `uplay-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function pingExtension(timeoutMs = 1500): Promise<boolean> {
  const requestId = newRequestId()
  return new Promise((resolve) => {
    let settled = false
    const finish = (value: boolean) => {
      if (settled) return
      settled = true
      window.clearTimeout(timer)
      window.removeEventListener('message', onMessage)
      resolve(value)
    }
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window) return
      const data = event.data as
        | { source?: string; type?: string; requestId?: string }
        | undefined
      if (
        data?.source === EXTENSION_SOURCE &&
        data.type === 'EXTENSION_READY' &&
        (!data.requestId || data.requestId === requestId)
      ) {
        finish(true)
      }
    }
    const timer = window.setTimeout(() => finish(false), timeoutMs)
    window.addEventListener('message', onMessage)
    window.postMessage(
      { source: DASHBOARD_SOURCE, type: 'PING_EXTENSION', requestId },
      window.location.origin
    )
  })
}

export async function captureLeadContactFromLinkedIn(payload: {
  leadId: string
  profileUrl: string
  leadName?: string
}): Promise<LinkedInContactRefreshResult> {
  if (!(await pingExtension())) {
    throw new Error(
      'Extensão uPlay Leads LinkedIn Bridge não encontrada. Atualize a extensão em chrome://extensions e recarregue esta página.'
    )
  }
  const requestId = newRequestId()
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      cleanup()
      reject(
        new Error(
          'Tempo esgotado aguardando a extensão capturar o perfil do LinkedIn. Verifique se o LinkedIn está logado e tente novamente.'
        )
      )
    }, 60000)
    const cleanup = () => {
      window.clearTimeout(timeout)
      window.removeEventListener('message', onMessage)
    }
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window) return
      const data = event.data as
        | {
            source?: string
            type?: string
            requestId?: string
            ok?: boolean
            result?: LinkedInContactRefreshResult
            error?: string
          }
        | undefined
      if (
        data?.source !== EXTENSION_SOURCE ||
        data.type !== 'CAPTURE_LEAD_CONTACT_RESULT' ||
        data.requestId !== requestId
      ) {
        return
      }
      cleanup()
      if (!data.ok) {
        reject(new Error(data.error || 'Não foi possível capturar os dados do LinkedIn.'))
        return
      }
      resolve(data.result || {})
    }
    window.addEventListener('message', onMessage)
    window.postMessage(
      {
        source: DASHBOARD_SOURCE,
        type: 'CAPTURE_LEAD_CONTACT',
        requestId,
        leadId: payload.leadId,
        profileUrl: payload.profileUrl,
        leadName: payload.leadName || null,
      },
      window.location.origin
    )
  })
}

export async function captureCompanyFromLinkedIn(payload: {
  companyId: string
  companyName?: string
  linkedinUrl?: string | null
}): Promise<LinkedInCompanyRefreshResult> {
  if (!(await pingExtension())) {
    throw new Error(
      'Extensão uPlay Leads LinkedIn Bridge não encontrada. Atualize a extensão em chrome://extensions e recarregue esta página.'
    )
  }
  const requestId = newRequestId()
  return new Promise((resolve, reject) => {
    const timeout = window.setTimeout(() => {
      cleanup()
      reject(
        new Error(
          'Tempo esgotado aguardando a extensão atualizar a empresa no LinkedIn. Verifique se o LinkedIn está logado e tente novamente.'
        )
      )
    }, 90000)
    const cleanup = () => {
      window.clearTimeout(timeout)
      window.removeEventListener('message', onMessage)
    }
    const onMessage = (event: MessageEvent) => {
      if (event.source !== window) return
      const data = event.data as
        | {
            source?: string
            type?: string
            requestId?: string
            ok?: boolean
            result?: LinkedInCompanyRefreshResult
            error?: string
          }
        | undefined
      if (
        data?.source !== EXTENSION_SOURCE ||
        data.type !== 'CAPTURE_COMPANY_PROFILE_RESULT' ||
        data.requestId !== requestId
      ) {
        return
      }
      cleanup()
      if (!data.ok) {
        reject(new Error(data.error || 'Não foi possível capturar os dados da empresa no LinkedIn.'))
        return
      }
      resolve(data.result || {})
    }
    window.addEventListener('message', onMessage)
    window.postMessage(
      {
        source: DASHBOARD_SOURCE,
        type: 'CAPTURE_COMPANY_PROFILE',
        requestId,
        companyId: payload.companyId,
        companyName: payload.companyName || null,
        linkedinUrl: payload.linkedinUrl || null,
      },
      window.location.origin
    )
  })
}
