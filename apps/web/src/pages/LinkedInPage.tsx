import { useEffect, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertCircle,
  CheckCircle,
  Copy,
  Linkedin,
  MessageSquare,
  RefreshCw,
  Send,
  UserPlus,
} from 'lucide-react'
import { linkedinApi, mcpApi } from '../services/api'
import type {
  LinkedInAction,
  LinkedInActionCreatePayload,
  LinkedInCandidate,
  LinkedInNewLead,
  LinkedInSettings,
} from '../types'
import '../linkedin.css'

type Tab = 'conversations' | 'actions' | 'new-leads' | 'discoveries' | 'settings'

const STAGE_LABELS: Record<string, string> = {
  new: 'Novo',
  contacted: 'Contatado',
  qualified: 'Qualificado',
  proposal: 'Proposta',
  won: 'Ganho',
  lost: 'Perdido',
}

const ACTION_STATUS_LABELS: Record<string, string> = {
  pending_approval: 'Aguardando aprovação',
  queued: 'Na fila',
  executing: 'Executando',
  done: 'Concluída',
  failed: 'Falhou',
  blocked: 'Bloqueada',
  cancelled: 'Cancelada',
}

const ACTION_TYPE_LABELS: Record<string, string> = {
  message: 'Mensagem',
  invite: 'Convite',
  verify: 'Verificar conexão',
}

function formatDateTime(value?: string | null): string {
  if (!value) return '—'
  const date = new Date(value.endsWith('Z') ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('pt-BR')
}

function degreeLabel(degree?: string | null): string {
  if (degree === '1st') return '1º grau'
  if (degree === '2nd') return '2º grau'
  if (degree === '3rd+') return '3º grau+'
  return 'Não verificado'
}

function errorDetail(error: unknown): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (!item || typeof item !== 'object') return ''
        const entry = item as { msg?: string; loc?: unknown[] }
        const field =
          Array.isArray(entry.loc) && entry.loc.length > 1 ? ` (${entry.loc.slice(1).join('.')})` : ''
        return `${entry.msg ?? 'Valor inválido'}${field}`
      })
      .filter(Boolean)
    if (messages.length) return messages.join('; ')
  }
  return 'Não foi possível concluir a operação.'
}

function actionSummary(action: LinkedInAction): string {
  const payload = action.payload || {}
  if (action.action_type === 'message') return String(payload.message || '')
  if (action.action_type === 'invite') return String(payload.note || 'Convite sem nota')
  return 'Verificar grau de conexão no perfil'
}

