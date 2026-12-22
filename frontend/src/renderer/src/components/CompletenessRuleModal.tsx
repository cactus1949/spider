import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  App as AntApp,
  Button,
  Checkbox,
  Empty,
  Input,
  Modal,
  Popconfirm,
  Segmented,
  Select,
  Space,
  Spin,
  Switch,
  Tooltip
} from 'antd'
import {
  CheckCircleFilled,
  CloseCircleFilled,
  DeleteOutlined,
  ExclamationCircleFilled,
  FileExcelOutlined,
  FolderOpenOutlined,
  PlusOutlined,
  ReloadOutlined,
  ThunderboltOutlined,
  UndoOutlined
} from '@ant-design/icons'
import {
  api,
  type CompletenessInspectResponse,
  type CompletenessMetricInspect,
  type CompletenessRule,
  type CompletenessSheetInspect,
  type CompletenessSheetRule,
  type ExcelSheetLayout,
  type SheetCheckMode,
  type SheetMetricMode
} from '../services/api'
import './CompletenessRuleModal.css'

export interface CompletenessRuleModalProps {
  open: boolean
  indicatorId: string
  indicatorLabel: string
  initialFilePath?: string
  onCancel: () => void
  onSaved?: (saved: { indicator: string; rule: CompletenessRule; isDefault: boolean }) => void
}

const DEFAULT_RULE: CompletenessRule = {
  version: 1,
  default_sheet_mode: 'required',
  sheets: []
}

const LAYOUT_SHORT: Record<ExcelSheetLayout, string> = {
  auto: '自动',
  table_cols: '竖表',
  time_matrix_rows: '时间矩阵',
  kv_blocks: '键值块',
  single_col: '单列文本'
}

const LAYOUT_FULL: Record<ExcelSheetLayout, string> = {
  auto: '自动识别',
  table_cols: '标准竖表（按列）',
  time_matrix_rows: '时间横轴表（按行）',
  kv_blocks: '键值块（Label:Value）',
  single_col: '单列文本'
}

const MODE_LABEL: Record<SheetCheckMode, string> = {
  required: '必检',
  optional: '事件型',
  ignore: '忽略'
}

function makeDefaultSheetRule(pattern: string, defaultMode: SheetCheckMode): CompletenessSheetRule {
  return {
    pattern,
    mode: defaultMode,
    layout: 'auto',
    metric_mode: 'exclude',
    required_metrics: [],
    ignore_metrics: [],
    allow_zero_metrics: [],
    allow_zero_default: null
  }
}

function isSheetRuleTrivial(sr: CompletenessSheetRule, defaultMode: SheetCheckMode): boolean {
  return (
    sr.mode === defaultMode &&
    sr.layout === 'auto' &&
    sr.metric_mode === 'exclude' &&
    sr.required_metrics.length === 0 &&
    sr.ignore_metrics.length === 0 &&
    sr.allow_zero_metrics.length === 0 &&
    sr.allow_zero_default === null
  )
}

export function describeCompletenessRule(rule?: CompletenessRule | null): string {
  if (!rule) return '默认自动识别'
  const count = rule.sheets?.length || 0
  if (count === 0 && (!rule.default_sheet_mode || rule.default_sheet_mode === 'required')) {
    return '默认自动识别'
  }
  if (count === 0) {
    return `默认${MODE_LABEL[rule.default_sheet_mode] || rule.default_sheet_mode}`
  }
  return `已定制 ${count} 条规则`
}

