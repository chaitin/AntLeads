import { useState } from 'react'
import { BrowserRouter as Router, Routes, Route, Link, useLocation } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  LayoutDashboard,
  Users,
  CheckSquare,
  TrendingUp,
  LogOut,
  Shield,
  PanelLeftClose,
  PanelLeftOpen,
  Settings as SettingsIcon,
  Linkedin,
} from 'lucide-react'
import Dashboard from './pages/Dashboard'
import LeadsPage from './pages/LeadsPage'
import TasksPage from './pages/TasksPage'
import FunnelPage from './pages/FunnelPage'
import WidgetsPage from './pages/WidgetsPage'
import UsersPage from './pages/UsersPage'
import ConfigurationPage from './pages/ConfigurationPage'
import ImportPage from './pages/ImportPage'
import LinkedInPage from './pages/LinkedInPage'
import LoginPage from './pages/LoginPage'
import ChangePasswordModal from './components/ChangePasswordModal'
import { SettingsProvider, useSettings } from './settings'
import { useTranslation } from './i18n'
import { authApi } from './services/api'
import type { User } from './types'

function App() {
  return (
    <Router>
      <SettingsProvider>
        <AppContent />
      </SettingsProvider>
    </Router>
  )
}

function AppContent() {
  const queryClient = useQueryClient()
  const { t } = useTranslation()
  const settings = useSettings()
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 768)

  const { data: user, isLoading } = useQuery<User>({
    queryKey: ['auth'],
    queryFn: authApi.me,
    retry: false,
  })

  const logoutMutation = useMutation({
    mutationFn: authApi.logout,
    onSuccess: () => {
      queryClient.setQueryData(['auth'], null)
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== 'auth' })
    },
  })

  if (isLoading) {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: 'var(--color-gray-500)',
          background: 'var(--color-gray-50)',
        }}
      >
        {t('Loading...')}
      </div>
    )
  }

  if (!user) {
    return <LoginPage />
  }

  if (user.must_change_password) {
    return (
      <div
        style={{
          minHeight: '100vh',
          background: 'var(--color-gray-50)',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '16px',
        }}
      >
        <ChangePasswordModal
          forced
          onClose={() => {}}
          onSuccess={() => {
            queryClient.setQueryData(['auth'], { ...user, must_change_password: false })
            queryClient.invalidateQueries({ queryKey: ['auth'] })
          }}
        />
      </div>
    )
  }

  const toggleLabel = collapsed ? t('Expand sidebar') : t('Collapse sidebar')

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        background: 'var(--color-gray-50)',
        color: 'var(--color-gray-900)',
      }}
    >
      <aside
        id="app-sidebar"
        style={{
          width: collapsed ? 72 : 240,
          flexShrink: 0,
          background: 'var(--color-surface)',
          borderRight: '1px solid var(--color-gray-200)',
          display: 'flex',
          flexDirection: 'column',
          position: 'sticky',
          top: 0,
          height: '100vh',
          overflowY: 'auto',
        }}
      >
        <div
          style={{
            padding: collapsed ? '12px 0' : '12px 16px',
            borderBottom: '1px solid var(--color-gray-200)',
            display: 'flex',
            flexDirection: collapsed ? 'column' : 'row',
            alignItems: 'center',
            justifyContent: collapsed ? 'center' : 'space-between',
            gap: '8px',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: '10px',
              minWidth: 0,
              maxWidth: collapsed ? '44px' : '156px',
            }}
          >
            {settings.logo_data_url ? (
              <img
                src={settings.logo_data_url}
                alt="uPlay Leads"
                style={{
                  maxWidth: collapsed ? '36px' : '140px',
                  maxHeight: '36px',
                  objectFit: 'contain',
                  display: 'block',
                }}
              />
            ) : (
              <>
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    width: '36px',
                    height: '36px',
                    background: 'var(--color-primary-light)',
                    borderRadius: '0.5rem',
                    flexShrink: 0,
                  }}
                >
                  <TrendingUp size={22} color="var(--color-primary)" />
                </div>
                {!collapsed && (
                  <h1 style={{ fontSize: '20px', fontWeight: 700, color: 'var(--color-gray-900)', margin: 0 }}>
                    uPlay Leads
                  </h1>
                )}
              </>
            )}
          </div>
          <button
            type="button"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={toggleLabel}
            aria-expanded={!collapsed}
            aria-controls="app-sidebar"
            title={toggleLabel}
            style={{
              width: '44px',
              height: '44px',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              background: 'transparent',
              border: '1px solid var(--color-gray-200)',
              borderRadius: '0.5rem',
              cursor: 'pointer',
              color: 'var(--color-gray-700)',
              flexShrink: 0,
            }}
          >
            {collapsed ? <PanelLeftOpen size={20} /> : <PanelLeftClose size={20} />}
          </button>
        </div>

        <nav
          aria-label={t('Main navigation')}
          style={{
            flex: 1,
            padding: collapsed ? '12px 8px' : '12px',
            display: 'flex',
            flexDirection: 'column',
            gap: '4px',
          }}
        >
          <NavLink to="/" icon={<LayoutDashboard size={18} />} collapsed={collapsed}>
            {t('Dashboard')}
          </NavLink>
          <NavLink to="/leads" icon={<Users size={18} />} collapsed={collapsed}>
            {t('Leads')}
          </NavLink>
          <NavLink to="/tasks" icon={<CheckSquare size={18} />} collapsed={collapsed}>
            {t('Tasks')}
          </NavLink>
          <NavLink to="/funnel" icon={<TrendingUp size={18} />} collapsed={collapsed}>
            {t('Funnel')}
          </NavLink>
          <NavLink to="/linkedin" icon={<Linkedin size={18} />} collapsed={collapsed}>
            LinkedIn
          </NavLink>
          {user.is_admin && (
            <NavLink to="/users" icon={<Shield size={18} />} collapsed={collapsed}>
              {t('Users')}
            </NavLink>
          )}
          <NavLink to="/configuration" icon={<SettingsIcon size={18} />} collapsed={collapsed}>
            {t('Configuration')}
          </NavLink>
        </nav>

        <div
          style={{
            borderTop: '1px solid var(--color-gray-200)',
            padding: collapsed ? '12px 8px' : '12px',
            display: 'flex',
            flexDirection: 'column',
            gap: '8px',
          }}
        >
          {!collapsed && (
            <span
              title={user.username}
              style={{
                fontSize: '13px',
                color: 'var(--color-gray-500)',
                padding: '0 4px',
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {user.username}
            </span>
          )}
          <button
            type="button"
            onClick={() => logoutMutation.mutate()}
            disabled={logoutMutation.isPending}
            title={collapsed ? t('Sign out') : undefined}
            aria-label={t('Sign out')}
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: collapsed ? 'center' : 'flex-start',
              gap: collapsed ? 0 : '8px',
              minHeight: '44px',
              width: '100%',
              padding: collapsed ? 0 : '10px 12px',
              fontSize: '14px',
              fontWeight: 500,
              color: 'var(--color-gray-700)',
              background: 'transparent',
              border: '1px solid var(--color-gray-200)',
              borderRadius: '0.5rem',
              cursor: 'pointer',
            }}
          >
            <LogOut size={18} />
            {!collapsed && <span>{t('Sign out')}</span>}
          </button>
        </div>
      </aside>

      <main style={{ flex: 1, minWidth: 0 }}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/leads" element={<LeadsPage />} />
          <Route path="/tasks" element={<TasksPage />} />
          <Route path="/funnel" element={<FunnelPage />} />
          <Route path="/widgets" element={<WidgetsPage />} />
          {user.is_admin && <Route path="/users" element={<UsersPage />} />}
          <Route path="/configuration" element={<ConfigurationPage />} />
          <Route path="/import" element={<ImportPage />} />
          <Route path="/linkedin" element={<LinkedInPage />} />
        </Routes>
      </main>
    </div>
  )
}

