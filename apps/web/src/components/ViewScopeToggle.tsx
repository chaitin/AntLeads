import { useState } from 'react'
import { useTranslation } from '../i18n'
import type { LeadViewMode } from '../data/leads'

export type ViewScope = 'people' | 'companies'

const STORAGE_KEY = 'antleads.viewMode'
const LAYOUT_STORAGE_KEY = 'antleads.leadsLayout'

export function useViewScope(): [ViewScope, (scope: ViewScope) => void] {
  const [scope, setScopeState] = useState<ViewScope>(() => {
    try {
      return window.localStorage.getItem(STORAGE_KEY) === 'companies' ? 'companies' : 'people'
    } catch {
      return 'people'
    }
  })

  const setScope = (next: ViewScope) => {
    setScopeState(next)
    try {
      window.localStorage.setItem(STORAGE_KEY, next)
    } catch {
      // ignore storage errors
    }
  }

  return [scope, setScope]
}

export function useViewLayout(): [LeadViewMode, (layout: LeadViewMode) => void] {
  const [layout, setLayoutState] = useState<LeadViewMode>(() => {
    try {
      return window.localStorage.getItem(LAYOUT_STORAGE_KEY) === 'list' ? 'list' : 'kanban'
    } catch {
      return 'kanban'
    }
  })

  const setLayout = (next: LeadViewMode) => {
    setLayoutState(next)
    try {
      window.localStorage.setItem(LAYOUT_STORAGE_KEY, next)
    } catch {
      // ignore storage errors
    }
  }

  return [layout, setLayout]
}

export function ViewLayoutToggle({
  layout,
  onChange,
}: {
  layout: LeadViewMode
  onChange: (layout: LeadViewMode) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="lf-seg" role="group" aria-label={t('View mode')}>
      <button
        type="button"
        aria-pressed={layout === 'kanban'}
        onClick={() => onChange('kanban')}
      >
        {t('Kanban')}
      </button>
      <button
        type="button"
        aria-pressed={layout === 'list'}
        onClick={() => onChange('list')}
      >
        {t('List')}
      </button>
    </div>
  )
}

export function ViewScopeToggle({
  scope,
  onChange,
}: {
  scope: ViewScope
  onChange: (scope: ViewScope) => void
}) {
  const { t } = useTranslation()
  return (
    <div className="lf-seg lf-scope-toggle" role="group" aria-label={t('View by')}>
      <button
        type="button"
        aria-pressed={scope === 'people'}
        onClick={() => onChange('people')}
      >
        {t('People')}
      </button>
      <button
        type="button"
        aria-pressed={scope === 'companies'}
        onClick={() => onChange('companies')}
      >
        {t('Companies')}
      </button>
    </div>
  )
}
