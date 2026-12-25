import { useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { dataApi, type ExportFiltersPayload } from '../services/api'
import '../data-transfer.css'

const TEXT = {
  title: 'Dados',
  subtitle: 'Exporte ou importe leads em CSV ou JSON.',
  adminOnly:
    'Acesso restrito a administradores. Você não tem permissão para exportar ou importar leads.',
  exportTitle: 'Exportar',
  exportDescription: 'Escolha o formato, o escopo e os campos que serão incluídos no arquivo.',
  formatLabel: 'Formato',
  formatCsv: 'CSV',
  formatJson: 'JSON',
  scopeLabel: 'Escopo',
  scopeAll: 'Todos os leads',
  scopeFiltered: 'Leads filtrados na tela de leads',
  noActiveFilters:
    'Nenhum filtro ativo na tela de leads; todos os leads serão considerados neste escopo.',
  willExport: 'Serão exportados {{count}} leads',
  willExportOne: 'Será exportado 1 lead',
  fieldsLabel: 'Campos',
  fieldEmail: 'E-mail',
  fieldPhone: 'Telefone',
  fieldInteractions: 'Interações',
  interactionsHint:
    'Interações não entram no CSV porque não cabem em uma célula. Escolha JSON para incluí-las.',
  personalDataWarning:
    'Atenção: o arquivo contém dados pessoais e deve ser guardado com cuidado.',
  exportButton: 'Exportar {{format}}',
  exporting: 'Exportando...',
  exportError: 'Não foi possível exportar os leads. Tente novamente.',
  exportSuccess: 'Exportação iniciada. O download do arquivo começou.',
  noFields: 'Selecione ao menos um campo para exportar.',
  importTitle: 'Importar',
  importDescription:
    'Baixe o modelo, envie o arquivo, ajuste o mapeamento, revise a prévia e confirme a importação.',
  downloadTemplate: 'Baixar modelo CSV',
  step1: '1. Enviar arquivo',
  step2: '2. Mapeamento de colunas',
  step3: '3. Prévia e validação',
  step4: '4. Confirmação',
  uploadLabel: 'Arquivo para importar',
  uploadHint: 'Aceita .csv e .json, até 10 MB e no máximo 5.000 linhas.',
  chooseFile: 'Escolher arquivo',
  selectedFile: 'Arquivo selecionado: {{name}}',
  next: 'Continuar',
  back: 'Voltar',
  reviewPreview: 'Revisar prévia',
  mappingDescription:
    'Confira o mapeamento detectado automaticamente e ajuste cada campo se necessário.',
  jsonNoMapping: 'Arquivos JSON não precisam de mapeamento de colunas: os campos são lidos pelo nome.',
  fieldIgnore: 'Ignorar coluna',
  ignoredColumns: 'Colunas ignoradas: {{columns}}',
  allColumnsMapped: 'Todas as colunas do arquivo foram mapeadas.',
  previewDescription: 'Estas são as primeiras 20 linhas já convertidas para revisão.',
  summaryTotal: 'Linhas no arquivo',
  summaryCreate: 'Serão criados',
  summaryUpdate: 'Serão atualizados',
  summaryIgnore: 'Serão ignorados',
  summaryError: 'Com erro',
  duplicateLabel: 'Se houver lead duplicado nesta importação',
  duplicateIgnore: 'Ignorar a linha',
  duplicateUpdate: 'Atualizar os campos vazios do lead existente',
  duplicateOverwrite: 'Sobrescrever todos os campos com os valores do arquivo',
  previewTableEmpty: 'Nenhuma linha encontrada no arquivo.',
  colLine: 'Linha',
  colName: 'Nome',
  colEmail: 'E-mail',
  colCompany: 'Empresa',
  colStage: 'Etapa',
  colSource: 'Origem',
  colScore: 'Pontuação',
  colValue: 'Valor',
  colNextAction: 'Próxima ação',
  colOwner: 'Responsável',
  colStatus: 'Status',
  colMessages: 'Avisos e erros',
  statusCreate: 'Criar',
  statusUpdate: 'Atualizar',
  statusIgnore: 'Ignorar',
  statusError: 'Erro',
  noPreviewYet: 'Revisão necessária antes de continuar.',
  confirmTitle: 'Confirmar importação',
  confirmDescription:
    'Revise o resumo abaixo. Nenhum dado será importado até você clicar em Importar.',
  confirmFile: 'Arquivo',
  confirmMode: 'Duplicados',
  confirmImport: 'Importar',
  importing: 'Importando leads... aguarde.',
  importError:
    'Falha ao importar o arquivo. Nenhum dado foi gravado. Verifique a mensagem e tente novamente.',
  importDone: 'Importação concluída',
  resultCreated: 'Criados',
  resultUpdated: 'Atualizados',
  resultIgnored: 'Ignorados',
  resultErrors: 'Com erro',
  downloadReport: 'Baixar relatório de erros (CSV)',
  newImport: 'Nova importação',
  templateError: 'Não foi possível baixar o modelo. Tente novamente.',
  invalidFormat: 'Formato de arquivo não suportado. Envie um arquivo .csv ou .json.',
  tooLarge: 'O arquivo excede o limite de 10 MB. Divida o arquivo e tente novamente.',
  previewError: 'Não foi possível pré-visualizar o arquivo. Verifique o conteúdo e tente novamente.',
  commitSuccess: 'Importação concluída e registrada no log.',
  fields: 'Campos',
  statusLabel: 'Situação',
  line: 'Linha',
  valueLabel: 'Valor',
  stageLabel: 'Etapa',
  sourceLabel: 'Origem',
  ownerLabel: 'Responsável',
  dateLabel: 'Próxima ação',
} as const

const EXPORT_FIELD_OPTIONS: { key: string; label: string }[] = [
  { key: 'id', label: 'ID' },
  { key: 'name', label: 'Nome' },
  { key: 'title', label: 'Cargo' },
  { key: 'company', label: 'Empresa' },
  { key: 'sector', label: 'Setor' },
  { key: 'city', label: 'Cidade' },
  { key: 'email', label: TEXT.fieldEmail },
  { key: 'phone', label: TEXT.fieldPhone },
  { key: 'linkedin', label: 'LinkedIn' },
  { key: 'site', label: 'Site' },
  { key: 'aniversario', label: 'Aniversário' },
  { key: 'next_message', label: 'Próxima mensagem' },
  { key: 'next_touch_date', label: 'Próximo toque' },
  { key: 'decision_role', label: 'Papel na decisão' },
  { key: 'conexao_sem_mensagem', label: 'Conexão sem mensagem' },
  { key: 'source', label: TEXT.sourceLabel },
  { key: 'stage', label: TEXT.stageLabel },
  { key: 'score', label: 'Pontuação' },
  { key: 'value', label: TEXT.valueLabel },
  { key: 'next_action_date', label: TEXT.dateLabel },
  { key: 'owner', label: TEXT.ownerLabel },
  { key: 'tags', label: 'Tags' },
  { key: 'notes', label: 'Notas' },
  { key: 'created_at', label: 'Data de criação' },
  { key: 'interactions', label: TEXT.fieldInteractions },
]

const MAPPING_FIELDS: { key: string; label: string }[] = [
  { key: 'name', label: 'Nome' },
  { key: 'email', label: 'E-mail' },
  { key: 'phone', label: 'Telefone' },
  { key: 'title', label: 'Cargo' },
  { key: 'company', label: 'Empresa' },
  { key: 'sector', label: 'Setor' },
  { key: 'city', label: 'Cidade' },
  { key: 'linkedin', label: 'LinkedIn' },
  { key: 'site', label: 'Site' },
  { key: 'aniversario', label: 'Aniversário' },
  { key: 'next_message', label: 'Próxima mensagem' },
  { key: 'next_touch_date', label: 'Próximo toque' },
  { key: 'decision_role', label: 'Papel na decisão' },
  { key: 'conexao_sem_mensagem', label: 'Conexão sem mensagem' },
  { key: 'source', label: 'Origem' },
  { key: 'stage', label: 'Etapa' },
  { key: 'score', label: 'Pontuação' },
  { key: 'value', label: 'Valor' },
  { key: 'next_action_date', label: 'Próxima ação' },
  { key: 'owner', label: 'Responsável' },
  { key: 'tags', label: 'Tags' },
  { key: 'notes', label: 'Notas' },
  { key: 'created_at', label: 'Data de criação' },
]

const DUPLICATE_OPTIONS = [
  { value: 'ignore', label: TEXT.duplicateIgnore },
  { value: 'update_empty', label: TEXT.duplicateUpdate },
  { value: 'overwrite', label: TEXT.duplicateOverwrite },
] as const

interface PreviewRow {
  row_number: number
  name: string
  email: string
  company: string
  stage: string
  source: string
  score: number | string
  value: number
  next_action_date: string
  owner: string
  status: 'create' | 'update' | 'ignore' | 'error'
  errors: string[]
  warnings: string[]
}

interface ImportPreview {
  filename: string
  file_type: 'csv' | 'json'
  headers: string[] | null
  mapping: Record<string, string | null> | null
  unrecognized_columns: string[]
  ignored_columns: string[]
  preview: PreviewRow[]
  summary: { create: number; update: number; ignore: number; error: number; total: number }
  duplicate_mode: string
}

interface ImportResult {
  summary: { created: number; updated: number; ignored: number; errors: number }
  error_report: string | null
  error_report_filename: string | null
}

function formatCount(template: string, count: number): string {
  return template.replace('{{count}}', String(count))
}

function errorDetail(error: unknown, fallback: string): string {
  const detail = (error as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  return fallback
}

function readLeadsFilters(): ExportFiltersPayload | undefined {
  try {
    const raw = window.sessionStorage.getItem('antleads:leadsFilters')
    if (raw) {
      const parsed = JSON.parse(raw) as { search?: string; owner?: string }
      const filters: ExportFiltersPayload = {}
      if (parsed.search && parsed.search.trim()) filters.search = parsed.search.trim()
      if (parsed.owner && parsed.owner !== 'all') filters.owner = parsed.owner
      if (filters.search || filters.owner) return filters
    }
  } catch {
    // ignore storage errors
  }
  const params = new URLSearchParams(window.location.search)
  const filters: ExportFiltersPayload = {}
  if (params.get('search')) filters.search = params.get('search') ?? undefined
  if (params.get('owner')) filters.owner = params.get('owner') ?? undefined
  return filters.search || filters.owner ? filters : undefined
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function statusLabel(status: PreviewRow['status']): string {
  if (status === 'create') return TEXT.statusCreate
  if (status === 'update') return TEXT.statusUpdate
  if (status === 'ignore') return TEXT.statusIgnore
  return TEXT.statusError
}

export default function DataSection({
  isAdmin,
  showHeader = true,
  mode = 'both',
}: {
  isAdmin: boolean
  showHeader?: boolean
  mode?: 'both' | 'export' | 'import'
}) {
  return (
    <section
      className={`ld-section${showHeader ? '' : ' ld-embedded'}`}
      aria-labelledby={showHeader ? 'ld-data-title' : undefined}
    >
      {showHeader && (
        <div className="ld-section-header">
          <h2 id="ld-data-title">{TEXT.title}</h2>
          <p>{TEXT.subtitle}</p>
        </div>
      )}
      {!isAdmin && (
        <div className="ld-alert ld-alert-warning" role="alert">
          {TEXT.adminOnly}
        </div>
      )}
      <fieldset className="ld-fieldset" disabled={!isAdmin} aria-disabled={!isAdmin}>
        <div className={`ld-grid${mode === 'both' ? '' : ' ld-single'}`}>
          {mode !== 'import' && <ExportArea isAdmin={isAdmin} />}
          {mode !== 'export' && <ImportArea isAdmin={isAdmin} />}
        </div>
      </fieldset>
    </section>
  )
}

function ExportArea({ isAdmin }: { isAdmin: boolean }) {
  const [format, setFormat] = useState<'csv' | 'json'>('csv')
  const [scope, setScope] = useState<'all' | 'filtered'>('all')
  const [selectedFields, setSelectedFields] = useState<Set<string>>(
    () =>
      new Set(
        EXPORT_FIELD_OPTIONS.filter((field) => field.key !== 'email' && field.key !== 'phone').map(
          (field) => field.key
        )
      )
  )
  const [exporting, setExporting] = useState(false)
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  const filters = useMemo(
    () => (scope === 'filtered' ? readLeadsFilters() : undefined),
    [scope]
  )

  const { data: countData, isLoading: loadingCount } = useQuery<{ count: number }>({
    queryKey: ['data', 'export-preview', scope, filters],
    queryFn: () => dataApi.exportPreview(filters, scope),
    enabled: isAdmin,
    retry: false,
  })

  const count = countData?.count ?? 0
  const effectiveFields =
    format === 'csv'
      ? Array.from(selectedFields).filter((field) => field !== 'interactions')
      : Array.from(selectedFields)

  const toggleField = (key: string) => {
    setSelectedFields((current) => {
      const next = new Set(current)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  const handleExport = async () => {
    if (effectiveFields.length === 0) {
      setError(TEXT.noFields)
      return
    }
    setExporting(true)
    setError('')
    setMessage('')
    try {
      const result = await dataApi.exportLeads({
        format,
        scope,
        filters: scope === 'filtered' ? filters : undefined,
        fields: effectiveFields,
      })
      downloadBlob(result.blob, result.filename)
      setMessage(TEXT.exportSuccess)
    } catch (err) {
      setError(errorDetail(err, TEXT.exportError))
    } finally {
      setExporting(false)
    }
  }

  return (
    <div className="ld-card">
      <h3>{TEXT.exportTitle}</h3>
      <p className="ld-muted">{TEXT.exportDescription}</p>

      <div className="ld-form-row">
        <label htmlFor="ld-export-format">{TEXT.formatLabel}</label>
        <select
          id="ld-export-format"
          value={format}
          onChange={(event) => setFormat(event.target.value as 'csv' | 'json')}
        >
          <option value="csv">{TEXT.formatCsv}</option>
          <option value="json">{TEXT.formatJson}</option>
        </select>
      </div>

      <div className="ld-form-row">
        <label htmlFor="ld-export-scope">{TEXT.scopeLabel}</label>
        <select
          id="ld-export-scope"
          value={scope}
          onChange={(event) => setScope(event.target.value as 'all' | 'filtered')}
        >
          <option value="all">{TEXT.scopeAll}</option>
          <option value="filtered">{TEXT.scopeFiltered}</option>
        </select>
        {scope === 'filtered' && !filters && (
          <p className="ld-hint">{TEXT.noActiveFilters}</p>
        )}
      </div>

      <p className="ld-count" role="status" aria-live="polite">
        {loadingCount
          ? '...'
          : count === 1
            ? TEXT.willExportOne
            : formatCount(TEXT.willExport, count)}
      </p>

      <fieldset className="ld-checks">
        <legend>{TEXT.fieldsLabel}</legend>
        <div className="ld-check-grid">
          {EXPORT_FIELD_OPTIONS.map((field) => {
            const disabled = field.key === 'interactions' && format === 'csv'
            return (
              <label key={field.key} className="ld-check">
                <input
                  type="checkbox"
                  checked={disabled ? false : selectedFields.has(field.key)}
                  disabled={disabled}
                  onChange={() => toggleField(field.key)}
                />
                <span>{field.label}</span>
              </label>
            )
          })}
        </div>
      </fieldset>
      {format === 'csv' && <p className="ld-hint">{TEXT.interactionsHint}</p>}

      <div className="ld-alert ld-alert-warning" role="note">
        {TEXT.personalDataWarning}
      </div>

      {error && (
        <div className="ld-alert ld-alert-error" role="alert">
          {error}
        </div>
      )}
      {message && (
        <div className="ld-alert ld-alert-success" role="status" aria-live="polite">
          {message}
        </div>
      )}

      <div className="ld-actions">
        <button
          type="button"
          className="ld-btn ld-btn-primary"
          onClick={() => void handleExport()}
          disabled={exporting || effectiveFields.length === 0}
        >
          {exporting ? TEXT.exporting : TEXT.exportButton.replace('{{format}}', format.toUpperCase())}
        </button>
      </div>
    </div>
  )
}

function ImportArea({ isAdmin }: { isAdmin: boolean }) {
  const [step, setStep] = useState<1 | 2 | 3 | 4>(1)
  const [file, setFile] = useState<File | null>(null)
  const [fileError, setFileError] = useState('')
  const [busy, setBusy] = useState(false)
  const [preview, setPreview] = useState<ImportPreview | null>(null)
  const [mapping, setMapping] = useState<Record<string, string | null>>({})
  const [duplicateMode, setDuplicateMode] = useState('ignore')
  const [result, setResult] = useState<ImportResult | null>(null)
  const [importError, setImportError] = useState('')
  const fileInputRef = useRef<HTMLInputElement>(null)

  const isCsv = file ? file.name.toLowerCase().endsWith('.csv') : false
  const mappingPayload = isCsv ? mapping : null

  const resetImport = () => {
    setStep(1)
    setFile(null)
    setFileError('')
    setPreview(null)
    setMapping({})
    setDuplicateMode('ignore')
    setResult(null)
    setImportError('')
    setBusy(false)
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleTemplate = async () => {
    setFileError('')
    try {
      const template = await dataApi.template()
      downloadBlob(template.blob, template.filename)
    } catch (err) {
      setFileError(errorDetail(err, TEXT.templateError))
    }
  }

  const handleFileChange = (event: React.ChangeEvent<HTMLInputElement>) => {
    setFileError('')
    setPreview(null)
    setResult(null)
    setImportError('')
    const selected = event.target.files?.[0]
    if (!selected) {
      setFile(null)
      return
    }
    const lower = selected.name.toLowerCase()
    if (!lower.endsWith('.csv') && !lower.endsWith('.json')) {
      setFile(null)
      setFileError(TEXT.invalidFormat)
      return
    }
    if (selected.size > 10 * 1024 * 1024) {
      setFile(null)
      setFileError(TEXT.tooLarge)
      return
    }
    setFile(selected)
    setStep(1)
  }

  const loadPreview = async (nextMapping: Record<string, string | null> | null, mode = duplicateMode) => {
    if (!file) return null
    setBusy(true)
    setFileError('')
    setImportError('')
    try {
      const data = (await dataApi.importPreview(file, nextMapping, mode)) as ImportPreview
      setPreview(data)
      if (data.mapping) setMapping(data.mapping)
      return data
    } catch (err) {
      setFileError(errorDetail(err, TEXT.previewError))
      return null
    } finally {
      setBusy(false)
    }
  }

  const goFromStep1 = async () => {
    if (!file) return
    if (isCsv) {
      const data = await loadPreview(null)
      if (data) setStep(2)
    } else {
      const data = await loadPreview(null)
      if (data) setStep(2)
    }
  }

  const goFromStep2 = async () => {
    if (!file) return
    const data = await loadPreview(mappingPayload)
    if (data) setStep(3)
  }

  const handleDuplicateChange = async (mode: string) => {
    setDuplicateMode(mode)
    if (file) await loadPreview(mappingPayload, mode)
  }

  const handleCommit = async () => {
    if (!file) return
    setBusy(true)
    setImportError('')
    try {
      const data = (await dataApi.importCommit(file, mappingPayload, duplicateMode)) as ImportResult
      setResult(data)
    } catch (err) {
      setImportError(errorDetail(err, TEXT.importError))
    } finally {
      setBusy(false)
    }
  }

  const downloadErrorReport = () => {
    if (!result?.error_report) return
    const blob = new Blob([result.error_report], { type: 'text/csv;charset=utf-8' })
    downloadBlob(blob, result.error_report_filename ?? 'voxxone-leads-erros.csv')
  }

  const steps = [TEXT.step1, TEXT.step2, TEXT.step3, TEXT.step4]

  return (
    <div className="ld-card">
      <h3>{TEXT.importTitle}</h3>
      <p className="ld-muted">{TEXT.importDescription}</p>

      <div className="ld-import-top">
        <button
          type="button"
          className="ld-btn"
          onClick={() => void handleTemplate()}
          disabled={busy}
        >
          {TEXT.downloadTemplate}
        </button>
      </div>

      <ol className="ld-steps" aria-label="Etapas da importação">
        {steps.map((label, index) => {
          const number = (index + 1) as 1 | 2 | 3 | 4
          return (
            <li
              key={label}
              className={`ld-step${step === number ? ' current' : ''}${step > number ? ' done' : ''}`}
              aria-current={step === number ? 'step' : undefined}
            >
              {label}
            </li>
          )
        })}
      </ol>

      {fileError && (
        <div className="ld-alert ld-alert-error" role="alert">
          {fileError}
        </div>
      )}

      {step === 1 && (
        <div className="ld-step-panel">
          <label htmlFor="ld-import-file">{TEXT.uploadLabel}</label>
          <input
            id="ld-import-file"
            ref={fileInputRef}
            type="file"
            accept=".csv,.json,text/csv,application/json"
            onChange={handleFileChange}
            className="ld-file-input"
          />
          <p className="ld-hint">{TEXT.uploadHint}</p>
          {file && (
            <p className="ld-hint" role="status">
              {TEXT.selectedFile.replace('{{name}}', file.name)}
            </p>
          )}
          <div className="ld-actions">
            <button
              type="button"
              className="ld-btn ld-btn-primary"
              onClick={() => void goFromStep1()}
              disabled={!file || busy}
            >
              {busy ? '...' : TEXT.next}
            </button>
          </div>
        </div>
      )}

      {step === 2 && preview && (
        <div className="ld-step-panel">
          {isCsv && preview.headers ? (
            <>
              <p className="ld-muted">{TEXT.mappingDescription}</p>
              <div className="ld-mapping-grid">
                {MAPPING_FIELDS.map((field) => (
                  <div key={field.key} className="ld-form-row">
                    <label htmlFor={`ld-map-${field.key}`}>{field.label}</label>
                    <select
                      id={`ld-map-${field.key}`}
                      value={mapping[field.key] ?? ''}
                      onChange={(event) =>
                        setMapping((current) => ({
                          ...current,
                          [field.key]: event.target.value || null,
                        }))
                      }
                    >
                      <option value="">{TEXT.fieldIgnore}</option>
                      {preview.headers?.map((header) => (
                        <option key={header} value={header}>
                          {header}
                        </option>
                      ))}
                    </select>
                  </div>
                ))}
              </div>
              {preview.ignored_columns.length > 0 ? (
                <div className="ld-alert ld-alert-info" role="note">
                  {TEXT.ignoredColumns.replace(
                    '{{columns}}',
                    preview.ignored_columns.join(', ')
                  )}
                </div>
              ) : (
                <p className="ld-hint">{TEXT.allColumnsMapped}</p>
              )}
            </>
          ) : (
            <p className="ld-muted">{TEXT.jsonNoMapping}</p>
          )}
          <div className="ld-actions">
            <button type="button" className="ld-btn" onClick={() => setStep(1)} disabled={busy}>
              {TEXT.back}
            </button>
            <button
              type="button"
              className="ld-btn ld-btn-primary"
              onClick={() => void goFromStep2()}
              disabled={busy}
            >
              {busy ? '...' : TEXT.reviewPreview}
            </button>
          </div>
        </div>
      )}

      {step === 3 && preview && (
        <div className="ld-step-panel">
          <div className="ld-form-row">
            <label htmlFor="ld-duplicate-mode">{TEXT.duplicateLabel}</label>
            <select
              id="ld-duplicate-mode"
              value={duplicateMode}
              onChange={(event) => void handleDuplicateChange(event.target.value)}
              disabled={busy}
            >
              {DUPLICATE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          <div className="ld-summary-grid" role="status" aria-live="polite">
            <div className="ld-summary-item">
              <span>{TEXT.summaryTotal}</span>
              <strong>{preview.summary.total}</strong>
            </div>
            <div className="ld-summary-item">
              <span>{TEXT.summaryCreate}</span>
              <strong>{preview.summary.create}</strong>
            </div>
            <div className="ld-summary-item">
              <span>{TEXT.summaryUpdate}</span>
              <strong>{preview.summary.update}</strong>
            </div>
            <div className="ld-summary-item">
              <span>{TEXT.summaryIgnore}</span>
              <strong>{preview.summary.ignore}</strong>
            </div>
            <div className="ld-summary-item ld-summary-error">
              <span>{TEXT.summaryError}</span>
              <strong>{preview.summary.error}</strong>
            </div>
          </div>

          {preview.ignored_columns.length > 0 && (
            <div className="ld-alert ld-alert-info" role="note">
              {TEXT.ignoredColumns.replace('{{columns}}', preview.ignored_columns.join(', '))}
            </div>
          )}

          <p className="ld-muted">{TEXT.previewDescription}</p>
          <div className="ld-table-wrap" tabIndex={0} aria-label={TEXT.step3}>
            <table className="ld-table">
              <thead>
                <tr>
                  <th>{TEXT.colLine}</th>
                  <th>{TEXT.colName}</th>
                  <th>{TEXT.colEmail}</th>
                  <th>{TEXT.colCompany}</th>
                  <th>{TEXT.colStage}</th>
                  <th>{TEXT.colSource}</th>
                  <th>{TEXT.colScore}</th>
                  <th>{TEXT.colValue}</th>
                  <th>{TEXT.colNextAction}</th>
                  <th>{TEXT.colOwner}</th>
                  <th>{TEXT.colStatus}</th>
                  <th>{TEXT.colMessages}</th>
                </tr>
              </thead>
              <tbody>
                {preview.preview.length === 0 ? (
                  <tr>
                    <td colSpan={12} className="ld-empty-cell">
                      {TEXT.previewTableEmpty}
                    </td>
                  </tr>
                ) : (
                  preview.preview.map((row) => (
                    <tr key={row.row_number}>
                      <td>{row.row_number}</td>
                      <td>{row.name}</td>
                      <td>{row.email}</td>
                      <td>{row.company}</td>
                      <td>{row.stage}</td>
                      <td>{row.source}</td>
                      <td>{row.score}</td>
                      <td>{Number(row.value).toLocaleString('pt-BR', { minimumFractionDigits: 2 })}</td>
                      <td>{row.next_action_date}</td>
                      <td>{row.owner}</td>
                      <td>
                        <span className={`ld-badge ld-badge-${row.status}`}>
                          {statusLabel(row.status)}
                        </span>
                      </td>
                      <td className="ld-messages-cell">
                        {row.errors.map((message) => (
                          <div key={message} className="ld-message-error">
                            {message}
                          </div>
                        ))}
                        {row.warnings.map((message) => (
                          <div key={message} className="ld-message-warning">
                            {message}
                          </div>
                        ))}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
          <div className="ld-actions">
            <button type="button" className="ld-btn" onClick={() => setStep(2)} disabled={busy}>
              {TEXT.back}
            </button>
            <button
              type="button"
              className="ld-btn ld-btn-primary"
              onClick={() => setStep(4)}
              disabled={busy}
            >
              {TEXT.next}
            </button>
          </div>
        </div>
      )}

      {step === 4 && preview && (
        <div className="ld-step-panel">
          {result ? (
            <div className="ld-result" role="status" aria-live="polite">
              <h4>{TEXT.importDone}</h4>
              <div className="ld-summary-grid">
                <div className="ld-summary-item">
                  <span>{TEXT.resultCreated}</span>
                  <strong>{result.summary.created}</strong>
                </div>
                <div className="ld-summary-item">
                  <span>{TEXT.resultUpdated}</span>
                  <strong>{result.summary.updated}</strong>
                </div>
                <div className="ld-summary-item">
                  <span>{TEXT.resultIgnored}</span>
                  <strong>{result.summary.ignored}</strong>
                </div>
                <div className="ld-summary-item ld-summary-error">
                  <span>{TEXT.resultErrors}</span>
                  <strong>{result.summary.errors}</strong>
                </div>
              </div>
              <p className="ld-hint">{TEXT.commitSuccess}</p>
              {result.error_report && (
                <div className="ld-actions">
                  <button type="button" className="ld-btn" onClick={downloadErrorReport}>
                    {TEXT.downloadReport}
                  </button>
                </div>
              )}
              <div className="ld-actions">
                <button type="button" className="ld-btn ld-btn-primary" onClick={resetImport}>
                  {TEXT.newImport}
                </button>
              </div>
            </div>
          ) : (
            <>
              <h4>{TEXT.confirmTitle}</h4>
              <p className="ld-muted">{TEXT.confirmDescription}</p>
              <dl className="ld-confirm-list">
                <div>
                  <dt>{TEXT.confirmFile}</dt>
                  <dd>{file?.name}</dd>
                </div>
                <div>
                  <dt>{TEXT.confirmMode}</dt>
                  <dd>
                    {DUPLICATE_OPTIONS.find((option) => option.value === duplicateMode)?.label}
                  </dd>
                </div>
                <div>
                  <dt>{TEXT.summaryCreate}</dt>
                  <dd>{preview.summary.create}</dd>
                </div>
                <div>
                  <dt>{TEXT.summaryUpdate}</dt>
                  <dd>{preview.summary.update}</dd>
                </div>
                <div>
                  <dt>{TEXT.summaryIgnore}</dt>
                  <dd>{preview.summary.ignore}</dd>
                </div>
                <div>
                  <dt>{TEXT.summaryError}</dt>
                  <dd>{preview.summary.error}</dd>
                </div>
              </dl>

              {importError && (
                <div className="ld-alert ld-alert-error" role="alert">
                  {importError}
                </div>
              )}
              {busy && (
                <div className="ld-progress-wrap" role="status" aria-live="polite">
                  <div
                    className="ld-progress"
                    role="progressbar"
                    aria-valuetext={TEXT.importing}
                  >
                    <div className="ld-progress-bar" />
                  </div>
                  <p className="ld-hint">{TEXT.importing}</p>
                </div>
              )}

              <div className="ld-actions">
                <button
                  type="button"
                  className="ld-btn"
                  onClick={() => setStep(3)}
                  disabled={busy}
                >
                  {TEXT.back}
                </button>
                <button
                  type="button"
                  className="ld-btn ld-btn-primary"
                  onClick={() => void handleCommit()}
                  disabled={busy || !isAdmin}
                >
                  {busy ? TEXT.importing : TEXT.confirmImport}
                </button>
              </div>
            </>
          )}
        </div>
      )}
    </div>
  )
}