export default function CompletenessRuleModal({
  open,
  indicatorId,
  indicatorLabel,
  initialFilePath,
  onCancel,
  onSaved
}: CompletenessRuleModalProps): JSX.Element {
  const { message } = AntApp.useApp()

  const [loadingInit, setLoadingInit] = useState(false)
  const [inspecting, setInspecting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [rule, setRule] = useState<CompletenessRule>(DEFAULT_RULE)
  const [samplePath, setSamplePath] = useState('')
  const [latestSample, setLatestSample] = useState('')
  const [inspectResult, setInspectResult] = useState<CompletenessInspectResponse | null>(null)
  const [inspectError, setInspectError] = useState('')

  const [sheetFilter, setSheetFilter] = useState<'all' | 'bad' | 'configured'>('all')
  const [selectedKey, setSelectedKey] = useState<string>('')
  const [metricSearch, setMetricSearch] = useState('')
  const [onlyBadMetrics, setOnlyBadMetrics] = useState(false)
  const [newMetricInput, setNewMetricInput] = useState('')
  const [addingPattern, setAddingPattern] = useState(false)
  const [newPatternValue, setNewPatternValue] = useState('*')

  const inspectSeqRef = useRef(0)

  const runLiveInspect = useCallback(
    async (filePath: string, draftRule: CompletenessRule, autoSelectFirst = false) => {
      const target = filePath.trim()
      if (!target) {
        setInspectResult(null)
        setInspectError('')
        return
      }
      const seq = ++inspectSeqRef.current
      setInspecting(true)
      setInspectError('')
      try {
        const res = await api.inspectCompletenessSample({
          file_path: target,
          indicator: indicatorId,
          label: indicatorLabel,
          rule: draftRule
        })
        if (seq !== inspectSeqRef.current) return
        setInspectResult(res)
        if (autoSelectFirst && res.sheets_detail.length > 0) {
          const firstBad = res.sheets_detail.find((s) => s.status === 'partial' || s.status === 'empty')
          setSelectedKey(firstBad ? firstBad.normalized_name : res.sheets_detail[0].normalized_name)
        }
      } catch (err: unknown) {
        if (seq !== inspectSeqRef.current) return
        setInspectResult(null)
        setInspectError(err instanceof Error ? err.message : '解析 Excel 样本失败')
      } finally {
        if (seq === inspectSeqRef.current) setInspecting(false)
      }
    },
    [indicatorId, indicatorLabel]
  )

  useEffect(() => {
    if (!open || !indicatorId) return
    let cancelled = false
    setLoadingInit(true)
    setInspectResult(null)
    setInspectError('')
    setSheetFilter('all')
    setMetricSearch('')
    setOnlyBadMetrics(false)
    setAddingPattern(false)

    void (async () => {
      try {
        const info = await api.getCompletenessRule(indicatorId, indicatorLabel)
        if (cancelled) return
        const loadedRule = info.rule || DEFAULT_RULE
        setRule(loadedRule)
        setLatestSample(info.latest_sample || '')

        const preferredPath =
          initialFilePath && initialFilePath.toLowerCase().endsWith('.xlsx')
            ? initialFilePath
            : info.latest_sample || ''
        setSamplePath(preferredPath)

        if (preferredPath) {
          await runLiveInspect(preferredPath, loadedRule, true)
        } else if (loadedRule.sheets.length > 0) {
          setSelectedKey(`rule::${loadedRule.sheets[0].pattern}`)
        } else {
          setSelectedKey('')
        }
      } catch (err: unknown) {
        if (!cancelled) {
          message.error(err instanceof Error ? err.message : '读取体检规则失败')
        }
      } finally {
        if (!cancelled) setLoadingInit(false)
      }
    })()

    return () => {
      cancelled = true
    }
  }, [open, indicatorId, indicatorLabel, initialFilePath, message, runLiveInspect])

  const updateRule = useCallback(
    (updater: (prev: CompletenessRule) => CompletenessRule) => {
      setRule((prev) => {
        const next = updater(prev)
        if (samplePath) {
          void runLiveInspect(samplePath, next, false)
        }
        return next
      })
    },
    [runLiveInspect, samplePath]
  )

  const upsertSheetRule = useCallback(
    (pattern: string, mutator: (sr: CompletenessSheetRule) => CompletenessSheetRule) => {
      updateRule((prev) => {
        const existing = prev.sheets.find((s) => s.pattern === pattern)
        const base = existing || makeDefaultSheetRule(pattern, prev.default_sheet_mode)
        const updated = mutator(base)
        const isWildcard = /[*?[\]]/.test(pattern)
        let nextSheets: CompletenessSheetRule[]
        if (!isWildcard && isSheetRuleTrivial(updated, prev.default_sheet_mode)) {
          nextSheets = prev.sheets.filter((s) => s.pattern !== pattern)
        } else if (existing) {
          nextSheets = prev.sheets.map((s) => (s.pattern === pattern ? updated : s))
        } else {
          nextSheets = [...prev.sheets, updated]
        }
        return { ...prev, sheets: nextSheets }
      })
    },
    [updateRule]
  )

  const handlePickSample = async () => {
    if (window.api?.pickFilePath) {
      const picked = await window.api.pickFilePath([{ name: 'Excel 工作簿', extensions: ['xlsx'] }])
      if (!picked) return
      setSamplePath(picked)
      setSheetFilter('all')
      await runLiveInspect(picked, rule, true)
    } else {
      message.info('当前为浏览器模式，可直接粘贴本机 .xlsx 完整路径加载')
    }
  }

  const zeroRowRequiredSheets = useMemo(() => {
    if (!inspectResult) return []
    return inspectResult.sheets_detail.filter((s) => s.data_rows === 0 && s.mode === 'required')
  }, [inspectResult])

  const handleMarkZeroRowsOptional = () => {
    if (zeroRowRequiredSheets.length === 0) return
    const patterns = Array.from(new Set(zeroRowRequiredSheets.map((s) => s.normalized_name)))
    updateRule((prev) => {
      const map = new Map(prev.sheets.map((s) => [s.pattern, s]))
      for (const pat of patterns) {
        const cur = map.get(pat) || makeDefaultSheetRule(pat, prev.default_sheet_mode)
        map.set(pat, { ...cur, mode: 'optional' })
      }
      return { ...prev, sheets: Array.from(map.values()) }
    })
    message.success(`已将 ${patterns.length} 个 0 行 Sheet 设为「事件型」`)
  }

  const looksLikeDynamicUnitSheets = useMemo(() => {
    if (!inspectResult || inspectResult.sheets_detail.length < 2) return false
    const hasWildcard = rule.sheets.some((s) => s.pattern === '*')
    if (hasWildcard) return false
    const sigs = inspectResult.sheets_detail.map((s) => s.metrics.map((m) => m.key).join('|'))
    return sigs[0].length > 0 && sigs.every((sig) => sig === sigs[0])
  }, [inspectResult, rule.sheets])

  const handleCreateWildcardAll = () => {
    updateRule((prev) => {
      if (prev.sheets.some((s) => s.pattern === '*')) return prev
      return {
        ...prev,
        sheets: [...prev.sheets, makeDefaultSheetRule('*', prev.default_sheet_mode)]
      }
    })
    setSelectedKey('rule::*')
    message.success('已创建通配规则「*」，勾选将统一作用于所有 Sheet')
  }

  const handleAddCustomPattern = () => {
    const pat = newPatternValue.trim()
    if (!pat) return
    updateRule((prev) => {
      if (prev.sheets.some((s) => s.pattern === pat)) return prev
      return {
        ...prev,
        sheets: [...prev.sheets, makeDefaultSheetRule(pat, prev.default_sheet_mode)]
      }
    })
    setSelectedKey(`rule::${pat}`)
    setAddingPattern(false)
    setNewPatternValue('*')
  }

  const handleResetAll = () => {
    updateRule(() => DEFAULT_RULE)
    message.success('已恢复默认自动识别规则（点击保存生效）')
  }

  const handleSave = async () => {
    setSaving(true)
    try {
      const res = await api.saveCompletenessRule(indicatorId, rule)
      message.success(res.is_default ? '已恢复为默认自动识别，缓存已刷新' : '体检规则已保存，首页将立即刷新')
      onSaved?.({ indicator: indicatorId, rule: res.rule, isDefault: res.is_default })
      onCancel()
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '保存体检规则失败')
    } finally {
      setSaving(false)
    }
  }

  const isRuleSelection = selectedKey.startsWith('rule::')
  const activePattern = useMemo(
    () => (isRuleSelection ? selectedKey.slice('rule::'.length) : selectedKey),
    [isRuleSelection, selectedKey]
  )

  const activeSampleSheet: CompletenessSheetInspect | null = useMemo(() => {
    if (!inspectResult || !activePattern) return null
    if (isRuleSelection) {
      return (
        inspectResult.sheets_detail.find((s) => s.matched_pattern === activePattern) ||
        inspectResult.sheets_detail[0] ||
        null
      )
    }
    return inspectResult.sheets_detail.find((s) => s.normalized_name === activePattern) || null
  }, [inspectResult, activePattern, isRuleSelection])

  const activeSheetRule: CompletenessSheetRule = useMemo(() => {
    const exact = rule.sheets.find((s) => s.pattern === activePattern)
    if (exact) return exact
    if (activeSampleSheet?.matched_pattern) {
      const matched = rule.sheets.find((s) => s.pattern === activeSampleSheet.matched_pattern)
      if (matched) return { ...matched, pattern: activePattern }
    }
    return makeDefaultSheetRule(activePattern || '*', rule.default_sheet_mode)
  }, [rule.sheets, rule.default_sheet_mode, activePattern, activeSampleSheet])

  const extraRulePatterns = useMemo(() => {
    const sampleNorms = new Set((inspectResult?.sheets_detail || []).map((s) => s.normalized_name))
    return rule.sheets.filter((sr) => /[*?[\]]/.test(sr.pattern) || !sampleNorms.has(sr.pattern))
  }, [inspectResult, rule.sheets])

  const filteredSampleSheets = useMemo(() => {
    const list = inspectResult?.sheets_detail || []
    if (sheetFilter === 'bad') return list.filter((s) => s.status === 'partial' || s.status === 'empty')
    if (sheetFilter === 'configured') return list.filter((s) => Boolean(s.matched_pattern))
    return list
  }, [inspectResult, sheetFilter])

  const badSheetCount = useMemo(
    () => (inspectResult?.sheets_detail || []).filter((s) => s.status === 'partial' || s.status === 'empty').length,
    [inspectResult]
  )

  const configuredSheetCount = useMemo(
    () => (inspectResult?.sheets_detail || []).filter((s) => Boolean(s.matched_pattern)).length,
    [inspectResult]
  )

  const visibleMetrics: CompletenessMetricInspect[] = useMemo(() => {
    const base = activeSampleSheet?.metrics || []
    const q = metricSearch.trim().toLowerCase()
    return base.filter((m) => {
      if (onlyBadMetrics && m.passed && m.raw_state === 'ok') return false
      if (q && !m.key.toLowerCase().includes(q) && !(m.group || '').toLowerCase().includes(q)) return false
      return true
    })
  }, [activeSampleSheet, metricSearch, onlyBadMetrics])

  const setMetricPolicyExclude = (metricKey: string, nextPolicy: 'check' | 'allow_zero' | 'ignore') => {
    const pat = isRuleSelection ? activePattern : activeSampleSheet?.normalized_name || activePattern
    if (!pat) return
    upsertSheetRule(pat, (sr) => {
      const ignore = sr.ignore_metrics.filter((k) => k !== metricKey)
      const allowZero = sr.allow_zero_metrics.filter((k) => k !== metricKey)
      if (nextPolicy === 'ignore') ignore.push(metricKey)
      if (nextPolicy === 'allow_zero') allowZero.push(metricKey)
      return { ...sr, metric_mode: 'exclude', ignore_metrics: ignore, allow_zero_metrics: allowZero }
    })
  }

  const toggleRequireOnlyMetric = (metricKey: string, checked: boolean) => {
    const pat = isRuleSelection ? activePattern : activeSampleSheet?.normalized_name || activePattern
    if (!pat) return
    upsertSheetRule(pat, (sr) => {
      const req = checked
        ? Array.from(new Set([...sr.required_metrics, metricKey]))
        : sr.required_metrics.filter((k) => k !== metricKey)
      return { ...sr, metric_mode: 'require_only', required_metrics: req }
    })
  }

  const toggleAllowZeroInRequireOnly = (metricKey: string, allow: boolean) => {
    const pat = isRuleSelection ? activePattern : activeSampleSheet?.normalized_name || activePattern
    if (!pat) return
    upsertSheetRule(pat, (sr) => {
      const az = allow
        ? Array.from(new Set([...sr.allow_zero_metrics, metricKey]))
        : sr.allow_zero_metrics.filter((k) => k !== metricKey)
      return { ...sr, allow_zero_metrics: az }
    })
  }

  const handleBulkFixSheetMetrics = (kind: 'ignore_empty' | 'allow_zero') => {
    if (!activeSampleSheet) return
    const pat = isRuleSelection ? activePattern : activeSampleSheet.normalized_name
    const targets = activeSampleSheet.metrics
      .filter((m) =>
        kind === 'ignore_empty'
          ? !m.passed && (m.raw_state === 'empty' || m.raw_state === 'missing')
          : !m.passed && m.raw_state === 'zero'
      )
      .map((m) => m.key)
    if (targets.length === 0) return
    upsertSheetRule(pat, (sr) => {
      if (kind === 'ignore_empty') {
        return {
          ...sr,
          metric_mode: 'exclude',
          ignore_metrics: Array.from(new Set([...sr.ignore_metrics, ...targets]))
        }
      }
      return { ...sr, allow_zero_metrics: Array.from(new Set([...sr.allow_zero_metrics, ...targets])) }
    })
  }

  const handleAddManualRequiredMetric = () => {
    const key = newMetricInput.trim()
    if (!key) return
    const pat = isRuleSelection ? activePattern : activeSampleSheet?.normalized_name || activePattern
    if (!pat) return
    upsertSheetRule(pat, (sr) => ({
      ...sr,
      metric_mode: 'require_only',
      required_metrics: Array.from(new Set([...sr.required_metrics, key]))
    }))
    setNewMetricInput('')
  }

  const removeManualRequiredMetric = (metricKey: string) => {
    const pat = isRuleSelection ? activePattern : activeSampleSheet?.normalized_name || activePattern
    if (!pat) return
    upsertSheetRule(pat, (sr) => ({
      ...sr,
      required_metrics: sr.required_metrics.filter((k) => k !== metricKey),
      allow_zero_metrics: sr.allow_zero_metrics.filter((k) => k !== metricKey)
    }))
  }

  const failedEmptyCount = useMemo(
    () =>
      (activeSampleSheet?.metrics || []).filter(
        (m) => !m.passed && (m.raw_state === 'empty' || m.raw_state === 'missing')
      ).length,
    [activeSampleSheet]
  )
  const failedZeroCount = useMemo(
    () => (activeSampleSheet?.metrics || []).filter((m) => !m.passed && m.raw_state === 'zero').length,
    [activeSampleSheet]
  )

  const hasCustomRule = rule.sheets.length > 0 || rule.default_sheet_mode !== 'required'
  const sampleFileName = samplePath ? samplePath.split(/[\\/]/).pop() || samplePath : ''

  return (
    <Modal
      className="crm-modal"
      open={open}
      centered
      width={1020}
      destroyOnClose={false}
      onCancel={onCancel}
      title={
        <div className="crm-title-wrap">
          <span className="crm-title-icon">
            <FileExcelOutlined />
          </span>
          <div className="crm-title-text">
            <span className="crm-title-main">Excel 体检规则</span>
            <span className="crm-title-sub">{indicatorLabel}</span>
          </div>
          <span className={`crm-title-pill${hasCustomRule ? ' is-custom' : ''}`}>
            {describeCompletenessRule(rule)}
          </span>
        </div>
      }
      footer={
        <div className="crm-footer">
          <div className="crm-footer-left">
            <Popconfirm
              title="恢复为默认自动识别规则？"
              onConfirm={handleResetAll}
              okText="恢复"
              cancelText="取消"
            >
              <Button type="text" size="small" icon={<UndoOutlined />} disabled={!hasCustomRule}>
                恢复默认
              </Button>
            </Popconfirm>
            <span className="crm-footer-hint">自动剥离 Sheet 日期后缀 · 仅作用于 .xlsx</span>
          </div>
          <Space size={8}>
            <Button onClick={onCancel}>取消</Button>
            <Button type="primary" loading={saving} onClick={() => void handleSave()}>
              保存并刷新
            </Button>
          </Space>
        </div>
      }
    >
      <Spin spinning={loadingInit}>
        {/* 单行紧凑状态 + 样本条 */}
        <div
          className={`crm-strip${
            inspectError ? ' is-empty' : inspectResult ? ` is-${inspectResult.status}` : ''
          }`}
        >
          <div className="crm-strip-left">
            {inspectError ? (
              <>
                <span className="crm-verdict-chip empty">
                  <CloseCircleFilled /> 解析失败
                </span>
                <span className="crm-strip-summary" title={inspectError}>{inspectError}</span>
              </>
            ) : inspectResult ? (
              <>
                <span className={`crm-verdict-chip ${inspectResult.status}`}>
                  {inspectResult.status === 'ok' ? (
                    <><CheckCircleFilled /> 完整到位</>
                  ) : inspectResult.status === 'partial' ? (
                    <><ExclamationCircleFilled /> 部分有数</>
                  ) : (
                    <><CloseCircleFilled /> 空表头 / 全 0</>
                  )}
                </span>
                <span
                  className="crm-strip-summary"
                  title={inspectResult.summary || ''}
                >
                  {inspecting
                    ? '正在重算判定…'
                    : inspectResult.summary ||
                      `${inspectResult.total_sheets} 个 Sheet 全部合格` +
                        (inspectResult.optional_empty_sheets > 0 ? ` · ${inspectResult.optional_empty_sheets} 个事件型放过` : '') +
                        (inspectResult.ignored_sheets > 0 ? ` · ${inspectResult.ignored_sheets} 个已忽略` : '')}
                </span>
              </>
            ) : (
              <span className="crm-strip-summary" style={{ color: '#8a9099' }}>
                请选择一份本地 .xlsx 样本，实时预览体检结果
              </span>
            )}
          </div>

          <div className="crm-strip-right">
            {zeroRowRequiredSheets.length > 0 && (
              <Tooltip title="将当前 0 行表头的 Sheet 一次性设为「事件型」，无事件不报错，有数据时仍正常体检">
                <Button
                  size="small"
                  type="primary"
                  ghost
                  className="crm-quick-btn"
                  icon={<ThunderboltOutlined />}
                  onClick={handleMarkZeroRowsOptional}
                >
                  {zeroRowRequiredSheets.length} 个 0 行设事件型
                </Button>
              </Tooltip>
            )}
            {looksLikeDynamicUnitSheets && (
              <Tooltip title="多个 Sheet 列头相同，建议用通配规则「*」一次配完">
                <Button
                  size="small"
                  type="primary"
                  ghost
                  className="crm-quick-btn"
                  icon={<ThunderboltOutlined />}
                  onClick={handleCreateWildcardAll}
                >
                  用 * 统一管理
                </Button>
              </Tooltip>
            )}

            <span className="crm-strip-sep" />

            <Tooltip title={samplePath || '点击选择本地 .xlsx 样本'}>
              <button type="button" className="crm-sample-btn" onClick={() => void handlePickSample()}>
                <FolderOpenOutlined />
                <span className="crm-sample-btn-text">
                  {sampleFileName || '选择样本'}
                </span>
              </button>
            </Tooltip>
            {latestSample && latestSample !== samplePath && (
              <Tooltip title="切回本指标最新下载文件">
                <Button
                  type="text"
                  size="small"
                  icon={<ReloadOutlined />}
                  onClick={() => {
                    setSamplePath(latestSample)
                    void runLiveInspect(latestSample, rule, true)
                  }}
                />
              </Tooltip>
            )}
          </div>
        </div>

        {/* 主工作区：无嵌套边框的一体式左右分栏 */}
        {!inspectResult && rule.sheets.length === 0 ? (
          <div className="crm-workbench">
            <div className="crm-empty">
              <span className="crm-title-icon" style={{ width: 48, height: 48, fontSize: 24, borderRadius: 12 }}>
                <FileExcelOutlined />
              </span>
              <div className="crm-empty-title">选一份真实 Excel 样本，自动拆出 Sheet 与指标</div>
              <div className="crm-empty-desc">
                支持标准竖表、时间横轴矩阵（00:00..23:45）、多区块 Label:Value 表单与多 Sheet 披露包，点选即可完成配置，不用手敲列名。
              </div>
              <Space style={{ marginTop: 8 }}>
                <Button type="primary" icon={<FolderOpenOutlined />} onClick={() => void handlePickSample()}>
                  选择本地 .xlsx 样本
                </Button>
                <Button icon={<PlusOutlined />} onClick={handleCreateWildcardAll}>
                  添加通配规则 (*)
                </Button>
              </Space>
            </div>
          </div>
        ) : (
          <div className="crm-workbench">
            {/* 左侧 Sheet 导航 */}
            <aside className="crm-sidebar">
              <div className="crm-sidebar-head">
                <div className="crm-sidebar-title-row">
                  <span className="crm-sidebar-title">
                    Sheet 列表 ({inspectResult ? inspectResult.total_sheets : rule.sheets.length})
                  </span>
                  <Button
                    size="small"
                    type="link"
                    style={{ padding: 0, height: 'auto', fontSize: 12 }}
                    icon={<PlusOutlined />}
                    onClick={() => setAddingPattern((v) => !v)}
                  >
                    通配
                  </Button>
                </div>

                {addingPattern && (
                  <Space.Compact size="small" style={{ width: '100%' }}>
                    <Input
                      value={newPatternValue}
                      onChange={(e) => setNewPatternValue(e.target.value)}
                      placeholder="如 * 或 *海风场"
                      onPressEnter={handleAddCustomPattern}
                      autoFocus
                    />
                    <Button type="primary" onClick={handleAddCustomPattern}>添加</Button>
                  </Space.Compact>
                )}

                {inspectResult && inspectResult.total_sheets > 1 && (
                  <Segmented
                    block
                    size="small"
                    value={sheetFilter}
                    options={[
                      { label: `全部 ${inspectResult.total_sheets}`, value: 'all' },
                      { label: `异常 ${badSheetCount}`, value: 'bad' },
                      { label: `已配 ${configuredSheetCount}`, value: 'configured' }
                    ]}
                    onChange={(v) => setSheetFilter(v as 'all' | 'bad' | 'configured')}
                  />
                )}
              </div>

              <div className="crm-sheet-list">
                {extraRulePatterns.map((sr) => {
                  const key = `rule::${sr.pattern}`
                  return (
                    <button
                      key={key}
                      type="button"
                      className={`crm-sheet-item${selectedKey === key ? ' active' : ''}`}
                      onClick={() => setSelectedKey(key)}
                    >
                      <div className="crm-sheet-top">
                        <span className="crm-dot wildcard" />
                        <span className="crm-sheet-name" title={sr.pattern}>
                          {sr.pattern === '*' ? '全部 Sheet（*）' : sr.pattern}
                        </span>
                        <span className="crm-sheet-badge wildcard">通配</span>
                      </div>
                      <div className="crm-sheet-sub">
                        <span>{MODE_LABEL[sr.mode]}</span>
                        {sr.ignore_metrics.length > 0 && <span>· 忽略 {sr.ignore_metrics.length}</span>}
                        {sr.allow_zero_metrics.length > 0 && <span>· 允0 {sr.allow_zero_metrics.length}</span>}
                        {sr.metric_mode === 'require_only' && <span>· 仅检 {sr.required_metrics.length}</span>}
                      </div>
                    </button>
                  )
                })}

                {filteredSampleSheets.map((s) => {
                  const active = !isRuleSelection && selectedKey === s.normalized_name
                  return (
                    <button
                      key={s.name}
                      type="button"
                      className={`crm-sheet-item${active ? ' active' : ''}`}
                      onClick={() => {
                        setSelectedKey(s.normalized_name)
                        setMetricSearch('')
                      }}
                    >
                      <div className="crm-sheet-top">
                        <span className={`crm-dot ${s.status}`} />
                        <span className="crm-sheet-name" title={s.name}>
                          {s.normalized_name}
                        </span>
                        {s.mode === 'optional' && <span className="crm-sheet-badge optional">事件型</span>}
                        {s.mode === 'ignore' && <span className="crm-sheet-badge ignore">忽略</span>}
                      </div>
                      <div className="crm-sheet-sub">
                        <span>{s.data_rows}{s.truncated ? '+' : ''} 行</span>
                        <span>·</span>
                        <span>{LAYOUT_SHORT[s.layout]}</span>
                      </div>
                    </button>
                  )
                })}

                {filteredSampleSheets.length === 0 && extraRulePatterns.length === 0 && (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="无匹配 Sheet" style={{ marginTop: 40 }} />
                )}
              </div>

              {/* 侧栏底部紧凑默认策略 */}
              <div className="crm-sidebar-foot">
                <span>未配默认</span>
                <Select
                  size="small"
                  variant="borderless"
                  value={rule.default_sheet_mode}
                  style={{ width: 92, fontWeight: 500 }}
                  options={[
                    { label: '必检', value: 'required' },
                    { label: '事件型', value: 'optional' },
                    { label: '忽略', value: 'ignore' }
                  ]}
                  onChange={(val) =>
                    updateRule((prev) => ({ ...prev, default_sheet_mode: val as SheetCheckMode }))
                  }
                />
              </div>
            </aside>

            {/* 右侧规则编辑 */}
            <section className="crm-detail">
              {!activePattern ? (
                <div className="crm-empty">请从左侧选择一个 Sheet 或通配规则</div>
              ) : (
                <>
                  {/* 标题 + 单行精简副信息 */}
                  <div className="crm-detail-header">
                    <div className="crm-detail-title-col">
                      <div className="crm-detail-title">
                        <span className="crm-detail-title-text" title={activePattern}>
                          {isRuleSelection
                            ? activePattern === '*'
                              ? '通配规则：全部 Sheet（*）'
                              : `通配规则：${activePattern}`
                            : activePattern}
                        </span>
                      </div>
                      <div className="crm-detail-sub">
                        {!isRuleSelection && activeSampleSheet && (
                          <span className={`crm-status-text ${activeSampleSheet.status}`}>
                            {activeSampleSheet.detail}
                          </span>
                        )}
                        {!isRuleSelection &&
                          activeSampleSheet &&
                          activeSampleSheet.name !== activeSampleSheet.normalized_name && (
                            <Tooltip title={`原 Sheet 名：${activeSampleSheet.name}`}>
                              <span>已去日期后缀</span>
                            </Tooltip>
                          )}
                        {!isRuleSelection &&
                          activeSampleSheet?.matched_pattern &&
                          activeSampleSheet.matched_pattern !== activePattern && (
                            <button
                              type="button"
                              className="crm-wildcard-link"
                              onClick={() => setSelectedKey(`rule::${activeSampleSheet.matched_pattern}`)}
                            >
                              命中通配「{activeSampleSheet.matched_pattern}」· 编辑
                            </button>
                          )}
                      </div>
                    </div>

                    {isRuleSelection && (
                      <Button
                        size="small"
                        danger
                        type="text"
                        onClick={() => {
                          updateRule((prev) => ({
                            ...prev,
                            sheets: prev.sheets.filter((s) => s.pattern !== activePattern)
                          }))
                          setSelectedKey(inspectResult?.sheets_detail[0]?.normalized_name || '')
                        }}
                      >
                        删除规则
                      </Button>
                    )}
                  </div>

                  {/* 单行控制带 */}
                  <div className="crm-controls-bar">
                    <div className="crm-control">
                      <span className="crm-control-label">策略</span>
                      <Segmented
                        size="small"
                        value={activeSheetRule.mode}
                        options={[
                          { label: '必检', value: 'required' },
                          { label: '事件型', value: 'optional' },
                          { label: '忽略', value: 'ignore' }
                        ]}
                        onChange={(val) => {
                          const nextMode = val as SheetCheckMode
                          upsertSheetRule(activePattern, (sr) => ({ ...sr, mode: nextMode }))
                        }}
                      />
                    </div>

                    {activeSheetRule.mode !== 'ignore' && (
                      <>
                        <div className="crm-control">
                          <span className="crm-control-label">版式</span>
                          <Select
                            size="small"
                            style={{ width: 156 }}
                            value={activeSheetRule.layout}
                            options={[
                              {
                                label: activeSampleSheet
                                  ? `自动（${LAYOUT_SHORT[activeSampleSheet.auto_layout]}）`
                                  : '自动识别',
                                value: 'auto'
                              },
                              { label: LAYOUT_FULL.table_cols, value: 'table_cols' },
                              { label: LAYOUT_FULL.time_matrix_rows, value: 'time_matrix_rows' },
                              { label: LAYOUT_FULL.kv_blocks, value: 'kv_blocks' },
                              { label: LAYOUT_FULL.single_col, value: 'single_col' }
                            ]}
                            onChange={(val) =>
                              upsertSheetRule(activePattern, (sr) => ({
                                ...sr,
                                layout: val as ExcelSheetLayout
                              }))
                            }
                          />
                        </div>

                        <div className="crm-control-spacer" />

                        <div className="crm-control">
                          <Tooltip title="开启后，只要单元格非空（包括 0 / 0.0）即算到位；键值块表单默认开启">
                            <span className="crm-control-label">默认允许全 0</span>
                          </Tooltip>
                          <Switch
                            size="small"
                            checked={
                              activeSheetRule.allow_zero_default !== null
                                ? activeSheetRule.allow_zero_default
                                : activeSampleSheet
                                  ? activeSampleSheet.allow_zero_default
                                  : false
                            }
                            onChange={(checked) =>
                              upsertSheetRule(activePattern, (sr) => ({
                                ...sr,
                                allow_zero_default: checked
                              }))
                            }
                          />
                        </div>
                      </>
                    )}
                  </div>

                  {/* 指标项配置区 */}
                  {activeSheetRule.mode === 'ignore' ? (
                    <div className="crm-empty">
                      <div className="crm-empty-title" style={{ color: '#64748b' }}>已忽略此 Sheet</div>
                      <div className="crm-empty-desc">
                        无论该 Sheet 是否有数据、缺哪些列，都不会影响本文件的完整度判定。
                      </div>
                    </div>
                  ) : (
                    <>
                      <div className="crm-metrics-toolbar">
                        <Space size={12} wrap>
                          <Segmented
                            size="small"
                            value={activeSheetRule.metric_mode}
                            options={[
                              { label: '默认全检', value: 'exclude' },
                              { label: '仅检白名单', value: 'require_only' }
                            ]}
                            onChange={(val) => {
                              const nextMode = val as SheetMetricMode
                              upsertSheetRule(activePattern, (sr) => {
                                if (
                                  nextMode === 'require_only' &&
                                  sr.required_metrics.length === 0 &&
                                  activeSampleSheet
                                ) {
                                  const initial = activeSampleSheet.metrics
                                    .filter((m) => m.raw_state === 'ok')
                                    .map((m) => m.key)
                                  return { ...sr, metric_mode: nextMode, required_metrics: initial }
                                }
                                return { ...sr, metric_mode: nextMode }
                              })
                            }}
                          />

                          {(failedEmptyCount > 0 || failedZeroCount > 0) && (
                            <div className="crm-bulk-links">
                              {failedEmptyCount > 0 && activeSheetRule.metric_mode === 'exclude' && (
                                <button
                                  type="button"
                                  className="crm-link-btn"
                                  onClick={() => handleBulkFixSheetMetrics('ignore_empty')}
                                >
                                  一键忽略空白 ({failedEmptyCount})
                                </button>
                              )}
                              {failedZeroCount > 0 && (
                                <button
                                  type="button"
                                  className="crm-link-btn"
                                  onClick={() => handleBulkFixSheetMetrics('allow_zero')}
                                >
                                  一键允 0 ({failedZeroCount})
                                </button>
                              )}
                            </div>
                          )}
                        </Space>

                        <Space size={8}>
                          <Input.Search
                            size="small"
                            allowClear
                            placeholder="搜索指标"
                            value={metricSearch}
                            onChange={(e) => setMetricSearch(e.target.value)}
                            style={{ width: 148 }}
                          />
                          <Checkbox
                            checked={onlyBadMetrics}
                            onChange={(e) => setOnlyBadMetrics(e.target.checked)}
                            style={{ fontSize: 12, color: 'var(--app-text-secondary, #59606b)' }}
                          >
                            仅看异常
                          </Checkbox>
                        </Space>
                      </div>

                      {activeSheetRule.metric_mode === 'require_only' && (
                        <Space.Compact size="small" style={{ width: '100%', marginBottom: 8 }}>
                          <Input
                            value={newMetricInput}
                            onChange={(e) => setNewMetricInput(e.target.value)}
                            placeholder="添加必检指标名（如 实时统一结算价，样本缺该项也会严格拦截）"
                            onPressEnter={handleAddManualRequiredMetric}
                          />
                          <Button type="primary" ghost icon={<PlusOutlined />} onClick={handleAddManualRequiredMetric}>
                            加入
                          </Button>
                        </Space.Compact>
                      )}

                      {visibleMetrics.length > 0 && (
                        <div className="crm-table-head">
                          <span>指标项</span>
                          <span>样本态</span>
                          <span>示例值</span>
                          <span className="is-right">体检策略</span>
                        </div>
                      )}

                      <div className="crm-metrics-scroll">
                        {visibleMetrics.length === 0 ? (
                          <div className="crm-empty" style={{ padding: '40px 20px' }}>
                            <div className="crm-empty-desc">
                              {activeSampleSheet?.data_rows === 0
                                ? '当前 Sheet 为 0 行表头。如果是无事件时正常的空表，可在上方把策略切为「事件型」。'
                                : '没有匹配的指标项'}
                            </div>
                          </div>
                        ) : (
                          visibleMetrics.map((m) => {
                            const isRequireOnly = activeSheetRule.metric_mode === 'require_only'
                            const isReqChecked = activeSheetRule.required_metrics.includes(m.key)
                            const isExplicitAllowZero = activeSheetRule.allow_zero_metrics.includes(m.key)
                            const isExplicitIgnore = activeSheetRule.ignore_metrics.includes(m.key)
                            const excludeChoice: 'check' | 'allow_zero' | 'ignore' = isExplicitIgnore
                              ? 'ignore'
                              : isExplicitAllowZero
                                ? 'allow_zero'
                                : 'check'

                            const stateLabel =
                              m.raw_state === 'ok'
                                ? '有值'
                                : m.raw_state === 'zero'
                                  ? '全 0'
                                  : m.raw_state === 'missing'
                                    ? '缺项'
                                    : '空白'

                            return (
                              <div
                                key={m.key}
                                className={`crm-metric-row${!m.passed ? ' is-failed' : ''}${m.policy === 'ignore' ? ' is-ignored' : ''}`}
                              >
                                <div className="crm-metric-name-cell">
                                  {isRequireOnly && (
                                    <Checkbox
                                      checked={isReqChecked}
                                      onChange={(e) => toggleRequireOnlyMetric(m.key, e.target.checked)}
                                    />
                                  )}
                                  <span className="crm-metric-name" title={m.key}>
                                    {m.key}
                                  </span>
                                </div>

                                <span className={`crm-raw-state ${m.raw_state}`}>{stateLabel}</span>

                                <span className="crm-metric-sample" title={m.sample || ''}>
                                  {m.sample || '—'}
                                </span>

                                <div className="crm-policy-cell">
                                  {isRequireOnly ? (
                                    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                                      {isReqChecked ? (
                                        <Checkbox
                                          checked={isExplicitAllowZero}
                                          onChange={(e) => toggleAllowZeroInRequireOnly(m.key, e.target.checked)}
                                          style={{ fontSize: 12 }}
                                        >
                                          允许为 0
                                        </Checkbox>
                                      ) : (
                                        <span style={{ fontSize: 11.5, color: '#9ca3af' }}>不检查</span>
                                      )}
                                      {m.raw_state === 'missing' && (
                                        <Tooltip title="删除此手动添加的必检项">
                                          <button
                                            type="button"
                                            className="crm-row-del-btn"
                                            aria-label={`删除 ${m.key}`}
                                            onClick={() => removeManualRequiredMetric(m.key)}
                                          >
                                            <DeleteOutlined />
                                          </button>
                                        </Tooltip>
                                      )}
                                    </div>
                                  ) : (
                                    <div className="crm-seg">
                                      <button
                                        type="button"
                                        className={`crm-seg-btn${excludeChoice === 'check' ? ' active check' : ''}`}
                                        onClick={() => setMetricPolicyExclude(m.key, 'check')}
                                      >
                                        必检
                                      </button>
                                      <button
                                        type="button"
                                        className={`crm-seg-btn${excludeChoice === 'allow_zero' ? ' active allow_zero' : ''}`}
                                        onClick={() => setMetricPolicyExclude(m.key, 'allow_zero')}
                                      >
                                        允 0
                                      </button>
                                      <button
                                        type="button"
                                        className={`crm-seg-btn${excludeChoice === 'ignore' ? ' active ignore' : ''}`}
                                        onClick={() => setMetricPolicyExclude(m.key, 'ignore')}
                                      >
                                        忽略
                                      </button>
                                    </div>
                                  )}
                                </div>
                              </div>
                            )
                          })
                        )}
                      </div>
                    </>
                  )}
                </>
              )}
            </section>
          </div>
        )}
      </Spin>
    </Modal>
  )
}
