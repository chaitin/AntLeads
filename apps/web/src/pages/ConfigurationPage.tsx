import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, CheckCircle, Moon, Sun, TrendingUp, Upload, Trash2 } from 'lucide-react'
import { authApi, settingsApi } from '../services/api'
import { useSettings } from '../settings'
import { useTranslation, type Theme } from '../i18n'
import type { AppSettings, User } from '../types'
import McpKeysSection from '../components/McpKeysSection'
import DataSection from '../components/DataSection'
import WidgetsPage from './WidgetsPage'
import '../configuration.css'

const MAX_LOGO_BYTES = 512 * 1024
const ALLOWED_LOGO_TYPES = ['image/png', 'image/jpeg', 'image/webp']

export default function ConfigurationPage() {
  const { t } = useTranslation()
  const settings = useSettings()
  const queryClient = useQueryClient()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)

  const { data: currentUser } = useQuery<User>({
    queryKey: ['auth'],
    queryFn: authApi.me,
    retry: false,
  })
  const [activeTab, setActiveTab] = useState<'customization' | 'export' | 'widgets' | 'integrations' | 'mcp'>('customization')

  const updateMutation = useMutation({
    mutationFn: (updates: Partial<AppSettings>) => settingsApi.update(updates),
    onSuccess: (data) => {
      queryClient.setQueryData(['settings'], data)
      setError('')
      setSaved(true)
    },
    onError: () => {
      setSaved(false)
      setError(t('Could not update settings'))
    },
  })

  const handleLogoChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return

    setError('')
    setSaved(false)
    if (!ALLOWED_LOGO_TYPES.includes(file.type)) {
      setError(t('Logo must be PNG, JPG or WebP'))
      return
    }
    if (file.size > MAX_LOGO_BYTES) {
      setError(t('Logo must be 512 KB or smaller'))
      return
    }

    const reader = new FileReader()
    reader.onload = () => {
      updateMutation.mutate({ logo_data_url: String(reader.result) })
    }
    reader.onerror = () => setError(t('Could not update settings'))
    reader.readAsDataURL(file)
  }

  const selectTheme = (theme: Theme) => {
    if (theme !== settings.theme) {
      setSaved(false)
      setError('')
      updateMutation.mutate({ theme })
    }
  }

  const themeOptionStyle = (active: boolean) => ({
    flex: 1,
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    gap: '8px',
    minHeight: '44px',
    padding: '10px 12px',
    borderRadius: '0.5rem',
    border: `1px solid ${active ? 'var(--color-primary)' : 'var(--color-gray-300)'}`,
    background: active ? 'var(--color-primary-light)' : 'var(--color-surface)',
    color: active ? 'var(--color-primary-focus)' : 'var(--color-gray-700)',
    fontWeight: 600,
    fontSize: '14px',
    cursor: 'pointer',
  })

  const tabs = [
    { key: 'customization', label: t('Customization') },
    { key: 'export', label: t('Export data') },
    { key: 'widgets', label: t('Widgets') },
    { key: 'integrations', label: t('Integrations') },
    { key: 'mcp', label: 'MCP' },
  ] as const

  const handleTabKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>, index: number) => {
    if (!['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    let nextIndex = index
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length
    if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length
    if (event.key === 'Home') nextIndex = 0
    if (event.key === 'End') nextIndex = tabs.length - 1
    setActiveTab(tabs[nextIndex].key)
    document.getElementById(`config-tab-${tabs[nextIndex].key}`)?.focus()
  }

  return (
    <div className="container mx-auto px-4 py-8" style={{ maxWidth: '1080px' }}>
      <h1 className="text-3xl font-bold text-gray-900">{t('Configuration')}</h1>
      <p style={{ color: 'var(--color-gray-500)', marginTop: '4px', marginBottom: '20px' }}>
        {t('Customize the uPlay Leads interface')}
      </p>

      <div className="config-tabs" role="tablist" aria-label={t('Configuration')}>
        {tabs.map((tab, index) => (
          <button
            key={tab.key}
            id={`config-tab-${tab.key}`}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.key}
            aria-controls={`config-panel-${tab.key}`}
            tabIndex={activeTab === tab.key ? 0 : -1}
            className={`config-tab${activeTab === tab.key ? ' active' : ''}`}
            onClick={() => setActiveTab(tab.key)}
            onKeyDown={(event) => handleTabKeyDown(event, index)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'customization' && (
        <div
          id="config-panel-customization"
          role="tabpanel"
          aria-labelledby="config-tab-customization"
          className="config-panel"
        >
      {saved && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            padding: '10px 12px',
            marginBottom: '16px',
            borderRadius: '8px',
            border: '1px solid var(--color-success)',
            background: 'var(--color-success-bg)',
            color: 'var(--color-gray-900)',
            fontSize: '14px',
          }}
        >
          <CheckCircle size={16} />
          {t('Settings saved')}
        </div>
      )}
      {error && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            padding: '10px 12px',
            marginBottom: '16px',
            borderRadius: '8px',
            border: '1px solid var(--color-danger)',
            background: 'var(--color-danger-bg)',
            color: 'var(--color-gray-900)',
            fontSize: '14px',
          }}
        >
          <AlertCircle size={16} />
          {error}
        </div>
      )}

      <div className="card" style={{ marginBottom: '24px' }}>
        <h2 className="text-lg font-semibold text-gray-900" style={{ marginBottom: '8px' }}>
          {t('Logo')}
        </h2>
        <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginBottom: '16px' }}>
          {t('Upload a logo to replace the icon and uPlay Leads text at the top of the sidebar.')}
        </p>

        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '16px',
            padding: '16px',
            borderRadius: '8px',
            border: '1px solid var(--color-gray-200)',
            background: 'var(--color-gray-50)',
            marginBottom: '16px',
          }}
        >
          {settings.logo_data_url ? (
            <img
              src={settings.logo_data_url}
              alt="uPlay Leads logo"
              style={{ maxWidth: '160px', maxHeight: '56px', objectFit: 'contain', display: 'block' }}
            />
          ) : (
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  width: '36px',
                  height: '36px',
                  background: 'var(--color-primary-light)',
                  borderRadius: '0.5rem',
                }}
              >
                <TrendingUp size={22} color="var(--color-primary)" />
              </div>
              <span style={{ fontWeight: 700, color: 'var(--color-gray-900)' }}>uPlay Leads</span>
            </div>
          )}
          <span style={{ fontSize: '13px', color: 'var(--color-gray-500)' }}>
            {settings.logo_data_url ? t('Current logo') : t('Default logo')}
          </span>
        </div>

        <ul
          style={{
            margin: '0 0 16px 18px',
            padding: 0,
            color: 'var(--color-gray-600)',
            fontSize: '13px',
            lineHeight: 1.8,
          }}
        >
          <li>{t('Recommended size: 128 × 128 px (square)')}</li>
          <li>{t('Maximum file size: 512 KB')}</li>
          <li>{t('Accepted formats: PNG, JPG, WebP')}</li>
        </ul>

        <input
          ref={fileInputRef}
          type="file"
          accept="image/png,image/jpeg,image/webp"
          onChange={handleLogoChange}
          style={{ display: 'none' }}
        />
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => fileInputRef.current?.click()}
            disabled={updateMutation.isPending}
          >
            <Upload size={16} />
            {updateMutation.isPending ? t('Saving...') : t('Upload logo')}
          </button>
          {settings.logo_data_url && (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => updateMutation.mutate({ logo_data_url: null })}
              disabled={updateMutation.isPending}
            >
              <Trash2 size={16} />
              {t('Remove logo')}
            </button>
          )}
        </div>
      </div>

      <div className="card" style={{ marginBottom: '24px' }}>
        <h2 className="text-lg font-semibold text-gray-900" style={{ marginBottom: '8px' }}>
          {t('Theme')}
        </h2>
        <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginBottom: '16px' }}>
          {t('Choose between light and dark mode')}
        </p>
        <div style={{ display: 'flex', gap: '12px', flexWrap: 'wrap' }} role="group" aria-label={t('Theme')}>
          <button
            type="button"
            aria-pressed={settings.theme === 'light'}
            onClick={() => selectTheme('light')}
            style={themeOptionStyle(settings.theme === 'light')}
          >
            <Sun size={18} />
            {t('Light')}
          </button>
          <button
            type="button"
            aria-pressed={settings.theme === 'dark'}
            onClick={() => selectTheme('dark')}
            style={themeOptionStyle(settings.theme === 'dark')}
          >
            <Moon size={18} />
            {t('Dark')}
          </button>
        </div>
      </div>

      <div className="card">
        <h2 className="text-lg font-semibold text-gray-900" style={{ marginBottom: '8px' }}>
          {t('Language')}
        </h2>
        <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginBottom: '16px' }}>
          {t('Select the frontend language')}
        </p>
        <select
          aria-label={t('Language')}
          value={settings.language}
          onChange={(e) => {
            setSaved(false)
            setError('')
            updateMutation.mutate({ language: e.target.value as AppSettings['language'] })
          }}
          style={{ maxWidth: '260px' }}
        >
          <option value="en">{t('English')}</option>
          <option value="pt">{t('Portuguese')}</option>
          <option value="es">{t('Spanish')}</option>
        </select>
      </div>

        </div>
      )}

      {activeTab === 'export' && (
        <div
          id="config-panel-export"
          role="tabpanel"
          aria-labelledby="config-tab-export"
          className="config-panel"
        >
          <DataSection
            isAdmin={currentUser?.is_admin === true}
            showHeader={false}
            mode="export"
          />
        </div>
      )}

      {activeTab === 'widgets' && (
        <div
          id="config-panel-widgets"
          role="tabpanel"
          aria-labelledby="config-tab-widgets"
          className="config-panel"
        >
          <WidgetsPage embedded />
        </div>
      )}

      {activeTab === 'integrations' && (
        <div
          id="config-panel-integrations"
          role="tabpanel"
          aria-labelledby="config-tab-integrations"
          className="config-panel"
        >
          <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginBottom: '16px' }}>
            {t('Connect uPlay Leads to other tools and channels.')}
          </p>
          <div className="config-integration-grid">
            <div className="card">
              <h2 className="text-lg font-semibold text-gray-900">
                {t('Lead capture widget')}
              </h2>
              <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', margin: '8px 0 16px' }}>
                {t('Embeddable form to collect leads on any website.')}
              </p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setActiveTab('widgets')}
              >
                {t('Open widgets')}
              </button>
            </div>
            <div className="card">
              <h2 className="text-lg font-semibold text-gray-900">
                {t('MCP server')}
              </h2>
              <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', margin: '8px 0 16px' }}>
                {t('Connect AI clients such as Claude and Gemini to update leads.')}
              </p>
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setActiveTab('mcp')}
              >
                {t('Manage MCP keys')}
              </button>
            </div>
          </div>
        </div>
      )}

      {activeTab === 'mcp' && (
        <div
          id="config-panel-mcp"
          role="tabpanel"
          aria-labelledby="config-tab-mcp"
          className="config-panel"
        >
          <McpKeysSection />
        </div>
      )}
    </div>
  )
}