function NavLink({
  to,
  icon,
  children,
  collapsed,
}: {
  to: string
  icon: React.ReactNode
  children: React.ReactNode
  collapsed: boolean
}) {
  const location = useLocation();
  const isActive = location.pathname === to;
  const label = typeof children === 'string' ? children : undefined;

  return (
    <Link
      to={to}
      title={collapsed ? label : undefined}
      aria-label={collapsed ? label : undefined}
      aria-current={isActive ? 'page' : undefined}
      className="touch-target"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: collapsed ? 'center' : 'flex-start',
        gap: collapsed ? 0 : '12px',
        minHeight: '44px',
        padding: collapsed ? 0 : '10px 12px',
        borderRadius: '0.5rem',
        fontSize: '14px',
        fontWeight: 500,
        textDecoration: 'none',
        whiteSpace: 'nowrap',
        color: isActive ? 'var(--color-primary-focus)' : 'var(--color-gray-700)',
        background: isActive ? 'var(--color-primary-light)' : 'transparent',
        boxShadow: isActive ? '0 1px 2px rgba(0, 0, 0, 0.05)' : 'none',
      }}
    >
      <span style={{ display: 'inline-flex', flexShrink: 0 }}>{icon}</span>
      {!collapsed && <span>{children}</span>}
    </Link>
  )
}

export default App
