import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Alert, App as AntApp, Button, Input, Segmented, Slider, Space, Switch, Tag, Tooltip } from 'antd'
import {
  BellOutlined,
  CheckOutlined,
  CloseOutlined,
  CloudUploadOutlined,
  ControlOutlined,
  DatabaseOutlined,
  DragOutlined,
  EyeOutlined,
  FolderOpenOutlined,
  GlobalOutlined,
  InfoCircleOutlined,
  QuestionCircleOutlined,
  SaveOutlined,
  SearchOutlined,
  SlidersOutlined,
  SyncOutlined,
  ThunderboltOutlined,
  ToolOutlined,
  UndoOutlined,
  WifiOutlined
} from '@ant-design/icons'
import SiteSettings, { type SiteTab } from './SiteSettings'
import UploadProfilesPanel from '../components/UploadProfilesPanel'
import NotifySettingsPanel from '../components/NotifySettingsPanel'
import VersionCenterPanel from '../components/VersionCenterPanel'
import Workstation3DCard from '../components/Workstation3DCard'
import AdvancedOpsPanel from '../components/AdvancedOpsPanel'
import DirectoryTemplatesPanel from '../components/DirectoryTemplatesPanel'
import { settingsStore } from '../services/api'
import { useRunMode } from '../runMode'
import {
  appearanceStore,
  DEFAULT_APPEARANCE,
  PRIMARY_COLOR_PRESETS,
  RUN_GLOW_STYLE_OPTIONS,
  triggerRunGlowPreview,
  type AppearanceConfig,
  type GlobalComponentSize,
  type RunGlowStyle,
  type ThemeMode
} from '../theme'
import type { ReleaseInfo } from '../../../preload/index.d'
import './SiteSettings.css'
import './SettingsPage.css'

export type SettingsTabKey =
  | 'site'
  | 'upload'
  | 'notify'
  | 'templates'
  | 'basic'
  | 'about'
  | 'ops'
  | 'dual_nic'
  | 'workbench'
  | 'advanced'

export type PrimarySettingsTab = 'site' | 'dual_nic' | 'upload' | 'notify' | 'templates' | 'basic' | 'about' | 'ops'
export type OpsSubTab = 'workbench' | 'strategy' | 'maintenance'

const LAST_TAB_STORAGE_KEY = 'spider-gd:settings-last-tab-v2'
const LAST_OPS_SUB_STORAGE_KEY = 'spider-gd:settings-last-ops-sub-v2'

const PERSONAL_ALLOWED_TABS = new Set<PrimarySettingsTab>(['site', 'templates', 'basic', 'about'])

const VALID_PRIMARY_TABS = new Set<PrimarySettingsTab>([
  'site',
  'dual_nic',
  'upload',
  'notify',
  'templates',
  'basic',
  'about',
  'ops'
])

const VALID_OPS_SUBS = new Set<OpsSubTab>([
  'workbench',
  'strategy',
  'maintenance'
])

interface NavItemDef {
  key: PrimarySettingsTab
  label: string
  sub?: string
  opsTag?: boolean
  icon: ReactNode
  badgeBg: string
}

const USER_NAV_GROUPS: { title: string; items: NavItemDef[] }[] = [
  {
    title: '网络与采集',
    items: [
      {
        key: 'site',
        label: '站点与场站',
        sub: '站点登录 · 场站与随身 WiFi',
        icon: <GlobalOutlined />,
        badgeBg: 'linear-gradient(145deg, #2563eb, #1f5fff)'
      },
      {
        key: 'dual_nic',
        label: '双网卡分流',
        sub: '专网/外网网卡 · /32 路由',
        icon: <WifiOutlined />,
        badgeBg: 'linear-gradient(145deg, #10b981, #059669)'
      },
      {
        key: 'upload',
        label: '数据上传',
        sub: '上传接口 · 请求头与参数',
        icon: <CloudUploadOutlined />,
        badgeBg: 'linear-gradient(145deg, #0ea5e9, #0284c7)'
      },
      {
        key: 'notify',
        label: '通知推送',
        sub: '企微 · 钉钉 · 邮件告警',
        icon: <BellOutlined />,
        badgeBg: 'linear-gradient(145deg, #ff5e57, #ef4444)'
      }
    ]
  },
  {
    title: '偏好与版本',
    items: [
      {
        key: 'templates',
        label: '目录模板',
        sub: '导出与存储结构统一模板库',
        icon: <FolderOpenOutlined />,
        badgeBg: 'linear-gradient(145deg, #f59e0b, #d97706)'
      },
      {
        key: 'basic',
        label: '通用与外观',
        sub: '下载目录 · 主题 · 字号',
        icon: <SlidersOutlined />,
        badgeBg: 'linear-gradient(145deg, #6366f1, #4f46e5)'
      },
      {
        key: 'about',
        label: '版本与关于',
        sub: '检查更新 · 历史安装包',
        icon: <InfoCircleOutlined />,
        badgeBg: 'linear-gradient(145deg, #8e8e93, #64748b)'
      }
    ]
  }
]