export default function LinkedInPage() {
  const queryClient = useQueryClient()
  const [tab, setTab] = useState<Tab>('conversations')
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [messageText, setMessageText] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [generatedToken, setGeneratedToken] = useState('')
  const [copied, setCopied] = useState(false)
  const [form, setForm] = useState<Partial<LinkedInSettings>>({})

  const statusQuery = useQuery({
    queryKey: ['linkedin-status'],
    queryFn: linkedinApi.status,
    refetchInterval: 10000,
  })
  const settingsQuery = useQuery({
    queryKey: ['linkedin-settings'],
    queryFn: linkedinApi.getSettings,
  })
  const conversationsQuery = useQuery({
    queryKey: ['linkedin-conversations'],
    queryFn: () => linkedinApi.listConversations(),
    refetchInterval: 15000,
  })
  const conversationQuery = useQuery({
    queryKey: ['linkedin-conversation', selectedId],
    queryFn: () => linkedinApi.getConversation(selectedId as string),
    enabled: Boolean(selectedId),
    refetchInterval: 8000,
  })
  const actionsQuery = useQuery({
    queryKey: ['linkedin-actions'],
    queryFn: () => linkedinApi.listActions(),
    refetchInterval: 5000,
  })
  const newLeadsQuery = useQuery({
    queryKey: ['linkedin-new-leads'],
    queryFn: () => linkedinApi.listNewLeads(),
    refetchInterval: 15000,
  })
  const discoveriesQuery = useQuery({
    queryKey: ['linkedin-discoveries'],
    queryFn: () => linkedinApi.listDiscoveries(),
    refetchInterval: 15000,
  })

  useEffect(() => {
    if (settingsQuery.data) setForm(settingsQuery.data)
  }, [settingsQuery.data])

  useEffect(() => {
    setMessageText('')
  }, [selectedId])

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ['linkedin-status'] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-settings'] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-conversations'] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-conversation', selectedId] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-actions'] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-new-leads'] })
    queryClient.invalidateQueries({ queryKey: ['linkedin-discoveries'] })
    queryClient.invalidateQueries({ queryKey: ['leads'] })
  }

  const actionMutation = useMutation({
    mutationFn: (payload: LinkedInActionCreatePayload) => linkedinApi.createAction(payload),
    onSuccess: (action) => {
      setError('')
      setNotice(
        action.status === 'queued'
          ? 'Ação na fila. A extensão conectada vai executá-la no LinkedIn.'
          : 'Ação criada e aguardando aprovação.'
      )
      invalidate()
    },
    onError: (err) => {
      setNotice('')
      setError(errorDetail(err))
    },
  })

  const approveMutation = useMutation({
    mutationFn: (id: string) => linkedinApi.approveAction(id),
    onSuccess: () => {
      setError('')
      setNotice('Ação aprovada e enviada para a fila da extensão.')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const cancelMutation = useMutation({
    mutationFn: (id: string) => linkedinApi.cancelAction(id),
    onSuccess: () => {
      setError('')
      setNotice('Ação cancelada.')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const importConversationMutation = useMutation({
    mutationFn: (id: string) => linkedinApi.importConversation(id),
    onSuccess: (result) => {
      setError('')
      setNotice(`Lead criado: ${result.name}.`)
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const importDiscoveryMutation = useMutation({
    mutationFn: (id: string) => linkedinApi.importDiscovery(id),
    onSuccess: (result) => {
      setError('')
      setNotice(`Lead importado: ${result.name}.`)
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const dismissDiscoveryMutation = useMutation({
    mutationFn: (id: string) => linkedinApi.dismissDiscovery(id),
    onSuccess: () => {
      setError('')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const inviteDiscoveryMutation = useMutation({
    mutationFn: ({ id, note }: { id: string; note: string }) =>
      linkedinApi.inviteDiscovery(id, { note }),
    onSuccess: () => {
      setError('')
      setNotice('Perfil importado e convite colocado na fila da extensão.')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const settingsMutation = useMutation({
    mutationFn: (updates: Partial<LinkedInSettings>) => linkedinApi.updateSettings(updates),
    onSuccess: () => {
      setError('')
      setNotice('Configurações salvas.')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const tokenMutation = useMutation({
    mutationFn: () =>
      mcpApi.createKey({
        name: 'Extensão LinkedIn',
        expires_in_days: 365,
        rate_limit_per_minute: 240,
        scopes: ['linkedin:read', 'linkedin:write'],
      }),
    onSuccess: (data) => {
      setGeneratedToken(data.token)
      setCopied(false)
      setError('')
      setNotice('Token gerado. Copie agora: ele não será exibido novamente.')
    },
    onError: (err) => setError(errorDetail(err)),
  })

  const sendMessage = () => {
    const conversation = conversationQuery.data
    if (!conversation || !conversation.lead_id) {
      setError('Crie ou vincule um lead antes de enviar mensagens.')
      return
    }
    const text = messageText.trim()
    if (!text) {
      setError('Digite o texto da mensagem.')
      return
    }
    if (text.length > 3000) {
      setError('A mensagem deve ter no máximo 3000 caracteres.')
      return
    }
    if (!window.confirm(`Enviar mensagem para ${conversation.participant_name}?`)) return
    actionMutation.mutate({
      action_type: 'message',
      conversation_id: conversation.id,
      message: text,
    })
    setMessageText('')
  }

  const verifyLead = (leadId: string) => {
    actionMutation.mutate({
      action_type: 'verify',
      lead_id: leadId,
    })
  }

  const handleInvite = (candidate: LinkedInCandidate) => {
    const note = window.prompt(
      'Nota do convite (opcional, até 300 caracteres):',
      ''
    )
    if (note === null) return
    if (note.length > 300) {
      setError('A nota do convite deve ter no máximo 300 caracteres.')
      return
    }
    inviteDiscoveryMutation.mutate({ id: candidate.id, note })
  }

  const handleSaveSettings = (event: React.FormEvent) => {
    event.preventDefault()
    settingsMutation.mutate(form)
  }

  const handleCopyToken = async () => {
    if (!generatedToken) return
    try {
      await navigator.clipboard.writeText(generatedToken)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const status = statusQuery.data
  const connected = Boolean(status?.connected)
  const selected = conversationQuery.data

  return (
    <div className="ln-page">
      <div className="ln-header">
        <div>
          <h1>
            <Linkedin size={26} /> LinkedIn
          </h1>
          <p>
            Integração via extensão de navegador. Somente conexões de 1º grau podem receber
            mensagens.
          </p>
        </div>
        <span className={`ln-badge ${connected ? 'ln-badge-ok' : 'ln-badge-warn'}`}>
          {connected ? (
            <>
              <CheckCircle size={14} /> Extensão conectada
            </>
          ) : (
            <>
              <AlertCircle size={14} /> Extensão desconectada
            </>
          )}
        </span>
      </div>

      <div className="ln-stats">
        <div className="ln-stat">
          <strong>{status?.conversations ?? 0}</strong>
          <span>Conversas</span>
        </div>
        <div className="ln-stat">
          <strong>{status?.new_leads ?? 0}</strong>
          <span>Novos leads</span>
        </div>
        <div className="ln-stat">
          <strong>{status?.actions?.pending_approval ?? 0}</strong>
          <span>Aguardando aprovação</span>
        </div>
        <div className="ln-stat">
          <strong>{status?.actions?.queued ?? 0}</strong>
          <span>Na fila</span>
        </div>
        <div className="ln-stat">
          <strong>
            {(status?.actions?.failed ?? 0) + (status?.actions?.blocked ?? 0)}
          </strong>
          <span>Falhas/bloqueios</span>
        </div>
      </div>

      {notice && (
        <div className="ln-alert ln-alert-ok" role="status">
          <CheckCircle size={15} /> {notice}
        </div>
      )}
      {error && (
        <div className="ln-alert ln-alert-error" role="alert">
          <AlertCircle size={15} /> {error}
        </div>
      )}

      <div className="ln-tabs" role="tablist" aria-label="LinkedIn">
        {(
          [
            ['conversations', 'Conversas'],
            ['actions', 'Fila de ações'],
            ['new-leads', 'Novos leads'],
            ['discoveries', 'Perfis da busca'],
            ['settings', 'Configuração'],
          ] as [Tab, string][]
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={`ln-tab${tab === key ? ' active' : ''}`}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === 'conversations' && (
        <div className="ln-conversations">
          <div className="ln-card ln-conversation-list">
            <div className="ln-card-title">
              <MessageSquare size={17} /> Conversas sincronizadas
            </div>
            {conversationsQuery.isLoading && <p className="ln-muted">Carregando...</p>}
            {!conversationsQuery.isLoading &&
              (conversationsQuery.data || []).length === 0 && (
                <p className="ln-muted">
                  Nenhuma conversa sincronizada. Instale a extensão, conecte o token e use
                  “Sincronizar conversas” no popup.
                </p>
              )}
            {(conversationsQuery.data || []).map((conversation) => (
              <button
                key={conversation.id}
                type="button"
                className={`ln-conversation-item${
                  selectedId === conversation.id ? ' selected' : ''
                }`}
                onClick={() => setSelectedId(conversation.id)}
              >
                <div className="ln-conversation-head">
                  <strong>{conversation.participant_name || 'Sem nome'}</strong>
                  <span
                    className={`ln-badge ${
                      conversation.is_network ? 'ln-badge-ok' : 'ln-badge-warn'
                    }`}
                  >
                    {degreeLabel(conversation.connection_degree)}
                  </span>
                </div>
                <p className="ln-preview">
                  {conversation.last_message_preview || 'Sem mensagens sincronizadas.'}
                </p>
                <span className="ln-meta">
                  {conversation.lead_name
                    ? `Lead: ${conversation.lead_name}`
                    : 'Sem lead vinculado'}
                  {conversation.last_message_at
                    ? ` · ${formatDateTime(conversation.last_message_at)}`
                    : ''}
                </span>
              </button>
            ))}
          </div>

          <div className="ln-card ln-conversation-detail">
            {!selected && (
              <p className="ln-muted">
                Selecione uma conversa para ver as mensagens e responder.
              </p>
            )}
            {selected && (
              <>
                <div className="ln-detail-head">
                  <div>
                    <h2>{selected.participant_name || 'Sem nome'}</h2>
                    <p className="ln-muted">
                      {degreeLabel(selected.connection_degree)}
                      {selected.lead_name ? ` · Lead: ${selected.lead_name}` : ''}
                      {selected.lead_stage ? ` · Etapa: ${selected.lead_stage}` : ''}
                    </p>
                  </div>
                  <div className="ln-detail-actions">
                    {selected.participant_linkedin_url && (
                      <a
                        href={selected.participant_linkedin_url}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Abrir perfil
                      </a>
                    )}
                    {selected.lead_id && (
                      <button
                        type="button"
                        className="ln-btn"
                        onClick={() => verifyLead(selected.lead_id as string)}
                        disabled={actionMutation.isPending}
                      >
                        <RefreshCw size={14} /> Verificar conexão
                      </button>
                    )}
                    {!selected.lead_id && (
                      <button
                        type="button"
                        className="ln-btn ln-btn-primary"
                        onClick={() => importConversationMutation.mutate(selected.id)}
                        disabled={importConversationMutation.isPending}
                      >
                        <UserPlus size={14} /> Criar lead
                      </button>
                    )}
                  </div>
                </div>

                {!selected.is_network && (
                  <div className="ln-alert ln-alert-warn">
                    <AlertCircle size={15} /> Envio bloqueado: o participante não está
                    confirmado como conexão de 1º grau. Use “Verificar conexão”.
                  </div>
                )}

                <div className="ln-messages">
                  {(selected.messages || []).map((message, index) => (
                    <div
                      key={message.id || `${index}-${message.external_id || message.text}`}
                      className={`ln-message ${
                        message.direction === 'outbound' ? 'outbound' : 'inbound'
                      }`}
                    >
                      <div className="ln-message-meta">
                        {message.sender_name || (message.direction === 'outbound' ? 'Você' : '')}
                        {message.sent_at ? ` · ${formatDateTime(message.sent_at)}` : ''}
                      </div>
                      <div className="ln-message-text">{message.text}</div>
                    </div>
                  ))}
                  {(selected.messages || []).length === 0 && (
                    <p className="ln-muted">Nenhuma mensagem sincronizada nesta conversa.</p>
                  )}
                </div>

                {selected.is_network ? (
                  selected.lead_id ? (
                    <div className="ln-composer">
                      <textarea
                        value={messageText}
                        onChange={(event) => setMessageText(event.target.value)}
                        placeholder="Escreva a mensagem para enviar pelo LinkedIn..."
                        rows={3}
                        maxLength={3000}
                      />
                      <div className="ln-composer-footer">
                        <span className="ln-muted">{messageText.length}/3000</span>
                        <button
                          type="button"
                          className="ln-btn ln-btn-primary"
                          onClick={sendMessage}
                          disabled={actionMutation.isPending || !messageText.trim()}
                        >
                          <Send size={14} />{' '}
                          {settingsQuery.data?.auto_send
                            ? 'Enviar mensagem'
                            : 'Enviar para aprovação'}
                        </button>
                      </div>
                      <p className="ln-hint">
                        A extensão abre a conversa no seu LinkedIn logado e envia em nome de você.
                        Mantenha o navegador aberto.
                      </p>
                    </div>
                  ) : (
                    <p className="ln-muted">
                      Crie o lead para liberar o envio de mensagens nesta conversa.
                    </p>
                  )
                ) : null}
              </>
            )}
          </div>
        </div>
      )}

      {tab === 'actions' && (
        <div className="ln-card">
          <div className="ln-card-title">Fila de ações</div>
          {!connected && (
            <div className="ln-alert ln-alert-warn">
              <AlertCircle size={15} /> A extensão está desconectada. As ações ficam na fila
              até uma extensão conectada processá-las.
            </div>
          )}
          <div className="ln-table-wrap">
            <table className="ln-table">
              <thead>
                <tr>
                  <th>Tipo</th>
                  <th>Conteúdo</th>
                  <th>Status</th>
                  <th>Criada</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {(actionsQuery.data || []).map((action) => (
                  <tr key={action.id}>
                    <td>{ACTION_TYPE_LABELS[action.action_type] || action.action_type}</td>
                    <td className="ln-action-content">{actionSummary(action)}</td>
                    <td>
                      <span className={`ln-badge ln-badge-status-${action.status}`}>
                        {ACTION_STATUS_LABELS[action.status] || action.status}
                      </span>
                      {action.guard_reason && (
                        <div className="ln-error-text">{action.guard_reason}</div>
                      )}
                    </td>
                    <td>{formatDateTime(action.created_at)}</td>
                    <td>
                      <div className="ln-row-actions">
                        {action.status === 'pending_approval' && (
                          <button
                            type="button"
                            className="ln-btn ln-btn-primary"
                            onClick={() => approveMutation.mutate(action.id)}
                            disabled={approveMutation.isPending}
                          >
                            Aprovar
                          </button>
                        )}
                        {(action.status === 'pending_approval' ||
                          action.status === 'queued') && (
                          <button
                            type="button"
                            className="ln-btn"
                            onClick={() => cancelMutation.mutate(action.id)}
                            disabled={cancelMutation.isPending}
                          >
                            Cancelar
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!actionsQuery.isLoading && (actionsQuery.data || []).length === 0 && (
            <p className="ln-muted">Nenhuma ação criada ainda.</p>
          )}
        </div>
      )}

      {tab === 'new-leads' && (
        <div className="ln-card">
          <div className="ln-card-title">Novos leads — convites aceitos</div>
          <p className="ln-hint">
            Leads convidados pelo uPlay Leads (tag “convite-enviado”) que depois aceitaram o
            convite e passaram a 1º grau (tag “conexao-aceita” ou grau 1º detectado pela
            verificação de perfil, sincronização de conversas ou captura de dados de contato).
          </p>
          <div className="ln-table-wrap">
            <table className="ln-table">
              <thead>
                <tr>
                  <th>Lead</th>
                  <th>Cargo/empresa</th>
                  <th>Etapa</th>
                  <th>Conexão</th>
                  <th>Atualizado</th>
                </tr>
              </thead>
              <tbody>
                {(newLeadsQuery.data || []).map((lead: LinkedInNewLead) => (
                  <tr key={lead.id}>
                    <td>
                      {lead.linkedin_url ? (
                        <a
                          href={lead.linkedin_url}
                          target="_blank"
                          rel="noreferrer"
                          className="ln-link"
                        >
                          {lead.name}
                        </a>
                      ) : (
                        lead.name
                      )}
                    </td>
                    <td>
                      {lead.title || '—'}
                      {lead.company ? ` · ${lead.company}` : ''}
                      {lead.city ? ` · ${lead.city}` : ''}
                    </td>
                    <td>
                      <span className="ln-badge ln-badge-ok">
                        {STAGE_LABELS[lead.stage || ''] || lead.stage || '—'}
                      </span>
                    </td>
                    <td>
                      {degreeLabel(lead.connection_degree)}
                      {lead.connected_at ? ` · ${lead.connected_at}` : ''}
                    </td>
                    <td>{formatDateTime(lead.updated_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!newLeadsQuery.isLoading && (newLeadsQuery.data || []).length === 0 && (
            <p className="ln-muted">
              Nenhum lead convidado pelo CRM aceitou o convite ainda. Envie convites pela aba
              “Perfis da busca” e use “Verificar conexão” ou sincronize as conversas para
              detectar o aceite. Conexões antigas/importadas que só têm a tag
              “conexao-aceita” não entram aqui.
            </p>
          )}
        </div>
      )}

      {tab === 'discoveries' && (
        <div className="ln-card">
          <div className="ln-card-title">Perfis descobertos na busca do LinkedIn</div>
          <p className="ln-hint">
            Esta aba é para prospectar novas pessoas: no LinkedIn, abra a busca de pessoas
            (linkedin.com/search/results/people), deixe essa aba ativa e use “Capturar perfis
            da busca” no popup. Depois importe ou convide os perfis abaixo. Convites são
            enviados pelo seu navegador logado.
          </p>
          <div className="ln-table-wrap">
            <table className="ln-table">
              <thead>
                <tr>
                  <th>Perfil</th>
                  <th>Cargo/empresa</th>
                  <th>Conexão</th>
                  <th>Local</th>
                  <th>Ações</th>
                </tr>
              </thead>
              <tbody>
                {(discoveriesQuery.data || []).map((candidate) => (
                  <tr key={candidate.id}>
                    <td>
                      <a
                        href={candidate.linkedin_url}
                        target="_blank"
                        rel="noreferrer"
                        className="ln-link"
                      >
                        {candidate.name}
                      </a>
                    </td>
                    <td>
                      {candidate.headline || '—'}
                      {candidate.company ? ` · ${candidate.company}` : ''}
                    </td>
                    <td>
                      <span
                        className={`ln-badge ${
                          candidate.is_network ? 'ln-badge-ok' : 'ln-badge-warn'
                        }`}
                      >
                        {degreeLabel(candidate.connection_degree)}
                      </span>
                    </td>
                    <td>{candidate.location || '—'}</td>
                    <td>
                      <div className="ln-row-actions">
                        <button
                          type="button"
                          className="ln-btn"
                          onClick={() => importDiscoveryMutation.mutate(candidate.id)}
                          disabled={importDiscoveryMutation.isPending}
                        >
                          Importar
                        </button>
                        <button
                          type="button"
                          className="ln-btn ln-btn-primary"
                          onClick={() => handleInvite(candidate)}
                          disabled={inviteDiscoveryMutation.isPending}
                        >
                          Convidar
                        </button>
                        <button
                          type="button"
                          className="ln-btn"
                          onClick={() => dismissDiscoveryMutation.mutate(candidate.id)}
                          disabled={dismissDiscoveryMutation.isPending}
                        >
                          Dispensar
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!discoveriesQuery.isLoading && (discoveriesQuery.data || []).length === 0 && (
            <p className="ln-muted">Nenhum perfil novo aguardando revisão.</p>
          )}
        </div>
      )}

      {tab === 'settings' && (
        <div className="ln-settings">
          <form className="ln-card" onSubmit={handleSaveSettings}>
            <div className="ln-card-title">Configuração da integração</div>
            <div className="ln-checks">
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(form.enabled)}
                  onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
                />
                Integração ativa (pausar bloqueia a fila)
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(form.auto_send)}
                  onChange={(event) => setForm({ ...form, auto_send: event.target.checked })}
                />
                Enviar automaticamente sem aprovação
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(form.auto_qualify_on_reply)}
                  onChange={(event) =>
                    setForm({ ...form, auto_qualify_on_reply: event.target.checked })
                  }
                />
                Mover para “Qualificado” quando o lead responder
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(form.auto_create_leads)}
                  onChange={(event) =>
                    setForm({ ...form, auto_create_leads: event.target.checked })
                  }
                />
                Criar lead ao sincronizar conversas de 1º grau
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={Boolean(form.only_network)}
                  onChange={(event) => setForm({ ...form, only_network: event.target.checked })}
                />
                Mostrar somente conversas de 1º grau
              </label>
            </div>
            <div className="ln-form-grid">
              <label>
                Limite diário de mensagens
                <input
                  type="number"
                  min={1}
                  max={200}
                  value={form.daily_message_limit ?? 20}
                  onChange={(event) =>
                    setForm({ ...form, daily_message_limit: Number(event.target.value) })
                  }
                />
              </label>
              <label>
                Limite diário de convites
                <input
                  type="number"
                  min={1}
                  max={100}
                  value={form.daily_invite_limit ?? 10}
                  onChange={(event) =>
                    setForm({ ...form, daily_invite_limit: Number(event.target.value) })
                  }
                />
              </label>
              <label>
                Intervalo mínimo entre ações (segundos)
                <input
                  type="number"
                  min={0}
                  max={3600}
                  value={form.min_interval_seconds ?? 180}
                  onChange={(event) =>
                    setForm({ ...form, min_interval_seconds: Number(event.target.value) })
                  }
                />
              </label>
            </div>
            <div className="ln-row-actions">
              <button
                type="submit"
                className="ln-btn ln-btn-primary"
                disabled={settingsMutation.isPending}
              >
                Salvar configurações
              </button>
            </div>
            <p className="ln-hint">
              Último contato da extensão: {formatDateTime(settingsQuery.data?.last_seen_at)}
              {settingsQuery.data?.extension_version
                ? ` · versão ${settingsQuery.data.extension_version}`
                : ''}
            </p>
          </form>

          <div className="ln-card">
            <div className="ln-card-title">Token da extensão</div>
            <p className="ln-hint">
              Gere um token individual com permissões LinkedIn. Copie-o e cole no popup da
              extensão. O token não será exibido novamente.
            </p>
            <button
              type="button"
              className="ln-btn ln-btn-primary"
              onClick={() => tokenMutation.mutate()}
              disabled={tokenMutation.isPending}
            >
              Gerar token da extensão
            </button>
            {generatedToken && (
              <div className="ln-token-box">
                <code>{generatedToken}</code>
                <button type="button" className="ln-btn" onClick={() => void handleCopyToken()}>
                  <Copy size={14} /> {copied ? 'Copiado!' : 'Copiar'}
                </button>
              </div>
            )}
          </div>

          <div className="ln-card">
            <div className="ln-card-title">Instalação da extensão</div>
            <ol className="ln-steps">
              <li>
                Abra <code>chrome://extensions</code> no Chrome/Edge, ative o modo
                desenvolvedor e clique em “Carregar sem compactação”.
              </li>
              <li>
                Selecione a pasta <code>apps/extension</code> do repositório uPlay Leads.
              </li>
              <li>
                Abra o popup da extensão, informe a URL deste uPlay Leads e cole o token gerado
                acima.
              </li>
              <li>
                No LinkedIn, abra Mensagens e use “Sincronizar conversas”. Para prospectar
                novos perfis, abra a busca de pessoas do LinkedIn
                (linkedin.com/search/results/people) na aba ativa e use “Capturar perfis da
                busca” no popup.
              </li>
            </ol>
            <p className="ln-hint">
              A extensão só executa ações aprovadas/na fila e bloqueia mensagens para perfis que
              não estejam confirmados como conexões de 1º grau. Respeite os limites e os termos
              do LinkedIn.
            </p>
          </div>
        </div>
      )}

      {statusQuery.isError && (
        <p className="ln-muted">Não foi possível carregar o status do LinkedIn.</p>
      )}
    </div>
  )
}
