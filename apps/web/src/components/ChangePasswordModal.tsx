import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { AlertCircle, CheckCircle } from 'lucide-react'
import Modal from './Modal'
import { authApi } from '../services/api'
import { useTranslation } from '../i18n'

interface ChangePasswordModalProps {
  onClose: () => void
  onSuccess?: () => void
  forced?: boolean
}

export default function ChangePasswordModal({ onClose, onSuccess, forced = false }: ChangePasswordModalProps) {
  const { t } = useTranslation()
  const [currentPassword, setCurrentPassword] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState('')
  const [success, setSuccess] = useState('')

  const changeMutation = useMutation({
    mutationFn: () => authApi.changePassword(currentPassword, newPassword),
    onSuccess: () => {
      setError('')
      setSuccess(t('Password changed successfully.'))
      setCurrentPassword('')
      setNewPassword('')
      setConfirmPassword('')
      onSuccess?.()
    },
    onError: (err: unknown) => {
      const detail =
        (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ||
        t('Could not change the password')
      setSuccess('')
      setError(detail)
    },
  })

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    setError('')
    setSuccess('')

    if (!currentPassword || !newPassword || !confirmPassword) {
      setError(t('Please fill in all fields'))
      return
    }
    if (newPassword.length < 8) {
      setError(t('New password must be at least 8 characters'))
      return
    }
    if (newPassword !== confirmPassword) {
      setError(t('Password confirmation does not match'))
      return
    }
    changeMutation.mutate()
  }

  return (
    <Modal title={t('Change password')} onClose={onClose} hideClose={forced}>
      <form onSubmit={handleSubmit}>
        <div className="form-group">
          <label className="form-label" htmlFor="current-password">
            {t('Current password')}
          </label>
          <input
            id="current-password"
            type="password"
            value={currentPassword}
            onChange={(e) => setCurrentPassword(e.target.value)}
            autoComplete="current-password"
            autoFocus
          />
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="new-password">
            {t('New password')}
          </label>
          <input
            id="new-password"
            type="password"
            value={newPassword}
            onChange={(e) => setNewPassword(e.target.value)}
            autoComplete="new-password"
          />
          <p className="form-hint">{t('At least 8 characters')}</p>
        </div>

        <div className="form-group">
          <label className="form-label" htmlFor="confirm-password">
            {t('Confirm new password')}
          </label>
          <input
            id="confirm-password"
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
        {success && (
          <div
            className="form-success"
            style={{ marginBottom: '12px', display: 'flex', alignItems: 'center', gap: '6px' }}
          >
            <CheckCircle size={16} />
            {success}
          </div>
        )}

        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '8px', marginTop: '20px' }}>
          {!forced && (
            <button type="button" className="btn btn-secondary" onClick={onClose}>
              {t('Close')}
            </button>
          )}
          <button type="submit" className="btn btn-primary" disabled={changeMutation.isPending}>
            {changeMutation.isPending ? t('Saving...') : t('Save')}
          </button>
        </div>
      </form>
    </Modal>
  )
}
