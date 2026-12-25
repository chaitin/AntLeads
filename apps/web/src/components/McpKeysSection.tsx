import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, CheckCircle, Copy, Trash2 } from 'lucide-react'
import { mcpApi, type McpApiKeyItem } from '../services/api'
import '../data-transfer.css'

const TEXT = {
  title: 'Chaves de API do MCP',
  description:
    'Gere chaves Bearer individuais para conectar Claude, Gemini ou outros clientes MCP ao seu uPlay Leads.',
  endpointLabel: 'Endpoint MCP',
  endpoint: 'https://lead.uplay.com.br/mcp',
  keysNotice:
    'Por segurança, o token completo é exibido apenas uma vez na criação ou rotação. Guarde-o em local seguro.',
  newKeyTitle: 'Gerar nova chave',
  nameLabel: 'Nome da chave',
  namePlaceholder: 'Ex.: Claude Desktop, Agente comercial',
  expiryLabel: 'Validade',
  expiry30: '30 dias',
  expiry90: '90 dias',
  expiry365: '1 ano',
  expiryNever: 'Sem expiração',
  rateLabel: 'Limite de requisições por minuto',
  scopeLabel: 'Permissões',
  scopeReadWrite: 'Leitura e escrita de leads',
  scopeRead: 'Somente leitura de leads',
  scopeLinkedin: 'Integração LinkedIn (extensão do navegador)',
  createButton: 'Gerar chave',
  creating: 'Gerando...',
  listTitle: 'Chaves existentes',
  loading: 'Carregando...',
  empty: 'Nenhuma chave gerada ainda.',
  colName: 'Nome',
  colPrefix: 'Prefixo',
  colRate: 'Limite/min',
  colCreated: 'Criada em',
  colExpires: 'Expira em',
  colLastUsed: 'Último uso',
  colStatus: 'Status',
  colActions: 'Ações',
  statusActive: 'Ativa',
  statusExpired: 'Expirada',
  statusRevoked: 'Revogada',
  rotate: 'Rotacionar',
  revoke: 'Revogar',
  delete: 'Excluir',
  never: 'Nunca',
  neverUsed: 'Nunca usada',
  tokenTitle: 'Token gerado',
  tokenWarning:
    'Copie e guarde este token agora. Ele não será exibido novamente. Use no header Authorization: Bearer <token>.',
  copy: 'Copiar token',
  copied: 'Token copiado para a área de transferência.',
  closeToken: 'Fechar',
  nameRequired: 'Informe um nome para a chave.',
  createError: 'Não foi possível gerar a chave. Tente novamente.',
  rotateError: 'Não foi possível rotacionar a chave. Tente novamente.',
  revokeError: 'Não foi possível revogar a chave. Tente novamente.',
  deleteError: 'Não foi possível excluir a chave. Tente novamente.',
  rotateConfirm: 'Rotacionar a chave "{{name}}"? O token atual deixará de funcionar.',
  revokeConfirm: 'Revogar a chave "{{name}}"? Usos deste token deixarão de funcionar.',
  deleteConfirm: 'Excluir permanentemente a chave "{{name}}"? Esta ação não pode ser desfeita.',
  rotatedMessage: 'Nova chave gerada. O token anterior foi invalidado.',
  revokedMessage: 'Chave revogada.',
  deletedMessage: 'Chave excluída.',
  usageTitle: 'Como conectar no Claude Code',
  usageCommand:
    'claude mcp add --transport http antleads https://lead.uplay.com.br/mcp --header "Authorization: Bearer SEU_TOKEN"',
  usageHint: 'Substitua SEU_TOKEN pelo token gerado acima. Para Gemini CLI use httpUrl e o header Authorization.',
} as const

function formatDateTime(value: string | null): string {
  if (!value) return TEXT.never
  const date = new Date(value.endsWith('Z') ? value : `${value}Z`)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('pt-BR')
}

function statusLabel(status: McpApiKeyItem['status']): string {
  if (status === 'active') return TEXT.statusActive
  if (status === 'expired') return TEXT.statusExpired
  return TEXT.statusRevoked
}

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (!item || typeof item !== 'object') return ''
        const entry = item as { loc?: unknown[]; msg?: string }
        const field = Array.isArray(entry.loc) && entry.loc.length > 1 ? ` (${entry.loc.slice(1).join('.')})` : ''
        return `${entry.msg ?? 'Valor inválido'}${field}`
      })
      .filter(Boolean)
    if (messages.length) return messages.join('; ')
  }
  return fallback
}

