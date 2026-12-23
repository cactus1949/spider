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

  // 初始化及开关变化时把「任务悬浮控制条」开关同步到主进程；旧 preload 或 IPC 失败时静默降级
  useEffect(() => {
    const request = window.api?.setFloatingCapsuleEnabled?.(appearance.floatingCapsuleEnabled)
    if (request) void request.catch(() => {})
  }, [appearance.floatingCapsuleEnabled])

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
