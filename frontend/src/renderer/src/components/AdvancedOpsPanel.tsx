import { useCallback, useEffect, useState } from 'react'
import {
  Alert,
  App as AntApp,
  Button,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Tooltip
} from 'antd'
import {
  ClockCircleOutlined,
  CloudUploadOutlined,
  DatabaseOutlined,
  DeleteOutlined,
  ExportOutlined,
  FileSearchOutlined,
  ImportOutlined,
  MoonOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
  RightOutlined,
  SaveOutlined,
  SettingOutlined,
  UndoOutlined,
  WarningOutlined
} from '@ant-design/icons'
import {
  api,
  type GapCooldownItem,
  type MaintenanceWindowStatus,
  type RuntimeOpsConfig,
  type StockScanResult
} from '../services/api'

const FALLBACK_CONFIG: RuntimeOpsConfig = {
  gapHotDays: 7,
  gapMaxHistoricalDays: 15,
  gapMaxRunMinutes: 60,
  gapDateOrder: 'desc',
  autoUploadSkipHistorical: true,
  autoUploadRecentDays: 7,
  maintenanceWindowEnabled: true,
  maintenanceWindowStart: '23:00',
  maintenanceWindowEnd: '09:00',
  maintenanceLeadMinutes: 5,
  gapNoDataRecentCooldownHours: 4,
  gapNoDataConfirmAgeDays: 14,
  gapNoDataConfirmAttempts: 2,
  gapEmptyFileConfirmAttempts: 3,
  hardwareMode: 'auto',
  browserAuthPolicy: 'reuse_only',
  scheduledLeaseTimeoutMinutes: 30,
  auth401MaxRelogin: 1,
  indicatorFileAliases: '{}'
}

export type OpsPanelSection = 'all' | 'strategy' | 'maintenance'

const STRATEGY_KEYS: ReadonlyArray<keyof RuntimeOpsConfig> = [
  'gapHotDays',
  'gapMaxHistoricalDays',
  'gapMaxRunMinutes',
  'gapDateOrder',
  'autoUploadSkipHistorical',
  'autoUploadRecentDays',
  'maintenanceWindowEnabled',
  'maintenanceWindowStart',
  'maintenanceWindowEnd',
  'maintenanceLeadMinutes',
  'gapNoDataRecentCooldownHours',
  'gapNoDataConfirmAgeDays',
  'gapNoDataConfirmAttempts',
  'gapEmptyFileConfirmAttempts',
  'browserAuthPolicy',
  'scheduledLeaseTimeoutMinutes',
  'auth401MaxRelogin',
  'indicatorFileAliases'
]

function Tip({ text }: { text: string }): JSX.Element {
  return (
    <Tooltip title={text}>
      <QuestionCircleOutlined className="apple-tip-icon" />
    </Tooltip>
  )
}