export default function McpKeysSection() {
  const queryClient = useQueryClient()
  const [name, setName] = useState('')
  const [expiresInDays, setExpiresInDays] = useState('90')
  const [rateLimit, setRateLimit] = useState('60')
  const [scopeMode, setScopeMode] = useState('read_write')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [generatedToken, setGeneratedToken] = useState('')
  const [copied, setCopied] = useState(false)

  const { data: keys = [], isLoading } = useQuery<McpApiKeyItem[]>({
    queryKey: ['mcp-keys'],
    queryFn: mcpApi.listKeys,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['mcp-keys'] })

  const createMutation = useMutation({
    mutationFn: () =>
      mcpApi.createKey({
        name,
        expires_in_days:
          expiresInDays && expiresInDays !== '0' ? Number(expiresInDays) : null,
        rate_limit_per_minute: Math.max(1, Number(rateLimit) || 60),
        scopes:
          scopeMode === 'read'
            ? ['leads:read']
            : scopeMode === 'linkedin'
              ? ['linkedin:read', 'linkedin:write']
              : ['leads:read', 'leads:write'],
      }),
    onSuccess: (data) => {
      setGeneratedToken(data.token)
      setCopied(false)
      setError('')
      setMessage('')
      setName('')
      invalidate()
    },
    onError: (err) => setError(errorDetail(err, TEXT.createError)),
  })

  const rotateMutation = useMutation({
    mutationFn: (id: string) => mcpApi.rotateKey(id),
    onSuccess: (data) => {
      setGeneratedToken(data.token)
      setCopied(false)
      setError('')
      setMessage(TEXT.rotatedMessage)
      invalidate()
    },
    onError: (err) => setError(errorDetail(err, TEXT.rotateError)),
  })

  const revokeMutation = useMutation({
    mutationFn: (id: string) => mcpApi.revokeKey(id),
    onSuccess: () => {
      setError('')
      setMessage(TEXT.revokedMessage)
      invalidate()
    },
    onError: (err) => setError(errorDetail(err, TEXT.revokeError)),
  })

  const deleteMutation = useMutation({
    mutationFn: (id: string) => mcpApi.deleteKey(id),
    onSuccess: () => {
      setError('')
      setMessage(TEXT.deletedMessage)
      invalidate()
    },
    onError: (err) => setError(errorDetail(err, TEXT.deleteError)),
  })

  const handleCreate = (event: React.FormEvent) => {
    event.preventDefault()
    setError('')
    setMessage('')
    if (!name.trim()) {
      setError(TEXT.nameRequired)
      return
    }
    createMutation.mutate()
  }

  const handleCopy = async () => {
    if (!generatedToken) return
    try {
      await navigator.clipboard.writeText(generatedToken)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }

  const handleRotate = (key: McpApiKeyItem) => {
    if (window.confirm(TEXT.rotateConfirm.replace('{{name}}', key.name))) {
      rotateMutation.mutate(key.id)
    }
  }

  const handleRevoke = (key: McpApiKeyItem) => {
    if (window.confirm(TEXT.revokeConfirm.replace('{{name}}', key.name))) {
      revokeMutation.mutate(key.id)
    }
  }

  const handleDelete = (key: McpApiKeyItem) => {
    if (window.confirm(TEXT.deleteConfirm.replace('{{name}}', key.name))) {
      deleteMutation.mutate(key.id)
    }
  }

  return (
    <section className="ld-section ld-embedded mcp-keys" aria-labelledby="mcp-keys-title">
      <div className="ld-card">
        <h3 id="mcp-keys-title">{TEXT.title}</h3>
        <p className="ld-muted">{TEXT.description}</p>
        <div className="ld-form-row">
          <label htmlFor="mcp-endpoint">{TEXT.endpointLabel}</label>
          <code id="mcp-endpoint" className="mcp-code">
            {TEXT.endpoint}
          </code>
        </div>
        <div className="ld-alert ld-alert-info" role="note">
          {TEXT.keysNotice}
        </div>

        {message && (
          <div className="ld-alert ld-alert-success" role="status" aria-live="polite">
            <CheckCircle size={14} style={{ verticalAlign: '-2px', marginRight: '6px' }} />
            {message}
          </div>
        )}
        {error && (
          <div className="ld-alert ld-alert-error" role="alert">
            <AlertCircle size={14} style={{ verticalAlign: '-2px', marginRight: '6px' }} />
            {error}
          </div>
        )}

        {generatedToken && (
          <div className="ld-alert ld-alert-warning mcp-token-box" role="status" aria-live="polite">
            <strong>{TEXT.tokenTitle}</strong>
            <p className="ld-hint">{TEXT.tokenWarning}</p>
            <code className="mcp-token">{generatedToken}</code>
            <div className="ld-actions">
              <button type="button" className="ld-btn" onClick={() => void handleCopy()}>
                <Copy size={14} style={{ verticalAlign: '-2px', marginRight: '6px' }} />
                {copied ? TEXT.copied : TEXT.copy}
              </button>
              <button
                type="button"
                className="ld-btn"
                onClick={() => {
                  setGeneratedToken('')
                  setCopied(false)
                }}
              >
                {TEXT.closeToken}
              </button>
            </div>
          </div>
        )}

        <form onSubmit={handleCreate} className="mcp-key-form">
          <h4>{TEXT.newKeyTitle}</h4>
          <div className="ld-form-row">
            <label htmlFor="mcp-key-name">{TEXT.nameLabel}</label>
            <input
              id="mcp-key-name"
              type="text"
              value={name}
              placeholder={TEXT.namePlaceholder}
              onChange={(event) => setName(event.target.value)}
            />
          </div>
          <div className="mcp-key-form-grid">
            <div className="ld-form-row">
              <label htmlFor="mcp-key-expiry">{TEXT.expiryLabel}</label>
              <select
                id="mcp-key-expiry"
                value={expiresInDays}
                onChange={(event) => setExpiresInDays(event.target.value)}
              >
                <option value="30">{TEXT.expiry30}</option>
                <option value="90">{TEXT.expiry90}</option>
                <option value="365">{TEXT.expiry365}</option>
                <option value="0">{TEXT.expiryNever}</option>
              </select>
            </div>
            <div className="ld-form-row">
              <label htmlFor="mcp-key-rate">{TEXT.rateLabel}</label>
              <input
                id="mcp-key-rate"
                type="number"
                min={1}
                max={1000}
                value={rateLimit}
                onChange={(event) => setRateLimit(event.target.value)}
              />
            </div>
            <div className="ld-form-row">
              <label htmlFor="mcp-key-scope">{TEXT.scopeLabel}</label>
              <select
                id="mcp-key-scope"
                value={scopeMode}
                onChange={(event) => setScopeMode(event.target.value)}
              >
                <option value="read_write">{TEXT.scopeReadWrite}</option>
                <option value="read">{TEXT.scopeRead}</option>
                <option value="linkedin">{TEXT.scopeLinkedin}</option>
              </select>
            </div>
          </div>
          <div className="ld-actions">
            <button type="submit" className="ld-btn ld-btn-primary" disabled={createMutation.isPending}>
              {createMutation.isPending ? TEXT.creating : TEXT.createButton}
            </button>
          </div>
        </form>
      </div>

      <div className="ld-card" style={{ marginTop: '16px' }}>
        <h3>{TEXT.listTitle}</h3>
        {isLoading ? (
          <p className="ld-muted">{TEXT.loading}</p>
        ) : keys.length === 0 ? (
          <p className="ld-muted">{TEXT.empty}</p>
        ) : (
          <div className="ld-table-wrap" tabIndex={0} aria-label={TEXT.listTitle}>
            <table className="ld-table">
              <thead>
                <tr>
                  <th>{TEXT.colName}</th>
                  <th>{TEXT.colPrefix}</th>
                  <th>{TEXT.colRate}</th>
                  <th>{TEXT.colCreated}</th>
                  <th>{TEXT.colExpires}</th>
                  <th>{TEXT.colLastUsed}</th>
                  <th>{TEXT.colStatus}</th>
                  <th>{TEXT.colActions}</th>
                </tr>
              </thead>
              <tbody>
                {keys.map((key) => (
                  <tr key={key.id}>
                    <td>{key.name}</td>
                    <td>
                      <code>{key.prefix}…</code>
                    </td>
                    <td>{key.rate_limit_per_minute}</td>
                    <td>{formatDateTime(key.created_at)}</td>
                    <td>{key.expires_at ? formatDateTime(key.expires_at) : TEXT.never}</td>
                    <td>{key.last_used_at ? formatDateTime(key.last_used_at) : TEXT.neverUsed}</td>
                    <td>
                      <span
                        className={`ld-badge ${
                          key.status === 'active'
                            ? 'ld-badge-create'
                            : key.status === 'expired'
                              ? 'ld-badge-error'
                              : 'ld-badge-ignore'
                        }`}
                      >
                        {statusLabel(key.status)}
                      </span>
                    </td>
                    <td>
                      <div className="mcp-key-actions">
                        <button
                          type="button"
                          className="ld-btn"
                          onClick={() => handleRotate(key)}
                          disabled={key.status === 'revoked' || rotateMutation.isPending}
                        >
                          {TEXT.rotate}
                        </button>
                        <button
                          type="button"
                          className="ld-btn"
                          onClick={() => handleRevoke(key)}
                          disabled={key.status === 'revoked' || revokeMutation.isPending}
                        >
                          {TEXT.revoke}
                        </button>
                        <button
                          type="button"
                          className="ld-btn mcp-key-delete"
                          onClick={() => handleDelete(key)}
                          disabled={deleteMutation.isPending}
                          aria-label={`${TEXT.delete} ${key.name}`}
                        >
                          <Trash2 size={14} style={{ verticalAlign: '-2px', marginRight: '4px' }} />
                          {TEXT.delete}
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="ld-card" style={{ marginTop: '16px' }}>
        <h3>{TEXT.usageTitle}</h3>
        <pre className="mcp-code-block">
          <code>{TEXT.usageCommand}</code>
        </pre>
        <p className="ld-hint">{TEXT.usageHint}</p>
      </div>
    </section>
  )
}
