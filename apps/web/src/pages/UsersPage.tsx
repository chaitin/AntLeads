import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, Shield, User as UserIcon, AlertCircle, KeyRound } from 'lucide-react'
import { adminApi, authApi } from '../services/api'
import { useTranslation } from '../i18n'
import type { User } from '../types'
import Modal from '../components/Modal'
import ChangePasswordModal from '../components/ChangePasswordModal'

export default function UsersPage() {
  const { t, locale } = useTranslation()
  const queryClient = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [resetTarget, setResetTarget] = useState<User | null>(null)
  const [showChangePassword, setShowChangePassword] = useState(false)
  const [error, setError] = useState('')

  const { data: currentUser } = useQuery<User>({
    queryKey: ['auth'],
    queryFn: authApi.me,
    retry: false,
  })

  const { data: users = [], isLoading } = useQuery<User[]>({
    queryKey: ['admin-users'],
    queryFn: adminApi.listUsers,
  })

  const invalidate = () => queryClient.invalidateQueries({ queryKey: ['admin-users'] })

  const handleError = (err: unknown) => {
    const detail =
      (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
      t('Operation not allowed')
    setError(detail)
  }

  const toggleAdmin = useMutation({
    mutationFn: (user: User) => adminApi.updateUser(user.id, { is_admin: !user.is_admin }),
    onSuccess: () => {
      setError('')
      invalidate()
    },
    onError: handleError,
  })

  const toggleActive = useMutation({
    mutationFn: (user: User) => adminApi.updateUser(user.id, { is_active: !user.is_active }),
    onSuccess: () => {
      setError('')
      invalidate()
    },
    onError: handleError,
  })

  const deleteUser = useMutation({
    mutationFn: (user: User) => adminApi.deleteUser(user.id),
    onSuccess: () => {
      setError('')
      invalidate()
    },
    onError: handleError,
  })

  const handleDelete = (user: User) => {
    if (window.confirm(t('Delete user "{{username}}"?', { username: user.username }))) {
      deleteUser.mutate(user)
    }
  }

  return (
    <div className="container mx-auto px-4 py-8">
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: '24px',
          gap: '12px',
          flexWrap: 'wrap',
        }}
      >
        <div>
          <h1 className="text-3xl font-bold text-gray-900">{t('Users')}</h1>
          <p style={{ color: 'var(--color-gray-500)', fontSize: '14px', marginTop: '4px' }}>
            {t('Manage who can access uPlay Leads')}
          </p>
        </div>
        <button
          type="button"
          className="btn btn-primary"
          style={{ display: 'flex', alignItems: 'center', gap: '8px' }}
          onClick={() => setShowCreate(true)}
        >
          <Plus size={18} />
          {t('New user')}
        </button>
      </div>

      {error && (
        <div
          className="form-error"
          style={{
            marginBottom: '16px',
            padding: '10px 12px',
            background: 'var(--color-danger-bg)',
            borderRadius: '8px',
            border: '1px solid var(--color-danger)',
          }}
        >
          <AlertCircle size={16} />
          {error}
        </div>
      )}

      <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
        {isLoading ? (
          <div
            className="text-center py-12 text-gray-500"
            style={{ padding: '48px', textAlign: 'center' }}
          >
            {t('Loading...')}
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: '14px' }}>
              <thead>
                <tr
                  style={{
                    borderBottom: '1px solid var(--color-gray-200)',
                    textAlign: 'left',
                    color: 'var(--color-gray-500)',
                  }}
                >
                  <th style={{ padding: '12px 16px', fontWeight: 600 }}>{t('Username')}</th>
                  <th style={{ padding: '12px 16px', fontWeight: 600 }}>{t('Role')}</th>
                  <th style={{ padding: '12px 16px', fontWeight: 600 }}>{t('Status')}</th>
                  <th style={{ padding: '12px 16px', fontWeight: 600 }}>{t('Created at')}</th>
                  <th style={{ padding: '12px 16px', fontWeight: 600, textAlign: 'right' }}>
                    {t('Actions')}
                  </th>
                </tr>
              </thead>
              <tbody>
                {users.map((user) => {
                  const isSelf = user.id === currentUser?.id
                  return (
                    <tr key={user.id} style={{ borderBottom: '1px solid var(--color-gray-100)' }}>
                      <td style={{ padding: '12px 16px', fontWeight: 500, color: 'var(--color-gray-900)' }}>
                        {user.username}
                        {isSelf && (
                          <span style={{ color: 'var(--color-gray-500)', fontWeight: 400 }}>
                            {' '}
                            {t('(you)')}
                          </span>
                        )}
                      </td>
                      <td style={{ padding: '12px 16px' }}>
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '4px',
                            padding: '4px 8px',
                            borderRadius: '999px',
                            fontSize: '12px',
                            fontWeight: 600,
                            background: user.is_admin
                              ? 'var(--color-primary-light)'
                              : 'var(--color-gray-100)',
                            color: user.is_admin
                              ? 'var(--color-primary-focus)'
                              : 'var(--color-gray-700)',
                          }}
                        >
                          {user.is_admin ? <Shield size={12} /> : <UserIcon size={12} />}
                          {user.is_admin ? t('Admin') : t('User')}
                        </span>
                      </td>
                      <td style={{ padding: '12px 16px' }}>
                        <span
                          style={{
                            display: 'inline-block',
                            padding: '4px 8px',
                            borderRadius: '999px',
                            fontSize: '12px',
                            fontWeight: 600,
                            background:
                              user.is_active === false
                                ? 'var(--color-danger-bg)'
                                : 'var(--color-success-bg)',
                            color:
                              user.is_active === false
                                ? 'var(--color-danger)'
                                : 'var(--color-success)',
                          }}
                        >
                          {user.is_active === false ? t('Inactive') : t('Active')}
                        </span>
                      </td>
                      <td style={{ padding: '12px 16px', color: 'var(--color-gray-500)' }}>
                        {user.created_at
                          ? new Date(user.created_at + 'Z').toLocaleDateString(locale)
                          : '-'}
                      </td>
                      <td style={{ padding: '12px 16px' }}>
                        <div
                          style={{
                            display: 'flex',
                            gap: '6px',
                            justifyContent: 'flex-end',
                            flexWrap: 'wrap',
                          }}
                        >
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '6px 10px', fontSize: '13px' }}
                            onClick={() =>
                              isSelf ? setShowChangePassword(true) : setResetTarget(user)
                            }
                          >
                            <KeyRound size={14} style={{ marginRight: '4px' }} />
                            {isSelf ? t('Password') : t('Reset password')}
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '6px 10px', fontSize: '13px' }}
                            disabled={toggleAdmin.isPending}
                            onClick={() => toggleAdmin.mutate(user)}
                          >
                            {user.is_admin ? t('Remove admin') : t('Make admin')}
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '6px 10px', fontSize: '13px' }}
                            disabled={toggleActive.isPending}
                            onClick={() => toggleActive.mutate(user)}
                          >
                            {user.is_active === false ? t('Activate') : t('Deactivate')}
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{
                              padding: '6px 10px',
                              fontSize: '13px',
                              color: 'var(--color-danger)',
                            }}
                            disabled={deleteUser.isPending}
                            onClick={() => handleDelete(user)}
                          >
                            {t('Delete')}
                          </button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {showCreate && (
        <CreateUserModal
          onClose={() => setShowCreate(false)}
          onCreated={() => {
            setShowCreate(false)
            setError('')
            invalidate()
          }}
        />
      )}

      {resetTarget && (
        <ResetPasswordModal
          user={resetTarget}
          onClose={() => setResetTarget(null)}
          onDone={() => {
            setResetTarget(null)
            setError('')
            invalidate()
          }}
        />
      )}

      {showChangePassword && (
        <ChangePasswordModal onClose={() => setShowChangePassword(false)} />
      )}
    </div>
  )
}

function CreateUserModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const { t } = useTranslation()
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [isAdmin, setIsAdmin] = useState(false)
  const [error, setError] = useState('')

  const createMutation = useMutation({
    mutationFn: () => adminApi.createUser({ username, password, is_admin: isAdmin }),
    onSuccess: onCreated,
    onError: (err: unknown) => {
      const detail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        t('Could not create user')
      setError(typeof detail === 'string' ? detail : t('Invalid data'))
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (username.trim().length < 3) {
      setError(t('Username must be at least 3 characters'))
      return
    }
    if (password.length < 8) {
      setError(t('Password must be at least 8 characters'))
      return
    }
    createMutation.mutate()
  }

  return (
    <Modal title={t('New user')} onClose={onClose}>
      <form onSubmit={handleSubmit}>
        <div className="form-group">
          <label className="form-label" htmlFor="new-username">
            {t('Username')}
          </label>
          <input
            id="new-username"
            type="text"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            autoComplete="off"
            autoFocus
          />
        </div>
        <div className="form-group">
          <label className="form-label" htmlFor="new-user-password">
            {t('Password')}
          </label>
          <input
            id="new-user-password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
          />
          <p className="form-hint">{t('At least 8 characters')}</p>
        </div>
        <label
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            fontSize: '14px',
            color: 'var(--color-gray-700)',
            marginBottom: '16px',
            cursor: 'pointer',
          }}
        >
          <input type="checkbox" checked={isAdmin} onChange={(e) => setIsAdmin(e.target.checked)} />
          {t('Administrator')}
        </label>

        {error && (
          <div className="form-error" style={{ marginBottom: '12px' }}>
            <AlertCircle className="form-error-icon" size={16} />
            {error}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', marginTop: '20px' }}>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            {t('Cancel')}
          </button>
          <button type="submit" className="btn btn-primary" disabled={createMutation.isPending}>
            {createMutation.isPending ? t('Creating...') : t('Create')}
          </button>
        </div>
      </form>
    </Modal>
  )
}

function ResetPasswordModal({
  user,
  onClose,
  onDone,
}: {
  user: User
  onClose: () => void
  onDone: () => void
}) {
  const { t } = useTranslation()
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState('')

  const resetMutation = useMutation({
    mutationFn: () => adminApi.updateUser(user.id, { password }),
    onSuccess: onDone,
    onError: (err: unknown) => {
      const detail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        t('Could not reset password')
      setError(typeof detail === 'string' ? detail : t('Invalid data'))
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    if (password.length < 8) {
      setError(t('Password must be at least 8 characters'))
      return
    }
    if (password !== confirmPassword) {
      setError(t('Password confirmation does not match'))
      return
    }
    resetMutation.mutate()
  }

  return (
    <Modal title={t('Reset password for {{username}}', { username: user.username })} onClose={onClose}>
      <form onSubmit={handleSubmit}>
        <div className="form-group">
          <label className="form-label" htmlFor="reset-password">
            {t('New password')}
          </label>
          <input
            id="reset-password"
            type="password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoComplete="new-password"
            autoFocus
          />
          <p className="form-hint">{t('At least 8 characters')}</p>
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="confirm-reset-password">
            {t('Confirm new password')}
          </label>
          <input
            id="confirm-reset-password"
            type="password"
            value={confirmPassword}
            onChange={(e) => setConfirmPassword(e.target.value)}
            autoComplete="new-password"
          />
        </div>

        {error && (
          <div className="form-error" style={{ marginBottom: '12px' }}>
            <AlertCircle className="form-error-icon" size={16} />
            {error}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', marginTop: '20px' }}>
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            {t('Cancel')}
          </button>
          <button type="submit" className="btn btn-primary" disabled={resetMutation.isPending}>
            {resetMutation.isPending ? t('Saving...') : t('Reset')}
          </button>
        </div>
      </form>
    </Modal>
  )
}
