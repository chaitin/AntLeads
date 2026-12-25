import type { ReactNode } from 'react'
import { useTranslation } from '../i18n'

interface ModalProps {
  title: string
  onClose: () => void
  children: ReactNode
  hideClose?: boolean
}

export default function Modal({ title, onClose, children, hideClose = false }: ModalProps) {
  const { t } = useTranslation()

  return (
    <div
      onClick={onClose}
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.5)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        zIndex: 1000,
        padding: '16px',
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: 'var(--color-surface)',
          borderRadius: '12px',
          padding: '24px',
          width: '100%',
          maxWidth: '420px',
          maxHeight: '90vh',
          overflowY: 'auto',
          boxShadow: '0 20px 50px rgba(0, 0, 0, 0.25)',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            marginBottom: '16px',
          }}
        >
          <h2 style={{ fontSize: '18px', fontWeight: 600, color: 'var(--color-gray-900)', margin: 0 }}>
            {title}
          </h2>
          {!hideClose && (
            <button
              type="button"
              onClick={onClose}
              aria-label={t('Close')}
              style={{
                background: 'none',
                border: 'none',
                fontSize: '24px',
                lineHeight: 1,
                cursor: 'pointer',
                color: 'var(--color-gray-500)',
              }}
            >
              &times;
            </button>
          )}
        </div>
        {children}
      </div>
    </div>
  )
}