const OPS_NAV_ITEM: NavItemDef = {
  key: 'ops',
  label: '运维中心',
  sub: '工作站 · 采集策略 · 备份',
  opsTag: true,
  icon: <ToolOutlined />,
  badgeBg: 'linear-gradient(145deg, #475569, #334155)'
}

interface SearchIndexEntry {
  title: string
  path: string
  keywords: string
  tab: PrimarySettingsTab
  opsSub?: OpsSubTab
  expandDeep?: boolean
}

const SEARCH_INDEX: SearchIndexEntry[] = [
  { title: '目标站点地址与登录方式', path: '站点与场站', keywords: '站点 url 地址 证书登录 密码登录 账号', tab: 'site' },
  { title: '默认证书密码', path: '站点与场站', keywords: '证书 密码 ukey 口令', tab: 'site' },
  { title: '多场站配置与随身 WiFi', path: '站点与场站', keywords: '场站 多场站 wifi ssid 证书单位 唤醒', tab: 'site' },
  { title: '数据上传接口与请求头', path: '数据上传', keywords: '上传 multipart url 请求头 header 参数 token wifi 网卡 网线 内网', tab: 'upload' },
  { title: '目录结构模板库（导出/存储结构）', path: '目录模板', keywords: '目录 模板 存储 结构 文件夹 打包 导出 拖拽', tab: 'templates' },
  { title: '邮箱（SMTP）告警通知', path: '通知推送', keywords: '邮箱 smtp 发信 收件人 qq 163 企业邮 授权码', tab: 'notify' },
  { title: '企业微信 / 钉钉群机器人', path: '通知推送', keywords: '企业微信 钉钉 webhook 机器人 告警 推送 加签', tab: 'notify' },
  { title: '下载目录与开机自启动', path: '通用与外观', keywords: '下载 目录 路径 开机 自启 启动 存储', tab: 'basic' },
  { title: '主题模式、强调色与字号', path: '通用与外观', keywords: '外观 主题 浅色 深色 暗黑 主题色 颜色 密度 紧凑 字号 字体', tab: 'basic' },
  { title: '运行边缘光效与动效样式', path: '通用与外观', keywords: '边缘 动效 流光 光效 极光 预览', tab: 'basic' },
  { title: '任务悬浮控制条（桌面置顶胶囊）', path: '通用与外观', keywords: '悬浮 胶囊 置顶 暂停 停止 拖拽 遮挡 控制条 悬浮窗 主窗口 默认位置 恢复默认位置', tab: 'basic' },
  { title: '当前版本、检查更新与历史包', path: '版本与关于', keywords: '版本 关于 更新 升级 下载 历史 发布日志', tab: 'about' },
  { title: '双网卡分流与专网路由', path: '双网卡分流', keywords: '双网卡 网卡 专网 外网 办公wifi 路由 /32 域名 切网 分流 断网 超时', tab: 'dual_nic' },
  { title: '硬件适配模式（自动 / 真实 / 纯软件）', path: '运维中心 · 硬件与工作站', keywords: '硬件模式 适配 纯软件 无硬件 真实硬件', tab: 'ops', opsSub: 'workbench' },
  { title: '硬件自检、UKey 检测与诊断包', path: '运维中心 · 硬件与工作站', keywords: '自检 ukey usb 诊断包 预览弹窗', tab: 'ops', opsSub: 'workbench' },
  { title: 'WifiRack 工作站联动与 3D 状态', path: '运维中心 · 硬件与工作站', keywords: '工作站 wifirack 串口 http token 认槽 3d 唤醒', tab: 'ops', opsSub: 'workbench' },
  { title: '补缺与续传（优先天数 / 补数上限 / 时长）', path: '运维中心 · 采集策略', keywords: '补缺 续传 优先天数 历史 补数 运行时长 顺序', tab: 'ops', opsSub: 'strategy' },
  { title: '自动上传边界（近期窗口）', path: '运维中心 · 采集策略', keywords: '上传边界 近期 跳过历史 窗口', tab: 'ops', opsSub: 'strategy' },
  { title: '夜间维护静默时段与收尾缓冲', path: '运维中心 · 采集策略', keywords: '夜间 维护 静默 时段 23:00 09:00 缓冲', tab: 'ops', opsSub: 'strategy' },
  { title: '无数据冷却、401 重登与登录策略', path: '运维中心 · 采集策略 · 底层参数', keywords: '冷却 无数据 空表 401 重登 会话 复用 排队超时', tab: 'ops', opsSub: 'strategy', expandDeep: true },
  { title: '存量文件指标别名（JSON）', path: '运维中心 · 采集策略 · 底层参数', keywords: '别名 json 指标 文件名 映射', tab: 'ops', opsSub: 'strategy', expandDeep: true },
  { title: '存量目录预检、冷却账本与清缓存', path: '运维中心 · 维护与备份', keywords: '存量 预检 冷却账本 缓存 体检 清理', tab: 'ops', opsSub: 'maintenance' },
  { title: '导出全量备份与导入配置', path: '运维中心 · 维护与备份', keywords: '备份 导出 导入 迁移 json 恢复', tab: 'ops', opsSub: 'maintenance' },
  { title: '恢复出厂设置', path: '运维中心 · 维护与备份', keywords: '出厂 重置 清空 危险', tab: 'ops', opsSub: 'maintenance' }
]

