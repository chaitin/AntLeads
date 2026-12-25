import { createContext, useContext, useEffect, type ReactNode } from 'react'
import { useQuery } from '@tanstack/react-query'
import { settingsApi } from './services/api'
import { I18nProvider } from './i18n'
import type { AppSettings } from './types'

export const defaultSettings: AppSettings = {
  logo_data_url: null,
  theme: 'light',
  language: 'en',
}

const SettingsContext = createContext<AppSettings>(defaultSettings)

export function SettingsProvider({ children }: { children: ReactNode }) {
  const { data } = useQuery({
    queryKey: ['settings'],
    queryFn: settingsApi.get,
    retry: false,
  })
  const settings = data ?? defaultSettings

  useEffect(() => {
    document.documentElement.dataset.theme = settings.theme
  }, [settings.theme])

  useEffect(() => {
    document.documentElement.lang = settings.language
  }, [settings.language])

  return (
    <SettingsContext.Provider value={settings}>
      <I18nProvider language={settings.language}>{children}</I18nProvider>
    </SettingsContext.Provider>
  )
}

export function useSettings() {
  return useContext(SettingsContext)
}
