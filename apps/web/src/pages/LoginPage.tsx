import { useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { TrendingUp, AlertCircle } from 'lucide-react'
import { authApi } from '../services/api'
import { useTranslation } from '../i18n'
import type { User } from '../types'

export default function LoginPage() {
  const { t } = useTranslation()
  const queryClient = useQueryClient()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')

  const loginMutation = useMutation({
    mutationFn: () => authApi.login(username, password),
    onSuccess: (user: User) => {
      setError('')
      queryClient.setQueryData(['auth'], user)
    },
    onError: () => {
      setError(t('Invalid username or password'))
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    if (!username.trim() || !password) {
      setError(t('Please enter username and password'))
      return
    }
    loginMutation.mutate()
  }

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--color-gray-50)',
        padding: '16px',
      }}
    >
      <div
        className="card"
        style={{ width: '100%', maxWidth: '380px', padding: '32px' }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '12px',
            marginBottom: '8px',
          }}
        >
          <div
            style={{
              padding: '8px',
              background: 'var(--color-primary-light)',
              borderRadius: '8px',
              display: 'flex',
            }}
          >
            <TrendingUp size={24} color="var(--color-primary)" />
          </div>
          <h1 style={{ fontSize: '22px', fontWeight: 700, color: 'var(--color-gray-900)', margin: 0 }}>
            uPlay Leads
          </h1>
        </div>
        <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginBottom: '24px' }}>
          {t('Sign in to access the dashboard')}
        </p>

        <form onSubmit={handleSubmit}>
          <div className="form-group">
            <label className="form-label" htmlFor="username">
              {t('Username')}
            </label>
            <input
              id="username"
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              placeholder={t('Your username')}
              autoComplete="username"
              autoFocus
            />
          </div>

          <div className="form-group">
            <label className="form-label" htmlFor="password">
              {t('Password')}
            </label>
            <input
              id="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={t('Your password')}
              autoComplete="current-password"
            />
          </div>

          {error && (
            <div className="form-error" style={{ marginBottom: '16px' }}>
              <AlertCircle className="form-error-icon" size={16} />
              {error}
            </div>
          )}

          <button
            type="submit"
            className="btn btn-primary"
            style={{ width: '100%' }}
            disabled={loginMutation.isPending}
          >
            {loginMutation.isPending ? t('Signing in...') : t('Sign in')}
          </button>
        </form>
      </div>
    </div>
  )
}