function resolveRouteState(
  rawTab: string | null,
  rawSub: string | null,
  defaultTab: SettingsTabKey
): { tab: PrimarySettingsTab; opsSub: OpsSubTab } {
  const storedTab = (() => {
    try {
      const v = window.localStorage.getItem(LAST_TAB_STORAGE_KEY) as PrimarySettingsTab | null
      return v && VALID_PRIMARY_TABS.has(v) ? v : null
    } catch {
      return null
    }
  })()

  const storedOpsSub = (() => {
    try {
      const v = window.localStorage.getItem(LAST_OPS_SUB_STORAGE_KEY) as OpsSubTab | null
      return v && VALID_OPS_SUBS.has(v) ? v : 'workbench'
    } catch {
      return 'workbench'
    }
  })()

  const subParam = rawSub && VALID_OPS_SUBS.has(rawSub as OpsSubTab) ? (rawSub as OpsSubTab) : storedOpsSub

  const effective = rawTab || storedTab || defaultTab
  if (effective === 'dual_nic' || (effective === 'ops' && rawSub === 'dual_nic')) {
    return { tab: 'dual_nic', opsSub: subParam }
  }
  if (effective === 'workbench') return { tab: 'ops', opsSub: 'workbench' }
  if (effective === 'advanced') return { tab: 'ops', opsSub: 'strategy' }
  if (VALID_PRIMARY_TABS.has(effective as PrimarySettingsTab)) {
    return { tab: effective as PrimarySettingsTab, opsSub: subParam }
  }
  return { tab: 'site', opsSub: subParam }
}

