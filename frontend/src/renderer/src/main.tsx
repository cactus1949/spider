import React, { useEffect, useMemo, useState } from 'react'
import ReactDOM from 'react-dom/client'
import { HashRouter } from 'react-router-dom'
import { ConfigProvider, App as AntApp } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import App from './App'
import {
  appearanceStore,
  applyAppearanceToDom,
  buildAntdTheme,
  resolveThemeMode,
  type AppearanceConfig
} from './theme'
import './global.css'

function RootApp(): JSX.Element {
  const [appearance, setAppearance] = useState<AppearanceConfig>(() => appearanceStore.get())
  const [systemDark, setSystemDark] = useState<boolean>(() => resolveThemeMode('system') === 'dark')

  useEffect(() => appearanceStore.subscribe(setAppearance), [])

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (e: MediaQueryListEvent): void => setSystemDark(e.matches)
    mq.addEventListener?.('change', onChange)
    return () => mq.removeEventListener?.('change', onChange)
  }, [])

  const resolvedMode: 'light' | 'dark' =
    appearance.mode === 'system' ? (systemDark ? 'dark' : 'light') : appearance.mode

  useEffect(() => {
    applyAppearanceToDom(appearance, resolvedMode)
  }, [appearance, resolvedMode])

  const antdThemeConfig = useMemo(
    () => buildAntdTheme(appearance, resolvedMode),
    [appearance, resolvedMode]
  )

  return (
    <ConfigProvider locale={zhCN} theme={antdThemeConfig} componentSize={appearance.componentSize}>
      <AntApp>
        <HashRouter>
          <App />
        </HashRouter>
      </AntApp>
    </ConfigProvider>
  )
}

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <React.StrictMode>
    <RootApp />
  </React.StrictMode>
)
