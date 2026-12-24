import BrowserSessionPanel from '../components/BrowserSessionPanel'
import { useEffect, useState } from 'react'
import { Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Layout, Menu, Button, Tooltip, Tag, Dropdown, Modal, Spin } from 'antd'
import {
  AppstoreOutlined,
  FolderOutlined,
  ScheduleOutlined,
  CodeOutlined,
  SettingOutlined,
  ThunderboltFilled,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  FileTextOutlined,
  VideoCameraOutlined,
  ToolOutlined,
  UpOutlined,
  DownOutlined,
  CheckCircleFilled
} from '@ant-design/icons'
import HealthIndicators from '../components/HealthIndicators'
import { App } from 'antd'
import { api, settingsStore } from '../services/api'
import { appearanceStore, resolveThemeMode, type AppearanceConfig } from '../theme'
import { useRunMode, type RunMode } from '../runMode'
import type { ReleaseInfo } from '../../../preload/index.d'

const { Sider, Header, Content } = Layout

interface NavItem {
  key: string
  icon: JSX.Element
  label: string
}

const WORKSTATION_PRIMARY_NAV: NavItem[] = [
  { key: '/', icon: <AppstoreOutlined />, label: '数据总览' },
  { key: '/execution-logs', icon: <FileTextOutlined />, label: '执行日志' },
]

const WORKSTATION_ADVANCED_NAV: NavItem[] = [
  { key: '/tasks', icon: <ScheduleOutlined />, label: '任务配置' },
  { key: '/files', icon: <FolderOutlined />, label: '文件中心' },
  { key: '/indicators', icon: <CodeOutlined />, label: '指标配置' },
  { key: '/record-workshop', icon: <VideoCameraOutlined />, label: '录制工坊' },
]

const PERSONAL_PRIMARY_NAV: NavItem[] = [
  { key: '/tasks', icon: <ScheduleOutlined />, label: '我的任务' },
  { key: '/execution-logs', icon: <FileTextOutlined />, label: '执行日志' },
]

const PERSONAL_ADVANCED_NAV: NavItem[] = [
  { key: '/files', icon: <FolderOutlined />, label: '文件中心' },
  { key: '/indicators', icon: <CodeOutlined />, label: '指标配置' },
  { key: '/record-workshop', icon: <VideoCameraOutlined />, label: '录制工坊' },
]

