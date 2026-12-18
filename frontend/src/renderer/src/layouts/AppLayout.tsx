import BrowserSessionPanel from '../components/BrowserSessionPanel'
import { useEffect, useState } from 'react'
import { Outlet, useNavigate, useLocation } from 'react-router-dom'
import { Layout, Menu, Button, Tooltip, Tag, Dropdown } from 'antd'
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
  DownOutlined
} from '@ant-design/icons'
import HealthIndicators from '../components/HealthIndicators'
import { App } from 'antd'
import { api, settingsStore } from '../services/api'
import { appearanceStore, resolveThemeMode, type AppearanceConfig } from '../theme'
import type { ReleaseInfo } from '../../../preload/index.d'

const { Sider, Header, Content } = Layout

interface NavItem {
  key: string
  icon: JSX.Element
  label: string
}

const PRIMARY_NAV_ITEMS: NavItem[] = [
  { key: '/', icon: <AppstoreOutlined />, label: '数据总览' },
  { key: '/tasks', icon: <ScheduleOutlined />, label: '任务配置' },
  { key: '/execution-logs', icon: <FileTextOutlined />, label: '执行日志' },
]

const ADVANCED_NAV_ITEMS: NavItem[] = [
  { key: '/files', icon: <FolderOutlined />, label: '文件中心' },
  { key: '/indicators', icon: <CodeOutlined />, label: '指标配置' },
  { key: '/record-workshop', icon: <VideoCameraOutlined />, label: '录制工坊' },
]

export default function AppLayout(): JSX.Element {
  const navigate = useNavigate()
  const location = useLocation()
  const [collapsed, setCollapsed] = useState(true)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const isAdvancedActive = ADVANCED_NAV_ITEMS.some((item) => item.key === location.pathname)
  const isSettingsActive = location.pathname === '/settings'
  const [releaseInfo, setReleaseInfo] = useState<ReleaseInfo | null>(null)
  const version = releaseInfo?.version || ''
  const [diagnosticsLoading, setDiagnosticsLoading] = useState(false)
  const [appearance, setAppearance] = useState<AppearanceConfig>(() => appearanceStore.get())
  const [systemDark, setSystemDark] = useState<boolean>(() => resolveThemeMode('system') === 'dark')
  const { message } = App.useApp()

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

          {/* 底部：其余次级页面收纳在设置上方 */}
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
          </div>
          <div className="app-header-tools">
            <HealthIndicators />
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
    </Layout>
  )
}