function GeneralAppearancePanel(): JSX.Element {
  const { message } = AntApp.useApp()
  const [appearance, setAppearance] = useState<AppearanceConfig>(() => appearanceStore.get())
  const [downloadDir, setDownloadDir] = useState('')
  const [autoLaunch, setAutoLaunch] = useState(true)
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [dirty, setDirty] = useState(false)
  const [saving, setSaving] = useState(false)
  const [resettingCapsulePos, setResettingCapsulePos] = useState(false)
  const baselineRef = useRef<{ downloadDir: string; autoLaunch: boolean }>({
    downloadDir: '',
    autoLaunch: true
  })

  useEffect(() => appearanceStore.subscribe(setAppearance), [])

  const isDefaultAppearance =
    appearance.mode === DEFAULT_APPEARANCE.mode &&
    appearance.primaryColor === DEFAULT_APPEARANCE.primaryColor &&
    appearance.componentSize === DEFAULT_APPEARANCE.componentSize &&
    appearance.fontSize === DEFAULT_APPEARANCE.fontSize &&
    appearance.runGlowEnabled === DEFAULT_APPEARANCE.runGlowEnabled &&
    appearance.runGlowStyle === DEFAULT_APPEARANCE.runGlowStyle &&
    appearance.floatingCapsuleEnabled === DEFAULT_APPEARANCE.floatingCapsuleEnabled

  const loadBasic = useCallback(async (): Promise<boolean> => {
    setLoadError('')
    setLoaded(false)
    try {
      const s = await settingsStore.reload()
      const dir = s.downloadDir || ''
      const launch = s.autoLaunch !== 'false'
      setDownloadDir(dir)
      setAutoLaunch(launch)
      baselineRef.current = { downloadDir: dir, autoLaunch: launch }
      setDirty(false)
      setLoaded(true)
      return true
    } catch (err: unknown) {
      setLoadError(err instanceof Error ? err.message : '读取基础设置失败')
      return false
    }
  }, [])

  useEffect(() => {
    void loadBasic()
    const onImported = (): void => { void loadBasic() }
    window.addEventListener('settings-imported', onImported)
    return () => window.removeEventListener('settings-imported', onImported)
  }, [loadBasic])

  const pickDir = async (): Promise<void> => {
    const picked = await window.api.pickDir()
    if (picked) {
      setDownloadDir(picked)
      setDirty(true)
    }
  }

  const resetCapsulePosition = async (): Promise<void> => {
    if (resettingCapsulePos) return
    setResettingCapsulePos(true)
    try {
      const ok = await window.api.resetFloatingCapsulePosition()
      if (ok === false) {
        message.warning('恢复默认位置失败，请稍后重试')
      } else {
        message.success('已恢复悬浮控制条默认位置')
      }
    } catch {
      message.error('恢复默认位置失败')
    } finally {
      setResettingCapsulePos(false)
    }
  }

  const saveBasic = async (): Promise<void> => {
    if (!loaded) return
    setSaving(true)
    try {
      const changed: Record<string, string> = {}
      if (downloadDir !== baselineRef.current.downloadDir) {
        changed.downloadDir = downloadDir
      }
      if (autoLaunch !== baselineRef.current.autoLaunch) {
        changed.autoLaunch = String(autoLaunch)
      }
      if (Object.keys(changed).length > 0) {
        await settingsStore.save(changed)
        await settingsStore.reload()
        baselineRef.current = { downloadDir, autoLaunch }
        window.dispatchEvent(new Event('settings-updated'))
      }
      setDirty(false)
      message.success('通用设置已保存')
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="settings-pane">
      <div className="apple-pane-header">
        <div className="apple-pane-header-row">
          <div className="apple-pane-title-line">
            <h2 className="apple-pane-title">通用与外观</h2>
            {dirty && <span className="site-pill dirty">未保存</span>}
          </div>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            disabled={!loaded || !dirty}
            loading={saving}
            onClick={() => { void saveBasic() }}
          >
            保存
          </Button>
        </div>
      </div>

      {loadError && (
        <Alert
          type="error"
          showIcon
          message="通用设置读取失败"
          description={loadError}
          action={<Button onClick={() => { void loadBasic() }}>重试</Button>}
        />
      )}

      {/* 1. 存储与启动 */}
      <section className="apple-section">
        <div className="apple-section-head">
          <span className="apple-section-title">本地存储与启动</span>
        </div>
        <div className="apple-group">
          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">下载目录</span>
            </div>
            <div className="apple-row-control is-wide">
              <Space.Compact style={{ width: '100%' }}>
                <Input value={downloadDir} readOnly placeholder="未设置" />
                <Button icon={<FolderOpenOutlined />} onClick={() => { void pickDir() }}>
                  更改…
                </Button>
              </Space.Compact>
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">开机自启动</span>
            </div>
            <div className="apple-row-control">
              <Switch
                checked={autoLaunch}
                checkedChildren="开"
                unCheckedChildren="关"
                onChange={(checked) => {
                  setAutoLaunch(checked)
                  setDirty(true)
                }}
              />
            </div>
          </div>
        </div>
      </section>

      {/* 2. 外观与显示（即时生效） */}
      <section className="apple-section">
        <div className="apple-section-head">
          <span className="apple-section-title">
            <span>外观与显示</span>
            <span className="apple-status-pill is-accent">即时生效</span>
          </span>
          <Button
            type="text"
            icon={<UndoOutlined />}
            disabled={isDefaultAppearance}
            onClick={() => {
              appearanceStore.reset()
              message.success('已恢复默认外观')
            }}
          >
            恢复默认
          </Button>
        </div>

        <div className="apple-group">
          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">主题模式</span>
            </div>
            <div className="apple-row-control">
              <Segmented
                value={appearance.mode}
                onChange={(val) => appearanceStore.set({ mode: val as ThemeMode })}
                options={[
                  { label: '浅色', value: 'light' },
                  { label: '深色', value: 'dark' },
                  { label: '跟随系统', value: 'system' }
                ]}
              />
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">强调色</span>
            </div>
            <div className="apple-row-control">
              <div className="appearance-swatch-row">
                {PRIMARY_COLOR_PRESETS.map((preset) => {
                  const active = appearance.primaryColor.toUpperCase() === preset.value.toUpperCase()
                  return (
                    <Tooltip key={preset.value} title={preset.name}>
                      <button
                        type="button"
                        aria-label={`主题色 ${preset.name}`}
                        className={`appearance-swatch${active ? ' active' : ''}`}
                        style={{ background: preset.value }}
                        onClick={() => appearanceStore.set({ primaryColor: preset.value })}
                      >
                        {active && <CheckOutlined />}
                      </button>
                    </Tooltip>
                  )
                })}
                <Tooltip title="自定义强调色">
                  <input
                    type="color"
                    aria-label="自定义主题色"
                    className="appearance-color-picker"
                    value={appearance.primaryColor}
                    onChange={(e) => appearanceStore.set({ primaryColor: e.target.value })}
                  />
                </Tooltip>
                <span className="mono" style={{ fontSize: 11.5, color: 'var(--apple-label-2)' }}>
                  {appearance.primaryColor}
                </span>
              </div>
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">界面密度</span>
            </div>
            <div className="apple-row-control">
              <Segmented
                value={appearance.componentSize}
                onChange={(val) => appearanceStore.set({ componentSize: val as GlobalComponentSize })}
                options={[
                  { label: '紧凑', value: 'small' },
                  { label: '标准', value: 'middle' },
                  { label: '宽松', value: 'large' }
                ]}
              />
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">
                <span>全局字号</span>
                <span className="apple-status-pill is-accent mono">{appearance.fontSize}px</span>
              </span>
            </div>
            <div className="apple-row-control" style={{ width: 220 }}>
              <div style={{ width: '100%', padding: '0 6px' }}>
                <Slider
                  min={12}
                  max={16}
                  step={1}
                  value={appearance.fontSize}
                  marks={{ 12: '12', 14: '14', 16: '16' }}
                  tooltip={{ formatter: (v) => `${v}px` }}
                  onChange={(val) => appearanceStore.set({ fontSize: Number(val) })}
                />
              </div>
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">
                <span>任务悬浮控制条</span>
                <Tooltip title="任务运行时若主窗口被浏览器等遮挡，会在桌面顶层显示可拖拽的悬浮胶囊（暂停 / 继续运行 / 跳过本站 / 停止任务），位置自动记住；关闭后仅在主窗口内显示底部控制条">
                  <QuestionCircleOutlined className="apple-tip-icon" />
                </Tooltip>
              </span>
            </div>
            <div className="apple-row-control">
              <Button
                icon={<DragOutlined />}
                loading={resettingCapsulePos}
                onClick={() => { void resetCapsulePosition() }}
              >
                恢复默认位置
              </Button>
              <Switch
                checked={appearance.floatingCapsuleEnabled}
                checkedChildren="开"
                unCheckedChildren="关"
                onChange={(checked) => appearanceStore.set({ floatingCapsuleEnabled: checked })}
              />
            </div>
          </div>

          <div className="apple-row">
            <div className="apple-row-label">
              <span className="apple-row-title">
                <span>运行边缘光效</span>
                <Tooltip title="自动采集运行时在窗口四周显示流光提示；暂停保持原色静止，400 熔断切红色警示；关闭仍保留底部控制栏">
                  <QuestionCircleOutlined className="apple-tip-icon" />
                </Tooltip>
              </span>
            </div>
            <div className="apple-row-control">
              <Button
                icon={<EyeOutlined />}
                disabled={!appearance.runGlowEnabled}
                onClick={() => triggerRunGlowPreview(3500)}
              >
                预览 3 秒
              </Button>
              <Switch
                checked={appearance.runGlowEnabled}
                checkedChildren="开"
                unCheckedChildren="关"
                onChange={(checked) => appearanceStore.set({ runGlowEnabled: checked })}
              />
            </div>
          </div>

          {appearance.runGlowEnabled && (
            <div className="apple-row">
              <div className="apple-row-label">
                <span className="apple-row-title">边缘光效样式</span>
              </div>
              <div className="apple-row-control">
                <div className="run-glow-style-row">
                  {RUN_GLOW_STYLE_OPTIONS.map((opt) => {
                    const active = appearance.runGlowStyle === opt.value
                    return (
                      <button
                        key={opt.value}
                        type="button"
                        className={`run-glow-style-pill${active ? ' active' : ''}`}
                        onClick={() => {
                          appearanceStore.set({ runGlowStyle: opt.value as RunGlowStyle })
                          triggerRunGlowPreview(2800)
                        }}
                      >
                        <span
                          className="run-glow-style-dot"
                          style={{
                            background: `linear-gradient(135deg, ${opt.swatches[0]}, ${opt.swatches[1]}, ${opt.swatches[2]})`
                          }}
                        />
                        <span>{opt.label}</span>
                      </button>
                    )
                  })}
                </div>
              </div>
            </div>
          )}
        </div>
      </section>
    </div>
  )
}

function AboutVersionsPanel(): JSX.Element {
  const { message } = AntApp.useApp()
  const [releaseInfo, setReleaseInfo] = useState<ReleaseInfo | null>(null)
  const [checking, setChecking] = useState(false)

  useEffect(() => {
    window.api.getReleaseInfo().then(setReleaseInfo).catch(() => {})
  }, [])

  return (
    <div className="settings-pane">
      <div className="apple-pane-header">
        <div className="apple-pane-header-row">
          <div className="apple-pane-title-line">
            <h2 className="apple-pane-title">版本与关于</h2>
          </div>
          <Button
            type="primary"
            icon={<SyncOutlined spin={checking} />}
            onClick={async () => {
              setChecking(true)
              try {
                const result = await window.api.checkUpdate()
                if (result.error) {
                  message.error('检查失败: ' + result.error)
                } else if (result.hasUpdate) {
                  message.info('发现新版本 v' + (result.version || '?'))
                } else {
                  message.success('已是最新版本')
                }
              } catch {
                message.error('检查更新失败')
              } finally {
                setChecking(false)
              }
            }}
          >
            检查更新
          </Button>
        </div>
      </div>

      <section className="apple-group">
        <div className="apple-about-hero">
          <div className="apple-about-brand">
            <span className="apple-about-appicon" aria-hidden="true">
              <ThunderboltOutlined />
            </span>
            <div style={{ minWidth: 0 }}>
              <div style={{ fontSize: 16, fontWeight: 650, color: 'var(--apple-label)' }}>
                {releaseInfo?.productName || '广东电力数据采集系统'}
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4, flexWrap: 'wrap' }}>
                <span className="mono" style={{ fontSize: 13, fontWeight: 600, color: 'var(--apple-label-2)' }}>
                  v{releaseInfo?.version || '...'}
                </span>
                {releaseInfo && (
                  <Tag bordered={false} color={releaseInfo.channel === 'beta' ? 'orange' : 'blue'} style={{ margin: 0 }}>
                    {releaseInfo.channelLabel}
                  </Tag>
                )}
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="apple-section">
        <div className="apple-group" style={{ padding: 16 }}>
          <VersionCenterPanel embeddedInAbout />
        </div>
      </section>
    </div>
  )
}

