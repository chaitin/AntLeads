import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft } from 'lucide-react'
import { authApi } from '../services/api'
import { useTranslation } from '../i18n'
import type { User } from '../types'
import DataSection from '../components/DataSection'

export default function ImportPage() {
  const { t } = useTranslation()
  const { data: currentUser } = useQuery<User>({
    queryKey: ['auth'],
    queryFn: authApi.me,
    retry: false,
  })

  return (
    <div className="container mx-auto px-4 py-8" style={{ maxWidth: '1080px' }}>
      <div style={{ marginBottom: '16px' }}>
        <Link
          to="/leads"
          className="btn btn-secondary"
          style={{ textDecoration: 'none', display: 'inline-flex', alignItems: 'center', gap: '8px' }}
        >
          <ArrowLeft size={16} />
          {t('Back to leads')}
        </Link>
      </div>
      <h1 className="text-3xl font-bold text-gray-900">{t('Data import')}</h1>
      <p style={{ color: 'var(--color-gray-500)', marginTop: '4px', marginBottom: '20px' }}>
        {t('Import leads from a CSV or JSON file.')}
      </p>
      <DataSection
        isAdmin={currentUser?.is_admin === true}
        showHeader={false}
        mode="import"
      />
    </div>
  )
}