export default function AppLayout(): JSX.Element {
  const navigate = useNavigate()
  const location = useLocation()
  const { runMode, isPersonal, switching: modeSwitching, switchRunMode } = useRunMode()
  const PRIMARY_NAV_ITEMS = isPersonal ? PERSONAL_PRIMARY_NAV : WORKSTATION_PRIMARY_NAV
  const ADVANCED_NAV_ITEMS = isPersonal ? PERSONAL_ADVANCED_NAV : WORKSTATION_ADVANCED_NAV
  const [collapsed, setCollapsed] = useState(true)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [modeModalOpen, setModeModalOpen] = useState(false)
  const isAdvancedActive = ADVANCED_NAV_ITEMS.some((item) => item.key === location.pathname)
  const isSettingsActive = location.pathname === '/settings'
  const [releaseInfo, setReleaseInfo] = useState<ReleaseInfo | null>(null)
  const version = releaseInfo?.version || ''
  const [diagnosticsLoading, setDiagnosticsLoading] = useState(false)
  const [appearance, setAppearance] = useState<AppearanceConfig>(() => appearanceStore.get())
  const [systemDark, setSystemDark] = useState<boolean>(() => resolveThemeMode('system') === 'dark')
  const { message, modal } = App.useApp()

  const applyModeSwitch = async (next: RunMode): Promise<void> => {
    try {
      await switchRunMode(next)
      setModeModalOpen(false)
      if (next === 'personal' && location.pathname === '/') {
        navigate('/tasks', { replace: true })
      } else if (next === 'workstation' && location.pathname === '/tasks') {
        navigate('/', { replace: true })
      }
      message.success(
        next === 'personal'
          ? '已切换至「个人单机」模式'
          : '已切换至「公共值守」模式'
      )
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '切换运行模式失败')
    }
  }

  const handleSelectMode = async (next: RunMode): Promise<void> => {
    if (next === runMode) {
      setModeModalOpen(false)
      return
    }
    if (next === 'personal') {
      modal.confirm({
        title: '切换到「个人单机」？',
        centered: true,
        width: 400,
        okText: '确认切换',
        cancelText: '取消',
        content: '将停用后台定时补缺与自动上传，正在执行的任务不受影响。',
        onOk: () => applyModeSwitch('personal')
      })
      return
    }
    let hasWorkstationSetup = false
    try {
      const all = await settingsStore.load()
      const rawStations = String(all.stationProfiles || '').trim()
      let stationCount = 0
      if (rawStations) {
        try {
          const parsed = JSON.parse(rawStations)
          if (Array.isArray(parsed)) stationCount = parsed.length
        } catch {
          stationCount = 0
        }
      }
      hasWorkstationSetup = stationCount > 0 || String(all.workbenchEnabled || '').toLowerCase() === 'true'
    } catch {
      hasWorkstationSetup = false
    }
    modal.confirm({
      title: '切换到「公共值守」？',
      centered: true,
      width: 420,
      okText: '确认切换',
      cancelText: '取消',
      content: hasWorkstationSetup
        ? '将恢复内置「公有 / 私有」定时补缺与数据上传。'
        : '将启用内置「公有 / 私有」定时补缺（近 30/60 天）。当前本机未配置工作站或场站，非值班电脑不建议开启。',
      onOk: () => applyModeSwitch('workstation')
    })
  }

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
    window.api.getReleaseInfo().then(setReleaseInfo).catch(() => {})
  }, [])

  return (
    <Layout style={{ height: '100vh' }}>
      <style>{`
        .app-header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          border-bottom: 1px solid var(--app-border, #E7E8E3);
          min-width: 0;
        }
        .app-sider.is-light {
          border-right: 1px solid var(--app-border, #E7E8E3);
        }
        .app-sider.is-dark {
          border-right: 1px solid #1E242E;
        }
        .app-header-left,
        .app-header-tools {
          display: flex;
          align-items: center;
          min-width: 0;
        }
        .app-header-left {
          gap: 12px;
          flex: 0 0 auto;
        }
        .app-header-tools {
          flex: 1 1 auto;
          justify-content: flex-end;
          gap: 8px;
          overflow: hidden;
        }
        .app-header-wifi {
          min-width: 0;
          max-width: 220px;
          display: flex;
          flex: 0 1 auto;
          overflow: hidden;
        }
        .app-header-wifi > * {
          min-width: 0;
          max-width: 100%;
          overflow: hidden;
        }
        .app-header-wifi-tag {
          display: inline-flex !important;
          align-items: center;
          max-width: 100%;
          min-width: 0;
          overflow: hidden;
        }
        .app-header-wifi-tag .anticon {
          flex-shrink: 0;
        }
        .app-header-wifi-name {
          min-width: 0;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }
        .health-indicators {
          flex: 0 0 auto;
        }
        /* Dropdown.Button 自带 width:100%，会把整行撑满并把前面的标签挤扁。 */
        .app-header-tools > .app-header-diagnostics {
          flex: 0 0 auto;
          width: auto;
        }
        .app-content {
          padding: 24px;
          overflow: auto;
          display: flex;
          flex-direction: column;
          min-height: 0;
        }
        .app-content.execution-logs-content {
          overflow: hidden;
        }
        .app-content.settings-content {
          overflow: hidden;
          padding: 18px 22px;
        }
        .app-content.overview-content {
          padding: 14px 18px 14px;
          overflow: hidden;
        }
        .execution-logs-table,
        .execution-logs-table .ant-spin-nested-loading,
        .execution-logs-table .ant-spin-container {
          display: flex;
          flex-direction: column;
          min-height: 0;
          height: 100%;
        }
        .execution-logs-table .ant-spin-container {
          flex: 1;
        }
        .execution-logs-table .ant-table {
          flex: 1;
          min-height: 0;
          display: flex;
          flex-direction: column;
        }
        .execution-logs-table .ant-table-container {
          flex: 1;
          min-height: 0;
          display: flex;
          flex-direction: column;
        }
        .execution-logs-table .ant-table-body {
          flex: 1 1 0;
          min-height: 0;
          max-height: none !important;
          overflow-y: auto !important;
        }
        .execution-logs-table .ant-pagination {
          flex-shrink: 0;
        }
        .app-sider-bottom {
          padding: 8px;
          border-top: 1px solid rgba(255,255,255,0.08);
          display: flex;
          flex-direction: column;
          gap: 4px;
          flex-shrink: 0;
        }
        .app-sider.is-light .app-sider-bottom {
          border-top-color: var(--app-border, #E7E8E3);
        }
        .app-sider-bottom-btn {
          width: 100%;
          height: 36px;
          border: none;
          border-radius: 8px;
          background: transparent;
          color: rgba(255,255,255,0.65);
          display: flex;
          align-items: center;
          justify-content: center;
          gap: 10px;
          padding: 0;
          font-size: 13.5px;
          cursor: pointer;
          transition: background 0.15s, color 0.15s;
        }
        .app-sider.is-light .app-sider-bottom-btn {
          color: #4b5563;
        }
        .app-sider-bottom-btn.expanded {
          justify-content: space-between;
          padding: 0 12px;
        }
        .app-sider-bottom-btn:hover {
          color: #fff;
          background: rgba(255,255,255,0.08);
        }
        .app-sider.is-light .app-sider-bottom-btn:hover {
          color: #1a1d21;
          background: #f3f4f6;
        }
        .app-sider-bottom-btn.active {
          color: #fff;
          background: var(--app-primary, #1F5FFF);
        }
        .app-sider.is-light .app-sider-bottom-btn.active {
          color: var(--app-primary, #1F5FFF);
          background: var(--app-primary-soft, rgba(31,95,255,0.11));
          font-weight: 600;
        }
        .app-sider-bottom-btn.active-soft {
          color: #fff;
          background: var(--app-primary-soft, rgba(31,95,255,0.22));
        }
        .app-sider.is-light .app-sider-bottom-btn.active-soft {
          color: var(--app-primary, #1F5FFF);
          background: var(--app-primary-soft, rgba(31,95,255,0.11));
        }
        .app-sider-advanced-list {
          display: flex;
          flex-direction: column;
          gap: 2px;
          padding: 2px 0 4px 10px;
        }
        .app-sider-advanced-item {
          width: 100%;
          height: 32px;
          border: none;
          border-radius: 7px;
          background: transparent;
          color: rgba(255,255,255,0.62);
          display: flex;
          align-items: center;
          gap: 9px;
          padding: 0 10px;
          font-size: 13px;
          cursor: pointer;
          text-align: left;
          transition: background 0.15s, color 0.15s;
        }
        .app-sider.is-light .app-sider-advanced-item {
          color: #4b5563;
        }
        .app-sider-advanced-item:hover {
          color: #fff;
          background: rgba(255,255,255,0.08);
        }
        .app-sider.is-light .app-sider-advanced-item:hover {
          color: #1a1d21;
          background: #f3f4f6;
        }
        .app-sider-advanced-item.active {
          color: #fff;
          background: var(--app-primary, #1F5FFF);
        }
        .app-sider.is-light .app-sider-advanced-item.active {
          color: var(--app-primary, #1F5FFF);
          background: var(--app-primary-soft, rgba(31,95,255,0.11));
          font-weight: 600;
        }
        /* 顶栏运行模式触发器 & 极简视觉切换卡 */
        .app-header-mode-pill {
          height: 28px;
          padding: 0 10px 0 9px;
          border-radius: 8px;
          border: 1px solid rgba(15, 23, 42, 0.1);
          background: rgba(15, 23, 42, 0.035);
          color: #1f2937;
          font-size: 12.5px;
          font-weight: 500;
          display: inline-flex;
          align-items: center;
          gap: 6px;
          cursor: pointer;
          transition: background 0.14s, border-color 0.14s, color 0.14s;
          white-space: nowrap;
        }
        .app-header-mode-pill:hover {
          background: rgba(15, 23, 42, 0.07);
          border-color: rgba(15, 23, 42, 0.16);
          color: #0f172a;
        }
        .app-header-mode-dot {
          width: 6px;
          height: 6px;
          border-radius: 50%;
          background: #2563eb;
          box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.16);
          flex-shrink: 0;
        }
        .app-header-mode-pill.is-personal .app-header-mode-dot {
          background: #10b981;
          box-shadow: 0 0 0 2px rgba(16, 185, 129, 0.18);
        }
        .mode-picker-grid {
          display: grid;
          grid-template-columns: 1fr 1fr;
          gap: 12px;
          margin-top: 6px;
        }
        .mode-picker-card {
          position: relative;
          border: 1.5px solid #e5e7eb;
          border-radius: 12px;
          padding: 0;
          overflow: hidden;
          background: var(--app-surface, #ffffff);
          text-align: left;
          cursor: pointer;
          display: flex;
          flex-direction: column;
          transition: border-color 0.16s, box-shadow 0.16s, transform 0.12s;
        }
        .mode-picker-card:hover {
          border-color: #cbd5e1;
          transform: translateY(-1px);
          box-shadow: 0 8px 22px rgba(15, 23, 42, 0.07);
        }
        .mode-picker-card.active {
          border-color: #2563eb;
          box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
        }
        .mode-picker-card.is-personal.active {
          border-color: #10b981;
          box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.12);
        }
        .mode-picker-visual {
          height: 88px;
          background: #f8fafc;
          border-bottom: 1px solid #f1f5f9;
          display: flex;
          align-items: center;
          justify-content: center;
          position: relative;
          transition: background 0.16s;
        }
        .mode-picker-card.active .mode-picker-visual {
          background: linear-gradient(180deg, #eff6ff 0%, #f8fbff 100%);
          border-bottom-color: #dbeafe;
        }
        .mode-picker-card.is-personal.active .mode-picker-visual {
          background: linear-gradient(180deg, #ecfdf5 0%, #f6fefb 100%);
          border-bottom-color: #d1fae5;
        }
        .mode-picker-body {
          padding: 13px 14px 14px;
          display: flex;
          flex-direction: column;
          gap: 6px;
        }
        .mode-picker-head {
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 8px;
        }
        .mode-picker-title {
          font-size: 14.5px;
          font-weight: 650;
          letter-spacing: -0.01em;
          color: var(--app-text, #0f172a);
        }
        .mode-picker-tagline {
          font-size: 12px;
          color: var(--app-text-muted, #64748b);
          line-height: 1.35;
        }
        .mode-picker-tags {
          display: flex;
          flex-wrap: wrap;
          gap: 5px;
          margin-top: 4px;
        }
        .mode-picker-tag {
          font-size: 11px;
          line-height: 1;
          padding: 4px 7px;
          border-radius: 5px;
          background: #f3f4f6;
          color: #4b5563;
          font-weight: 500;
        }
        .mode-picker-card.active .mode-picker-tag {
          background: rgba(37, 99, 235, 0.08);
          color: #1d4ed8;
        }
        .mode-picker-card.is-personal.active .mode-picker-tag {
          background: rgba(16, 185, 129, 0.1);
          color: #047857;
        }
        .mode-picker-check {
          font-size: 15px;
          flex-shrink: 0;
        }
        .app-version {
          position: fixed;
          bottom: 4px;
          right: 8px;
          padding: 6px 10px;
          font-size: 11px;
          color: #BFBFBF;
          z-index: 1000;
          user-select: none;
          cursor: default;
        }
        @media (max-width: 520px) {
          .app-header {
            padding-inline: 8px !important;
          }
          .app-header-left {
            gap: 4px;
          }
          .app-header-left .ant-btn {
            width: 28px;
          }
          .app-header-tools {
            gap: 5px;
            overflow: hidden;
          }
          .app-header-wifi {
            max-width: 100px;
          }
          .health-indicators {
            gap: 4px !important;
            min-width: 0;
            overflow: hidden;
          }
          .health-indicators .health-tag {
            width: 28px;
            height: 24px;
            padding: 1px 0 !important;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            overflow: hidden;
            white-space: nowrap;
            font-size: 0 !important;
          }
          .health-indicators .health-tag .anticon {
            margin-inline-end: 0;
            font-size: 13px;
          }
          .app-header-tools > .ant-btn {
            width: 28px;
            padding-inline: 0;
          }
          .app-header-tools > .app-header-diagnostics {
            width: auto;
            padding-inline: 0;
          }
          .app-content {
            padding: 14px 12px;
          }
          .app-version {
            display: none;
          }
        }
        @media (max-width: 380px) {
          .app-header {
            padding-inline: 6px !important;
          }
          .app-header-tools {
            gap: 4px;
          }
          .health-indicators .health-tag {
            width: 25px;
          }
          .app-content {
            padding: 12px 10px;
          }
        }
        @media (max-width: 340px) {
          .app-sider.ant-layout-sider-collapsed {
            flex: 0 0 48px !important;
            max-width: 48px !important;
            min-width: 48px !important;
            width: 48px !important;
          }
          .app-sider .ant-menu-item {
            width: 40px;
            margin-inline: 4px;
            padding-inline: 0 !important;
            justify-content: center;
          }
          .app-sider .ant-menu-item .ant-menu-title-content {
            display: none;
          }
          .app-header {
            padding-inline: 4px !important;
          }
          .app-header-left .ant-btn,
          .app-header-tools > .ant-btn {
            width: 24px;
          }
          .app-header-tools > .app-header-diagnostics {
            width: auto;
          }
          .app-header-tools {
            gap: 3px;
          }
          .health-indicators {
            gap: 3px !important;
          }
          .health-indicators .health-tag {
            width: 22px;
            height: 22px;
          }
          .health-indicators .health-tag .anticon {
            font-size: 12px;
          }
          .app-content {
            padding: 10px 7px;
          }
        }
        @media (max-width: 640px) and (max-height: 640px) {
          .app-content {
            padding-top: 7px;
            padding-bottom: 7px;
          }
        }
      `}</style>
      <Sider
        className={`app-sider is-${resolvedMode}`}
        width={200}
        collapsedWidth={56}
        collapsed={collapsed}
        theme={resolvedMode}
        style={{ overflow: 'hidden' }}
      >
        <div
          style={{
            display: 'flex',
            flexDirection: 'column',
            height: '100%'
          }}
        >
          {/* 顶部 Logo 区 */}
          <div
            style={{
              height: 56,
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: collapsed ? 0 : '0 18px',
              justifyContent: collapsed ? 'center' : 'flex-start',
              color: resolvedMode === 'dark' ? '#fff' : '#1a1d21',
              flexShrink: 0,
              cursor: 'default'
            }}
          >
            <ThunderboltFilled style={{ color: 'var(--app-primary, #1F5FFF)', fontSize: 22 }} />
            {!collapsed && (
              <span style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>电力采集</span>
            )}
          </div>

          {/* 中间主导航：仅保留日常高频页面 */}
          <Menu
            theme={resolvedMode}
            mode="inline"
            selectedKeys={PRIMARY_NAV_ITEMS.some((item) => item.key === location.pathname) ? [location.pathname] : []}
            onClick={({ key }) => navigate(String(key))}
            items={PRIMARY_NAV_ITEMS.map(({ key, icon, label }) => ({ key, icon, label }))}
            style={{ flex: 1, minHeight: 0, overflowY: 'auto', borderInlineEnd: 'none' }}
          />

          {/* 底部：次级页面 + 设置 */}
          <div className="app-sider-bottom">
            {collapsed ? (
              <Dropdown
                placement="topLeft"
                trigger={['hover', 'click']}
                menu={{
                  selectedKeys: [location.pathname],
                  items: ADVANCED_NAV_ITEMS.map(({ key, icon, label }) => ({ key, icon, label })),
                  onClick: ({ key }) => navigate(String(key))
                }}
              >
                <button
                  type="button"
                  aria-label="更多功能"
                  className={`app-sider-bottom-btn${isAdvancedActive ? ' active' : ''}`}
                >
                  <ToolOutlined />
                </button>
              </Dropdown>
            ) : (
              <>
                <button
                  type="button"
                  className={`app-sider-bottom-btn expanded${isAdvancedActive && !advancedOpen ? ' active-soft' : ''}`}
                  onClick={() => setAdvancedOpen((v) => !v)}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10 }}>
                    <ToolOutlined />
                    <span>更多功能</span>
                  </span>
                  {advancedOpen ? <DownOutlined style={{ fontSize: 11 }} /> : <UpOutlined style={{ fontSize: 11 }} />}
                </button>
                {advancedOpen && (
                  <div className="app-sider-advanced-list">
                    {ADVANCED_NAV_ITEMS.map(({ key, icon, label }) => (
                      <button
                        key={key}
                        type="button"
                        className={`app-sider-advanced-item${location.pathname === key ? ' active' : ''}`}
                        onClick={() => navigate(key)}
                      >
                        {icon}
                        <span>{label}</span>
                      </button>
                    ))}
                  </div>
                )}
              </>
            )}

            {collapsed ? (
              <Tooltip title="系统设置" placement="right">
                <button
                  type="button"
                  aria-label="设置"
                  className={`app-sider-bottom-btn${isSettingsActive ? ' active' : ''}`}
                  onClick={() => navigate('/settings')}
                >
                  <SettingOutlined />
                </button>
              </Tooltip>
            ) : (
              <button
                type="button"
                className={`app-sider-bottom-btn expanded${isSettingsActive ? ' active' : ''}`}
                onClick={() => navigate('/settings')}
              >
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 10 }}>
                  <SettingOutlined />
                  <span>系统设置</span>
                </span>
              </button>
            )}
          </div>
        </div>
      </Sider>

      <Layout>
        <Header
          className="app-header"
        >
          <div className="app-header-left">
            <Button
              type="text"
              icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
              onClick={() => setCollapsed((c) => !c)}
            />
            <button
              type="button"
              className={`app-header-mode-pill${isPersonal ? ' is-personal' : ''}`}
              onClick={() => setModeModalOpen(true)}
            >
              <span className="app-header-mode-dot" />
              <span>{isPersonal ? '个人单机' : '公共值守'}</span>
              <DownOutlined style={{ fontSize: 9, opacity: 0.45 }} />
            </button>
          </div>
          <div className="app-header-tools">
            {!isPersonal && <HealthIndicators />}
            <Dropdown.Button
              className="app-header-diagnostics"
              loading={diagnosticsLoading}
              menu={{
                items: [{ key: 'logs', label: '打开日志目录' }],
                onClick: async () => {
                  try {
                    const { path } = await api.logPath()
                    window.api.openDir(path)
                  } catch {
                    message.error('无法获取日志路径')
                  }
                }
              }}
              onClick={async () => {
                setDiagnosticsLoading(true)
                try {
                  const settings = await settingsStore.load().catch(() => ({} as Record<string, string>))
                  const res = await api.downloadDiagnostics(settings.downloadDir || '', version)
                  message.success(`诊断包已保存: ${res.filename}`)
                  if (res.path) await window.api.revealFile(res.path)
                } catch (error: unknown) {
                  message.error('诊断包下载失败: ' + (error instanceof Error ? error.message : String(error)))
                } finally {
                  setDiagnosticsLoading(false)
                }
              }}
            >
              下载诊断包
            </Dropdown.Button>
          </div>
        </Header>
        <BrowserSessionPanel />
        <Content
          className={`app-content${location.pathname === '/execution-logs' ? ' execution-logs-content' : ''}${location.pathname === '/settings' ? ' settings-content' : ''}${location.pathname === '/' ? ' overview-content' : ''}`}
        >
          <Outlet />
        </Content>
      </Layout>

      <div className="app-version">
        <Tag color={releaseInfo?.channel === 'beta' ? 'orange' : 'green'}>{releaseInfo?.channelLabel || '...'}</Tag>
        v{version || '...'}
      </div>

      <Modal
        open={modeModalOpen}
        title="运行模式"
        footer={null}
        centered
        onCancel={() => { if (!modeSwitching) setModeModalOpen(false) }}
        width={472}
        destroyOnClose
      >
        <Spin spinning={modeSwitching}>
          <div className="mode-picker-grid">
            <button
              type="button"
              className={`mode-picker-card${!isPersonal ? ' active' : ''}`}
              onClick={() => { void handleSelectMode('workstation') }}
            >
              <div className="mode-picker-visual" aria-hidden="true">
                <svg width="112" height="58" viewBox="0 0 112 58" fill="none">
                  <rect
                    x="14" y="6" width="84" height="34" rx="6"
                    fill="#ffffff"
                    stroke={!isPersonal ? '#2563eb' : '#cbd5e1'}
                    strokeWidth="1.5"
                  />
                  <rect x="22" y="13" width="26" height="4" rx="2" fill={!isPersonal ? '#bfdbfe' : '#e2e8f0'} />
                  <rect x="22" y="21" width="18" height="4" rx="2" fill={!isPersonal ? '#dbeafe' : '#f1f5f9'} />
                  <rect x="22" y="29" width="22" height="4" rx="2" fill={!isPersonal ? '#dbeafe' : '#f1f5f9'} />
                  <circle cx="80" cy="23" r="9" stroke={!isPersonal ? '#dbeafe' : '#e2e8f0'} strokeWidth="2.5" />
                  <path
                    d="M80 14 A9 9 0 1 1 71.5 26"
                    stroke={!isPersonal ? '#2563eb' : '#94a3b8'}
                    strokeWidth="2.5"
                    strokeLinecap="round"
                  />
                  <rect
                    x="22" y="45" width="68" height="9" rx="4.5"
                    fill="#ffffff"
                    stroke={!isPersonal ? '#93c5fd' : '#cbd5e1'}
                    strokeWidth="1.2"
                  />
                  {[31, 41, 51, 61, 71, 81].map((cx) => (
                    <circle key={cx} cx={cx} cy="49.5" r="2.2" fill={!isPersonal ? '#2563eb' : '#94a3b8'} />
                  ))}
                </svg>
              </div>
              <div className="mode-picker-body">
                <div className="mode-picker-head">
                  <span className="mode-picker-title">公共值守</span>
                  {!isPersonal && <CheckCircleFilled className="mode-picker-check" style={{ color: '#2563eb' }} />}
                </div>
                <div className="mode-picker-tagline">值班电脑 · 自动维护</div>
                <div className="mode-picker-tags">
                  <span className="mode-picker-tag">六槽</span>
                  <span className="mode-picker-tag">定时</span>
                  <span className="mode-picker-tag">上传</span>
                </div>
              </div>
            </button>

            <button
              type="button"
              className={`mode-picker-card is-personal${isPersonal ? ' active' : ''}`}
              onClick={() => { void handleSelectMode('personal') }}
            >
              <div className="mode-picker-visual" aria-hidden="true">
                <svg width="112" height="58" viewBox="0 0 112 58" fill="none">
                  <rect
                    x="18" y="8" width="60" height="36" rx="5"
                    fill="#ffffff"
                    stroke={isPersonal ? '#10b981' : '#cbd5e1'}
                    strokeWidth="1.5"
                  />
                  <path
                    d="M11 46 H85 C85 48.8 82.8 51 80 51 H16 C13.2 51 11 48.8 11 46 Z"
                    fill={isPersonal ? '#a7f3d0' : '#e2e8f0'}
                  />
                  <circle cx="48" cy="26" r="9.5" fill={isPersonal ? '#d1fae5' : '#f1f5f9'} />
                  <path
                    d="M45.5 21.8 L52.8 26 L45.5 30.2 Z"
                    fill={isPersonal ? '#059669' : '#94a3b8'}
                  />
                  <rect
                    x="86" y="19" width="14" height="22" rx="4"
                    fill="#ffffff"
                    stroke={isPersonal ? '#10b981' : '#cbd5e1'}
                    strokeWidth="1.4"
                  />
                  <rect x="89.5" y="13" width="7" height="6" rx="1.2" fill={isPersonal ? '#6ee7b7' : '#cbd5e1'} />
                  <circle cx="93" cy="30" r="2" fill={isPersonal ? '#10b981' : '#94a3b8'} />
                </svg>
              </div>
              <div className="mode-picker-body">
                <div className="mode-picker-head">
                  <span className="mode-picker-title">个人单机</span>
                  {isPersonal && <CheckCircleFilled className="mode-picker-check" style={{ color: '#10b981' }} />}
                </div>
                <div className="mode-picker-tagline">随身电脑 · 手动按需</div>
                <div className="mode-picker-tags">
                  <span className="mode-picker-tag">手动任务</span>
                  <span className="mode-picker-tag">自检</span>
                  <span className="mode-picker-tag">模板</span>
                </div>
              </div>
            </button>
          </div>
        </Spin>
      </Modal>
    </Layout>
  )
}