export default function SettingsPage({
  defaultTab = 'site'
}: {
  defaultTab?: SettingsTabKey
}): JSX.Element {
  const [searchParams, setSearchParams] = useSearchParams()
  const resolved = resolveRouteState(searchParams.get('tab'), searchParams.get('sub'), defaultTab)
  const activeTab = resolved.tab
  const activeOpsSub = resolved.opsSub

  const { isPersonal } = useRunMode()
  const [searchQuery, setSearchQuery] = useState('')
  const [expandDeepSignal, setExpandDeepSignal] = useState(0)

  const effectiveTab: PrimarySettingsTab =
    isPersonal && !PERSONAL_ALLOWED_TABS.has(activeTab) ? 'site' : activeTab

  const visibleNavGroups = useMemo(() => {
    if (!isPersonal) return USER_NAV_GROUPS
    return USER_NAV_GROUPS
      .map((group) => ({
        ...group,
        items: group.items
          .filter((it) => PERSONAL_ALLOWED_TABS.has(it.key))
          .map((it) =>
            it.key === 'site'
              ? { ...it, label: '站点配置', sub: '站点地址 · 登录方式' }
              : it
          )
      }))
      .filter((group) => group.items.length > 0)
  }, [isPersonal])

  const currentSiteTab: SiteTab | null =
    effectiveTab === 'site'
      ? 'site'
      : effectiveTab === 'dual_nic'
        ? 'dual_nic'
        : effectiveTab === 'ops' && activeOpsSub === 'workbench'
          ? 'workbench'
          : null

  const [lastSiteTab, setLastSiteTab] = useState<SiteTab>(currentSiteTab ?? 'site')
  const mainRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    if (currentSiteTab) setLastSiteTab(currentSiteTab)
  }, [currentSiteTab])

  useEffect(() => {
    try {
      window.localStorage.setItem(LAST_TAB_STORAGE_KEY, activeTab)
      window.localStorage.setItem(LAST_OPS_SUB_STORAGE_KEY, activeOpsSub)
    } catch {
      // ignore storage errors
    }
  }, [activeTab, activeOpsSub])

  useEffect(() => {
    if (mainRef.current) mainRef.current.scrollTop = 0
  }, [activeTab, activeOpsSub])

  const selectTab = (tab: PrimarySettingsTab, opsSub?: OpsSubTab, expandDeep = false): void => {
    const nextSub = opsSub ?? activeOpsSub
    if (tab === 'ops') {
      setSearchParams({ tab: 'ops', sub: nextSub }, { replace: true })
    } else {
      setSearchParams({ tab }, { replace: true })
    }
    if (expandDeep) {
      setExpandDeepSignal((n) => n + 1)
    } else {
      setExpandDeepSignal(0)
    }
  }

  const searchHits = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return []
    return SEARCH_INDEX.filter(
      (item) =>
        (!isPersonal || (PERSONAL_ALLOWED_TABS.has(item.tab) && !item.title.includes('多场站'))) &&
        (item.title.toLowerCase().includes(q) ||
          item.path.toLowerCase().includes(q) ||
          item.keywords.toLowerCase().includes(q))
    )
  }, [searchQuery, isPersonal])

  const renderNavItem = (item: NavItemDef): JSX.Element => {
    const active = effectiveTab === item.key
    return (
      <button
        key={item.key}
        type="button"
        aria-current={active ? 'page' : undefined}
        className={`settings-nav-item${active ? ' active' : ''}`}
        onClick={() => selectTab(item.key)}
      >
        <span className="settings-nav-badge" style={{ background: item.badgeBg }} aria-hidden="true">
          {item.icon}
        </span>
        <span className="settings-nav-text">
          <span className="settings-nav-title-row">
            <span className="settings-nav-label">{item.label}</span>
            {item.opsTag && <span className="settings-nav-ops-tag">运维</span>}
          </span>
          {item.sub && <span className="settings-nav-sub">{item.sub}</span>}
        </span>
      </button>
    )
  }

  const isOpsWorkbench = !isPersonal && effectiveTab === 'ops' && activeOpsSub === 'workbench'

  return (
    <div className="settings-shell">
      {/* 左侧栏：用户常用分类（上）+ 运维中心单入口（下）+ 顶部全局检索 */}
      <nav className="settings-nav" aria-label="设置分类">
        <div className="settings-search-wrap">
          <SearchOutlined className="settings-search-icon" />
          <input
            type="text"
            className="settings-search-input"
            value={searchQuery}
            placeholder="搜索设置项…"
            aria-label="搜索设置项"
            onChange={(e) => setSearchQuery(e.target.value)}
          />
          {searchQuery && (
            <button
              type="button"
              className="settings-search-clear"
              aria-label="清空搜索"
              onClick={() => setSearchQuery('')}
            >
              <CloseOutlined />
            </button>
          )}
        </div>

        {searchQuery.trim() ? (
          <div className="settings-search-results" role="list">
            {searchHits.length > 0 ? (
              searchHits.map((hit) => (
                <button
                  key={`${hit.tab}-${hit.opsSub || ''}-${hit.title}`}
                  type="button"
                  className="settings-search-hit"
                  onClick={() => {
                    selectTab(hit.tab, hit.opsSub, Boolean(hit.expandDeep))
                    setSearchQuery('')
                  }}
                >
                  <span className="settings-search-hit-title">{hit.title}</span>
                  <span className="settings-search-hit-path">{hit.path}</span>
                </button>
              ))
            ) : (
              <div className="settings-search-empty">未找到匹配的设置项</div>
            )}
          </div>
        ) : (
          <>
            {visibleNavGroups.map((group) => (
              <div key={group.title} className="settings-nav-section">
                <div className="settings-nav-group-label">{group.title}</div>
                <div className="settings-nav-items">
                  {group.items.map(renderNavItem)}
                </div>
              </div>
            ))}

            {!isPersonal && (
              <>
                <div className="settings-nav-divider" role="separator" />

                <div className="settings-nav-section">
                  <div className="settings-nav-group-label">运维与装机</div>
                  <div className="settings-nav-items">
                    {renderNavItem(OPS_NAV_ITEM)}
                  </div>
                </div>
              </>
            )}
          </>
        )}
      </nav>

      {/* 右侧内容区 */}
      <div ref={mainRef} className="settings-main">
        {/* 运维中心顶部统一导航条（仅在公共值守的运维中心显示） */}
        {!isPersonal && effectiveTab === 'ops' && (
          <div className="settings-pane" style={{ marginBottom: 18 }}>
            <div className="apple-pane-header">
              <div className="apple-pane-header-row">
                <div className="apple-pane-title-line">
                  <h2 className="apple-pane-title">运维中心</h2>
                  <span className="apple-status-pill">运维专用</span>
                </div>
              </div>
              <div className="ops-subbar">
                <Segmented
                  value={activeOpsSub}
                  onChange={(val) => selectTab('ops', val as OpsSubTab, false)}
                  options={[
                    { value: 'workbench', label: '硬件与工作站', icon: <ControlOutlined /> },
                    { value: 'strategy', label: '采集策略', icon: <SlidersOutlined /> },
                    { value: 'maintenance', label: '维护与备份', icon: <DatabaseOutlined /> }
                  ]}
                />
              </div>
            </div>
          </div>
        )}

        {/* SiteSettings 保持常驻挂载，防止切换标签时丢失站点/双网卡/工作站未保存编辑 */}
        <div
          style={{
            display: effectiveTab === 'site' || (!isPersonal && (effectiveTab === 'dual_nic' || isOpsWorkbench)) ? 'flex' : 'none',
            flexDirection: 'column',
            gap: 18,
            maxWidth: 860
          }}
        >
          <SiteSettings
            embeddedTab={currentSiteTab ?? lastSiteTab}
            opsEmbedded={isOpsWorkbench}
            onGoToSite={() => selectTab('site')}
          />
          {isOpsWorkbench && <Workstation3DCard />}
        </div>

        {!isPersonal && effectiveTab === 'upload' && <UploadProfilesPanel open pageMode />}
        {!isPersonal && effectiveTab === 'notify' && <NotifySettingsPanel />}
        {effectiveTab === 'templates' && <DirectoryTemplatesPanel />}
        {effectiveTab === 'basic' && <GeneralAppearancePanel />}
        {effectiveTab === 'about' && <AboutVersionsPanel />}

        {!isPersonal && effectiveTab === 'ops' && activeOpsSub === 'strategy' && (
          <div className="settings-pane">
            <AdvancedOpsPanel section="strategy" expandDeepSignal={expandDeepSignal} />
          </div>
        )}
        {!isPersonal && effectiveTab === 'ops' && activeOpsSub === 'maintenance' && (
          <div className="settings-pane">
            <AdvancedOpsPanel section="maintenance" />
          </div>
        )}
      </div>
    </div>
  )
}