export default function AdvancedOpsPanel({
  section = 'all',
  expandDeepSignal = 0
}: {
  section?: OpsPanelSection
  expandDeepSignal?: number
}): JSX.Element {
  const { message } = AntApp.useApp()
  const [config, setConfig] = useState<RuntimeOpsConfig>(FALLBACK_CONFIG)
  const [baseline, setBaseline] = useState<RuntimeOpsConfig>(FALLBACK_CONFIG)
  const [mwStatus, setMwStatus] = useState<MaintenanceWindowStatus | null>(null)
  const [cacheCount, setCacheCount] = useState(0)
  const [cooldownCount, setCooldownCount] = useState(0)
  const [confirmedNoDataCount, setConfirmedNoDataCount] = useState(0)
  const [loading, setLoading] = useState(true)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [clearingCache, setClearingCache] = useState(false)
  const [factoryResetting, setFactoryResetting] = useState(false)
  const [deepOpen, setDeepOpen] = useState(expandDeepSignal > 0)

  const [cooldownModalOpen, setCooldownModalOpen] = useState(false)
  const [cooldownLoading, setCooldownLoading] = useState(false)
  const [cooldownItems, setCooldownItems] = useState<GapCooldownItem[]>([])

  const [stockModalOpen, setStockModalOpen] = useState(false)
  const [stockLoading, setStockLoading] = useState(false)
  const [stockResult, setStockResult] = useState<StockScanResult | null>(null)

  useEffect(() => {
    if (expandDeepSignal > 0) setDeepOpen(true)
  }, [expandDeepSignal])

  const changedPatch: Partial<RuntimeOpsConfig> = {}
  for (const key of STRATEGY_KEYS) {
    if (config[key] !== baseline[key]) {
      ;(changedPatch as Record<string, unknown>)[key] = config[key]
    }
  }
  const dirty = Object.keys(changedPatch).length > 0

  const loadOps = useCallback(async () => {
    setLoading(true)
    setLoadError('')
    try {
      const res = await api.getOpsConfig()
      setConfig(res.config)
      setBaseline(res.config)
      setMwStatus(res.maintenance_status)
      setCacheCount(res.cache_count)
      setCooldownCount(res.cooldown_count)
      setConfirmedNoDataCount(res.confirmed_no_data_count)
    } catch (err: unknown) {
      setLoadError(err instanceof Error ? err.message : '读取运维配置失败')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadOps()
    const onImported = (): void => { void loadOps() }
    window.addEventListener('settings-imported', onImported)
    return () => window.removeEventListener('settings-imported', onImported)
  }, [loadOps])

  const patchField = <K extends keyof RuntimeOpsConfig>(key: K, value: RuntimeOpsConfig[K]): void => {
    setConfig((prev) => ({ ...prev, [key]: value }))
  }

  const handleSave = async (): Promise<void> => {
    const aliasText = (config.indicatorFileAliases || '').trim()
    if (aliasText) {
      try {
        const parsed = JSON.parse(aliasText)
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          message.error('存量文件别名映射须为 JSON 对象')
          return
        }
      } catch {
        message.error('存量文件别名映射 JSON 格式错误')
        return
      }
    }

    if (!dirty) return
    setSaving(true)
    try {
      const res = await api.updateOpsConfig(changedPatch)
      setConfig(res.config)
      setBaseline(res.config)
      setMwStatus(res.maintenance_status)
      message.success('采集策略已保存并热生效')
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setSaving(false)
    }
  }

  const handleReset = async (): Promise<void> => {
    setResetting(true)
    try {
      const res = await api.resetOpsConfig()
      setConfig(res.config)
      setBaseline(res.config)
      setMwStatus(res.maintenance_status)
      message.success('已恢复默认策略参数')
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '恢复默认失败')
    } finally {
      setResetting(false)
    }
  }

  const handleClearCache = async (): Promise<void> => {
    setClearingCache(true)
    try {
      const res = await api.clearOverviewCache()
      setCacheCount(0)
      message.success(`已清空 ${res.removed} 条体检缓存`)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '清空缓存失败')
    } finally {
      setClearingCache(false)
    }
  }

  const openCooldownModal = async (): Promise<void> => {
    setCooldownModalOpen(true)
    setCooldownLoading(true)
    try {
      const res = await api.listOverviewCooldowns()
      setCooldownItems(res.items || [])
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '读取冷却账本失败')
    } finally {
      setCooldownLoading(false)
    }
  }

  const removeOneCooldown = async (row: GapCooldownItem): Promise<void> => {
    try {
      await api.clearOverviewCooldowns({
        scope_id: row.scope_id,
        indicator_id: row.indicator_id,
        period: row.period
      })
      setCooldownItems((prev) =>
        prev.filter((x) => !(x.scope_id === row.scope_id && x.indicator_id === row.indicator_id && x.period === row.period))
      )
      setCooldownCount((n) => Math.max(0, n - 1))
      if (row.confirmed) setConfirmedNoDataCount((n) => Math.max(0, n - 1))
      message.success(`已恢复 ${row.indicator_id} (${row.period})`)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '解除失败')
    }
  }

  const clearAllCooldowns = async (): Promise<void> => {
    try {
      const res = await api.clearOverviewCooldowns()
      setCooldownItems([])
      setCooldownCount(0)
      setConfirmedNoDataCount(0)
      message.success(`已清空 ${res.removed} 条冷却记录`)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '清空失败')
    }
  }

  const runStockScan = async (): Promise<void> => {
    setStockModalOpen(true)
    setStockLoading(true)
    setStockResult(null)
    try {
      const res = await api.runOverviewStockScan(90)
      setStockResult(res)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '存量目录预检失败')
    } finally {
      setStockLoading(false)
    }
  }

  const handleExportBackup = async (): Promise<void> => {
    try {
      const data = await api.exportAllData()
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `spider-gd-backup-${new Date().toISOString().slice(0, 10)}.json`
      a.click()
      URL.revokeObjectURL(url)
      message.success('全量备份已导出')
    } catch (e: unknown) {
      message.error('导出失败: ' + (e instanceof Error ? e.message : String(e)))
    }
  }

  const handleImportBackup = (): void => {
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = '.json'
    input.onchange = async () => {
      const file = input.files?.[0]
      if (!file) return
      try {
        const text = await file.text()
        const data = JSON.parse(text)
        const res = await api.importAllData(data)
        window.dispatchEvent(new Event('settings-imported'))
        window.dispatchEvent(new Event('settings-updated'))
        const migrationWarning = res.warnings?.length ? '；' + res.warnings.join('; ') : ''
        if (res.errors?.length) {
          message.warning('部分数据导入失败: ' + res.errors.join('; ') + migrationWarning)
        } else if (res.warnings?.length) {
          message.warning(`导入完成: ${res.imported?.join(', ') || ''}` + migrationWarning)
        } else {
          message.success(`导入完成: ${res.imported?.join(', ') || ''}`)
        }
      } catch (e: unknown) {
        message.error('导入失败: ' + (e instanceof Error ? e.message : String(e)))
      }
    }
    input.click()
  }

  const handleFactoryReset = (): void => {
    Modal.confirm({
      title: '恢复出厂设置',
      content: '将清空所有设置、任务、工作流和路由规则。此操作不可撤销，建议先导出全量备份。',
      okText: '确认重置',
      cancelText: '取消',
      okType: 'danger',
      onOk: async () => {
        setFactoryResetting(true)
        try {
          const res = await api.factoryReset()
          message.success(res.message || '已恢复出厂设置，请重启生效')
        } catch (e: unknown) {
          message.error('重置失败: ' + (e instanceof Error ? e.message : String(e)))
        } finally {
          setFactoryResetting(false)
        }
      }
    })
  }

  const mwPillClass = !mwStatus
    ? ''
    : mwStatus.blocked
      ? 'is-warn'
      : mwStatus.enabled
        ? 'is-ok'
        : ''

  const mwPillText = !mwStatus
    ? '读取中…'
    : !mwStatus.enabled
      ? '夜间静默已关闭'
      : mwStatus.in_window
        ? `维护静默中 ${mwStatus.window}`
        : mwStatus.near_window
          ? `${mwStatus.minutes_until_start} 分钟后进入静默 ${mwStatus.window}`
          : `可采 · 静默 ${mwStatus.window}`

  const showStrategy = section === 'all' || section === 'strategy'
  const showMaintenance = section === 'all' || section === 'maintenance'

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      {loadError && (
        <Alert
          type="error"
          showIcon
          message="读取运维参数失败"
          description={loadError}
          action={<Button onClick={() => void loadOps()}>重试</Button>}
        />
      )}

      {/* ==================== 采集策略 ==================== */}
      {showStrategy && (
        <>
          <div className="ops-sub-actions">
            <Space size={8} wrap>
              <span className={`apple-status-pill ${mwPillClass}`}>
                <MoonOutlined />
                <span>{mwPillText}</span>
              </span>
              {dirty && <span className="site-pill dirty">未保存</span>}
            </Space>
            <Space size={8} wrap>
              <Button icon={<ReloadOutlined spin={loading} />} onClick={() => void loadOps()}>
                刷新
              </Button>
              <Popconfirm
                title="恢复全部采集策略参数到默认值？"
                okText="恢复默认"
                cancelText="取消"
                onConfirm={() => void handleReset()}
              >
                <Button icon={<UndoOutlined />} loading={resetting}>
                  恢复默认
                </Button>
              </Popconfirm>
              <Button
                type="primary"
                icon={<SaveOutlined />}
                loading={saving}
                disabled={!dirty || loading}
                onClick={() => void handleSave()}
              >
                保存
              </Button>
            </Space>
          </div>

          {/* 1. 补缺与续传 */}
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">
                <ClockCircleOutlined />
                <span>补缺与续传</span>
              </span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>近期优先天数</span>
                    <Tip text="按各指标自身水位线（如 D-2 / D-1 / D+1）倒推 N 天，优先于历史回填补齐" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <InputNumber
                    min={1}
                    max={60}
                    value={config.gapHotDays}
                    onChange={(v) => patchField('gapHotDays', Number(v ?? 7))}
                    addonAfter="天"
                    style={{ width: 140 }}
                  />
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>单次历史补数上限</span>
                    <Tip text="每次自动任务每指标最多回填的历史天数，0 表示不限制" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <InputNumber
                    min={0}
                    max={365}
                    value={config.gapMaxHistoricalDays}
                    onChange={(v) => patchField('gapMaxHistoricalDays', Number(v ?? 15))}
                    addonAfter="天 / 指标"
                    style={{ width: 168 }}
                  />
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>单次最长运行时长</span>
                    <Tip text="达到上限后在当前日期结束后安全停机，下次自动接续" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <InputNumber
                    min={5}
                    max={360}
                    value={config.gapMaxRunMinutes}
                    onChange={(v) => patchField('gapMaxRunMinutes', Number(v ?? 60))}
                    addonAfter="分钟"
                    style={{ width: 150 }}
                  />
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">缺口采集顺序</span>
                </div>
                <div className="apple-row-control">
                  <Segmented
                    value={config.gapDateOrder}
                    onChange={(val) => patchField('gapDateOrder', val as 'desc' | 'asc')}
                    options={[
                      { label: '从新到旧', value: 'desc' },
                      { label: '从旧到新', value: 'asc' }
                    ]}
                  />
                </div>
              </div>
            </div>
          </section>

          {/* 2. 自动上传边界 */}
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">
                <CloudUploadOutlined />
                <span>自动上传边界</span>
              </span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>仅自动上传近期数据</span>
                    <Tip text="开启后跳过历史补旧与本地存量，仅自动上传近期日常数据；历史文件可在数据总览手动补传" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Switch
                    checked={config.autoUploadSkipHistorical}
                    checkedChildren="开"
                    unCheckedChildren="关"
                    onChange={(checked) => patchField('autoUploadSkipHistorical', checked)}
                  />
                </div>
              </div>

              <div className={`apple-row${config.autoUploadSkipHistorical ? '' : ' is-disabled'}`}>
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>近期上传窗口</span>
                    <Tip text="按各指标自身水位线（如 D-2）倒推 N 天，早于该窗口的新下载文件不自动上传" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <InputNumber
                    min={1}
                    max={90}
                    disabled={!config.autoUploadSkipHistorical}
                    value={config.autoUploadRecentDays}
                    onChange={(v) => patchField('autoUploadRecentDays', Number(v ?? 7))}
                    addonAfter="天内"
                    style={{ width: 150 }}
                  />
                </div>
              </div>
            </div>
          </section>

          {/* 3. 夜间维护静默 */}
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">
                <MoonOutlined />
                <span>夜间维护静默</span>
              </span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>启用夜间静默窗口</span>
                    <Tip text="时段内跳过定时任务，运行中任务在安全点自动收尾停机" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Switch
                    checked={config.maintenanceWindowEnabled}
                    checkedChildren="开"
                    unCheckedChildren="关"
                    onChange={(checked) => patchField('maintenanceWindowEnabled', checked)}
                  />
                </div>
              </div>

              <div className={`apple-row${config.maintenanceWindowEnabled ? '' : ' is-disabled'}`}>
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>静默时段</span>
                    <Tip text="24 小时制（HH:MM），支持跨午夜" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Space size={8} align="center">
                    <Input
                      value={config.maintenanceWindowStart}
                      disabled={!config.maintenanceWindowEnabled}
                      onChange={(e) => patchField('maintenanceWindowStart', e.target.value)}
                      placeholder="23:00"
                      className="mono"
                      style={{ width: 88, textAlign: 'center' }}
                    />
                    <span style={{ fontSize: 12, color: 'var(--apple-label-2)' }}>至</span>
                    <Input
                      value={config.maintenanceWindowEnd}
                      disabled={!config.maintenanceWindowEnabled}
                      onChange={(e) => patchField('maintenanceWindowEnd', e.target.value)}
                      placeholder="09:00"
                      className="mono"
                      style={{ width: 88, textAlign: 'center' }}
                    />
                  </Space>
                </div>
              </div>

              <div className={`apple-row${config.maintenanceWindowEnabled ? '' : ' is-disabled'}`}>
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>提前收尾缓冲</span>
                    <Tip text="距离静默开始不足该分钟数时，不再开启新日期或新指标" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <InputNumber
                    min={0}
                    max={60}
                    disabled={!config.maintenanceWindowEnabled}
                    value={config.maintenanceLeadMinutes}
                    onChange={(v) => patchField('maintenanceLeadMinutes', Number(v ?? 5))}
                    addonAfter="分钟"
                    style={{ width: 150 }}
                  />
                </div>
              </div>
            </div>
          </section>

          {/* 4. 渐进披露：无数据冷却与底层参数（默认折叠） */}
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">
                <SettingOutlined />
                <span>底层参数与无数据冷却</span>
              </span>
            </div>
            <div className="apple-group">
              <button
                type="button"
                className="apple-disclosure-trigger"
                aria-expanded={deepOpen}
                onClick={() => setDeepOpen((v) => !v)}
              >
                <span className="apple-row-title">
                  <span>冷却判定、会话重试与存量别名映射</span>
                  <span className="apple-status-pill">8 项</span>
                </span>
                <Space size={6}>
                  <span style={{ fontSize: 12, color: 'var(--apple-label-2)' }}>{deepOpen ? '收起' : '展开'}</span>
                  <RightOutlined className={`apple-disclosure-chevron${deepOpen ? ' is-open' : ''}`} />
                </Space>
              </button>

              {deepOpen && (
                <div className="apple-disclosure-body">
                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>近期无数据冷却</span>
                        <Tip text="近期日期返回无数据后，间隔 N 小时再自动重试" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={1}
                        max={72}
                        value={config.gapNoDataRecentCooldownHours}
                        onChange={(v) => patchField('gapNoDataRecentCooldownHours', Number(v ?? 4))}
                        addonAfter="小时"
                        style={{ width: 150 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>老日期判定天数</span>
                        <Tip text="早于该天数的历史日期在达到确认次数后不再自动重试；本地补入有效文件自动解除" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={1}
                        max={180}
                        value={config.gapNoDataConfirmAgeDays}
                        onChange={(v) => patchField('gapNoDataConfirmAgeDays', Number(v ?? 14))}
                        addonAfter="天前"
                        style={{ width: 150 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>无数据确认次数</span>
                        <Tip text="老日期连续返回无数据达到此次数后标记为已确认无数据" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={1}
                        max={10}
                        value={config.gapNoDataConfirmAttempts}
                        onChange={(v) => patchField('gapNoDataConfirmAttempts', Number(v ?? 2))}
                        addonAfter="次"
                        style={{ width: 140 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>空表确认次数</span>
                        <Tip text="老日期连续导出空表达到此次数后标记为已确认无数据" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={1}
                        max={10}
                        value={config.gapEmptyFileConfirmAttempts}
                        onChange={(v) => patchField('gapEmptyFileConfirmAttempts', Number(v ?? 3))}
                        addonAfter="次"
                        style={{ width: 140 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>浏览器登录策略</span>
                        <Tip text="优先复用会话仅在登录失效或跨站时重新登录" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <Select
                        value={config.browserAuthPolicy}
                        onChange={(v) => patchField('browserAuthPolicy', v)}
                        style={{ width: 190 }}
                        options={[
                          { value: 'reuse_only', label: '优先复用会话' },
                          { value: 'auto_login', label: '允许自动登录' },
                          { value: 'manual', label: '仅人工登录' }
                        ]}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>硬件排队超时</span>
                        <Tip text="硬件被占用时，后续定时任务最多等待的分钟数" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={1}
                        max={180}
                        value={config.scheduledLeaseTimeoutMinutes}
                        onChange={(v) => patchField('scheduledLeaseTimeoutMinutes', Number(v ?? 30))}
                        addonAfter="分钟"
                        style={{ width: 150 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>401 自动重登上限</span>
                        <Tip text="执行途中返回 HTTP 401 时单指标自动清会话重登的最大次数，0 为禁用" />
                      </span>
                    </div>
                    <div className="apple-row-control">
                      <InputNumber
                        min={0}
                        max={3}
                        value={config.auth401MaxRelogin}
                        onChange={(v) => patchField('auth401MaxRelogin', Number(v ?? 1))}
                        addonAfter="次"
                        style={{ width: 140 }}
                      />
                    </div>
                  </div>

                  <div className="apple-row is-stack">
                    <div className="apple-row-label">
                      <span className="apple-row-title">
                        <span>存量文件指标别名（JSON）</span>
                        <Tip text='存量文件名与指标名不一致时配置关键词映射，格式：{"指标名": ["别名1", "别名2"]}' />
                      </span>
                    </div>
                    <Input.TextArea
                      rows={3}
                      className="mono"
                      value={config.indicatorFileAliases}
                      onChange={(e) => patchField('indicatorFileAliases', e.target.value)}
                      placeholder="{}"
                    />
                  </div>
                </div>
              )}
            </div>
          </section>
        </>
      )}

      {/* ==================== 维护与备份 ==================== */}
      {showMaintenance && (
        <>
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">
                <DatabaseOutlined />
                <span>运行缓存与存量诊断</span>
              </span>
              <Button size="small" type="text" icon={<ReloadOutlined spin={loading} />} onClick={() => void loadOps()}>
                刷新计数
              </Button>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>存量目录预检</span>
                    <Tip text="扫描下载目录近 90 天文件，排查空表、损坏或未识别命名" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Button icon={<FileSearchOutlined />} onClick={() => void runStockScan()}>
                    开始预检
                  </Button>
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>无数据冷却账本</span>
                    <Tip text="查看被临时冷却或已确认无数据的日期，可逐条解除恢复补采" />
                    <span className="apple-status-pill">
                      {cooldownCount} 条{confirmedNoDataCount > 0 ? ` · 无数据 ${confirmedNoDataCount}` : ''}
                    </span>
                  </span>
                </div>
                <div className="apple-row-control">
                  <Button icon={<DatabaseOutlined />} onClick={() => void openCooldownModal()}>
                    查看账本
                  </Button>
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>本地文件体检缓存</span>
                    <Tip text="手动替换本地 Excel 文件后若数据总览状态未更新，可清空缓存重新体检" />
                    <span className="apple-status-pill">已缓存 {cacheCount} 条</span>
                  </span>
                </div>
                <div className="apple-row-control">
                  <Popconfirm
                    title="清空本地文件体检缓存？"
                    okText="清空"
                    cancelText="取消"
                    onConfirm={() => void handleClearCache()}
                  >
                    <Button loading={clearingCache}>清空缓存</Button>
                  </Popconfirm>
                </div>
              </div>
            </div>
          </section>

          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">配置备份与迁移</span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>导出全量备份</span>
                    <Tip text="将全部站点配置、任务计划、上传目标、工作流与路由规则导出为 JSON" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Button icon={<ExportOutlined />} onClick={() => void handleExportBackup()}>
                    导出备份
                  </Button>
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>导入配置备份</span>
                    <Tip text="从历史导出的 JSON 备份恢复环境配置或迁移至新机器" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Button icon={<ImportOutlined />} onClick={handleImportBackup}>
                    导入备份
                  </Button>
                </div>
              </div>
            </div>
          </section>

          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title" style={{ color: '#dc2626' }}>
                <WarningOutlined />
                <span>危险操作</span>
              </span>
            </div>
            <div className="apple-group is-danger">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>恢复出厂设置</span>
                    <Tip text="清空所有设置、任务、工作流和路由规则，不可撤销，建议先导出全量备份" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Button
                    danger
                    icon={<WarningOutlined />}
                    loading={factoryResetting}
                    onClick={handleFactoryReset}
                  >
                    恢复出厂设置
                  </Button>
                </div>
              </div>
            </div>
          </section>
        </>
      )}

      {/* 冷却账本弹窗 */}
      <Modal
        open={cooldownModalOpen}
        onCancel={() => setCooldownModalOpen(false)}
        title={`冷却账本（${cooldownItems.length}）`}
        width={760}
        footer={
          <Space>
            <Popconfirm
              title="清空全部冷却记录？"
              okText="清空"
              cancelText="取消"
              onConfirm={() => void clearAllCooldowns()}
            >
              <Button danger disabled={cooldownItems.length === 0}>
                全部清空
              </Button>
            </Popconfirm>
            <Button type="primary" onClick={() => setCooldownModalOpen(false)}>
              关闭
            </Button>
          </Space>
        }
      >
        <Table<GapCooldownItem>
          size="small"
          loading={cooldownLoading}
          dataSource={cooldownItems}
          rowKey={(r) => `${r.scope_id}|${r.indicator_id}|${r.period}`}
          pagination={{ pageSize: 8 }}
          locale={{ emptyText: '暂无记录' }}
          columns={[
            { title: '范围', dataIndex: 'scope_id', width: 110 },
            { title: '指标', dataIndex: 'indicator_id', ellipsis: true },
            { title: '日期', dataIndex: 'period', width: 105 },
            {
              title: '状态',
              width: 115,
              render: (_, r) =>
                r.confirmed ? (
                  <Tag color="default">已确认无数据</Tag>
                ) : (
                  <Tag color="orange">冷却中 ({r.attempts}次)</Tag>
                )
            },
            { title: '原因', dataIndex: 'reason', ellipsis: true },
            {
              title: '操作',
              width: 112,
              render: (_, r) => (
                <Button
                  type="link"
                  size="small"
                  style={{ padding: 0 }}
                  icon={<DeleteOutlined />}
                  onClick={() => void removeOneCooldown(r)}
                >
                  恢复补采
                </Button>
              )
            }
          ]}
        />
      </Modal>

      {/* 存量目录预检弹窗 */}
      <Modal
        open={stockModalOpen}
        onCancel={() => setStockModalOpen(false)}
        title="存量目录预检"
        width={760}
        footer={
          <Button type="primary" onClick={() => setStockModalOpen(false)}>
            关闭
          </Button>
        }
      >
        {stockLoading ? (
          <div style={{ padding: '24px 0', textAlign: 'center', color: 'var(--app-text-secondary, #64748b)' }}>
            正在扫描…
          </div>
        ) : stockResult ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            <Alert
              type="info"
              showIcon
              message={`${stockResult.download_dir || '未配置'}（近 ${stockResult.scan_days} 天，共 ${stockResult.total_files} 个文件）`}
              description={`已到位 ${stockResult.matched_ok_count} · 空表/损坏 ${stockResult.matched_bad_count} · 未识别 ${stockResult.unmatched_count}`}
            />
            {stockResult.unmatched_sample.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>未识别文件</div>
                <Table
                  size="small"
                  pagination={{ pageSize: 5 }}
                  dataSource={stockResult.unmatched_sample}
                  rowKey={(r) => r.rel_path}
                  columns={[
                    { title: '文件名', dataIndex: 'file_name', ellipsis: true },
                    { title: '日期', dataIndex: 'date', width: 105, render: (v: string) => v || '—' },
                    { title: '原因', dataIndex: 'reason', ellipsis: true }
                  ]}
                />
              </div>
            )}
            {stockResult.matched_bad_sample.length > 0 && (
              <div>
                <div style={{ fontWeight: 600, marginBottom: 6 }}>体检异常文件</div>
                <Table
                  size="small"
                  pagination={{ pageSize: 5 }}
                  dataSource={stockResult.matched_bad_sample}
                  rowKey={(r) => r.file_path}
                  columns={[
                    { title: '指标', dataIndex: 'indicator', ellipsis: true },
                    { title: '日期', dataIndex: 'period', width: 100 },
                    { title: '文件名', dataIndex: 'file_name', ellipsis: true },
                    { title: '结果', dataIndex: 'summary', ellipsis: true }
                  ]}
                />
              </div>
            )}
          </div>
        ) : null}
      </Modal>
    </div>
  )
}
