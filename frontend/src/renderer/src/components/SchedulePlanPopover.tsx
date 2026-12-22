import { useMemo, useState, type ReactNode } from 'react'
import { Button, Empty, Input, Modal, Popover, Segmented, Space, Tag } from 'antd'
import {
  PlayCircleOutlined,
  RightOutlined,
  SearchOutlined,
  SettingOutlined
} from '@ant-design/icons'
import type { BuiltinTaskScopeSummary, BuiltinTaskStatusItem, TaskScheduleInfo } from '../services/api'
import { groupConsecutivePeriods, type PeriodKind } from './catchupDates'
import './SchedulePlanPopover.css'

export interface SchedulePlanPopoverProps {
  schedule: TaskScheduleInfo
  plan?: BuiltinTaskStatusItem | null
  /** 全部总览同时存在公有 + 私有计划时传入另一侧计划，悬停合并展示 */
  extraPlans?: Array<{ title: string; plan: BuiltinTaskStatusItem }>
  /** 当前聚焦的场站 scope_id（仅在首页切到具体场站 Tab 时传入，用于置顶展示该场站内容） */
  focusScopeId?: string
  /** 指标 ID → 中文名称映射 */
  indicatorLabels?: Record<string, string>
  /** 非自动补缺任务（普通自定义定时任务）的日期说明行 */
  fallbackLines?: string[]
  /** 气泡定位 */
  placement?: 'bottomRight' | 'bottomLeft' | 'bottom' | 'top' | 'topLeft' | 'topRight'
  /** 点击「立即补缺」 */
  onRunNow?: () => void
  /** 点击「任务配置」 */
  onGoToTasks?: () => void
  /** 触发元素（点击元素将直接打开「完整执行清单」弹窗，悬停显示精简摘要） */
  children: (ctx: { openModal: () => void }) => ReactNode
}

interface IndicatorPlanEntry {
  indicatorId: string
  label: string
  kind: PeriodKind
  t0Periods: string[]
  t1Periods: string[]
  allPeriods: string[]
}

interface ScopePlanGroup {
  scopeId: string
  scopeName: string
  hasT0: boolean
  gaps: number
  isFocused: boolean
  entries: IndicatorPlanEntry[]
}

function shortPeriodText(val: string, kind: PeriodKind, currentYear: string): string {
  if (kind === 'month') return val
  if (val.length === 10 && val.startsWith(`${currentYear}-`)) return val.slice(5)
  return val
}

function formatCompactSegments(
  periods: string[],
  kind: PeriodKind,
  maxSegments: number,
  currentYear: string
): { segments: string[]; summary: string } {
  const segs = groupConsecutivePeriods(periods, kind)
  if (segs.length === 0) return { segments: [], summary: '' }
  const total = segs.reduce((acc, s) => acc + s.count, 0)
  const unit = kind === 'month' ? '月' : '天'
  const formatted = segs.map((s) =>
    s.start === s.end
      ? shortPeriodText(s.start, kind, currentYear)
      : `${shortPeriodText(s.start, kind, currentYear)}~${shortPeriodText(s.end, kind, currentYear)}`
  )
  const head =
    formatted.length > maxSegments
      ? `${formatted.slice(0, maxSegments).join('、')} 等`
      : formatted.join('、')
  const summary = total <= 1 ? head : `${head}（${total}${unit}）`
  return { segments: formatted, summary }
}

function extractEntries(
  datesMap: Record<string, string[]> | undefined,
  monthsMap: Record<string, string[]> | undefined,
  t0DatesMap: Record<string, string[]> | undefined,
  t1DatesMap: Record<string, string[]> | undefined,
  t0MonthsMap: Record<string, string[]> | undefined,
  t1MonthsMap: Record<string, string[]> | undefined,
  indicatorLabels: Record<string, string>,
  orderHint?: string[]
): IndicatorPlanEntry[] {
  const keys = new Set<string>([
    ...Object.keys(datesMap || {}),
    ...Object.keys(monthsMap || {}),
    ...Object.keys(t0DatesMap || {}),
    ...Object.keys(t1DatesMap || {}),
    ...Object.keys(t0MonthsMap || {}),
    ...Object.keys(t1MonthsMap || {})
  ])
  const ordered = [
    ...(orderHint || []).filter((k) => keys.has(k)),
    ...Array.from(keys).filter((k) => !(orderHint || []).includes(k))
  ]
  const out: IndicatorPlanEntry[] = []
  for (const indId of ordered) {
    const dAll = datesMap?.[indId] || []
    const mAll = monthsMap?.[indId] || []
    const isMonth = mAll.length > 0 && dAll.length === 0
    const kind: PeriodKind = isMonth ? 'month' : 'day'
    const t0 = (isMonth ? t0MonthsMap?.[indId] : t0DatesMap?.[indId]) || []
    const t1 = (isMonth ? t1MonthsMap?.[indId] : t1DatesMap?.[indId]) || []
    const all = isMonth ? mAll : dAll
    const merged = all.length > 0 ? all : Array.from(new Set([...t0, ...t1]))
    if (merged.length === 0) continue
    out.push({
      indicatorId: indId,
      label: indicatorLabels[indId] || indId,
      kind,
      t0Periods: t0,
      t1Periods: t1,
      allPeriods: merged
    })
  }
  return out
}

function buildScopeGroups(
  plan: BuiltinTaskStatusItem | null | undefined,
  indicatorLabels: Record<string, string>,
  focusScopeId?: string
): ScopePlanGroup[] {
  if (!plan) return []
  const scopes = (plan.scopes || []).filter((sc) => sc.gaps > 0)
  if (scopes.length > 0) {
    const groups: ScopePlanGroup[] = scopes.map((sc: BuiltinTaskScopeSummary) => {
      const entries = extractEntries(
        sc.indicator_dates,
        sc.indicator_months,
        sc.t0_indicator_dates,
        sc.t1_indicator_dates,
        sc.t0_indicator_months,
        sc.t1_indicator_months,
        indicatorLabels,
        plan.indicators_with_gaps
      )
      return {
        scopeId: sc.scope_id,
        scopeName: sc.scope_name || sc.scope_id,
        hasT0: Boolean(sc.has_t0),
        gaps: sc.gaps,
        isFocused: Boolean(focusScopeId && sc.scope_id === focusScopeId),
        entries
      }
    })
    // 聚焦场站置顶，其次按 T0 优先、缺口数降序
    groups.sort((a, b) => {
      if (a.isFocused !== b.isFocused) return a.isFocused ? -1 : 1
      if (a.hasT0 !== b.hasT0) return a.hasT0 ? -1 : 1
      return b.gaps - a.gaps
    })
    return groups
  }

  const fallbackEntries = extractEntries(
    plan.indicator_dates,
    plan.indicator_months,
    plan.t0_indicator_dates,
    plan.t1_indicator_dates,
    plan.t0_indicator_months,
    plan.t1_indicator_months,
    indicatorLabels,
    plan.indicators_with_gaps
  )
  if (fallbackEntries.length === 0) return []
  return [
    {
      scopeId: plan.role || 'default',
      scopeName: plan.role === 'public' ? '公有数据' : '私有数据',
      hasT0: Boolean((plan.t0_gaps || 0) > 0),
      gaps: plan.total_gaps,
      isFocused: false,
      entries: fallbackEntries
    }
  ]
}

const POPOVER_MAX_ROWS = 4

export default function SchedulePlanPopover({
  schedule,
  plan,
  extraPlans,
  focusScopeId,
  indicatorLabels = {},
  fallbackLines,
  placement = 'bottomRight',
  onRunNow,
  onGoToTasks,
  children
}: SchedulePlanPopoverProps): JSX.Element {
  const [popoverOpen, setPopoverOpen] = useState(false)
  const [modalOpen, setModalOpen] = useState(false)
  const [searchText, setSearchText] = useState('')
  const [tierFilter, setTierFilter] = useState<'all' | 't0' | 't1'>('all')

  const currentYear = useMemo(() => String(new Date().getFullYear()), [])
  const hasGapFill = schedule.next_run_kind === 'gap_retry' || schedule.next_run_kind === 'daily_fill'

  const scopeGroups = useMemo(() => {
    const primary = buildScopeGroups(plan, indicatorLabels, focusScopeId)
    if (!extraPlans?.length) return primary
    const merged: ScopePlanGroup[] = [...primary]
    for (const item of extraPlans) {
      for (const g of buildScopeGroups(item.plan, indicatorLabels)) {
        merged.push(g)
      }
    }
    return merged
  }, [plan, extraPlans, indicatorLabels, focusScopeId])

  const focusedScopeSummary = useMemo(() => {
    if (!focusScopeId || !plan?.scopes?.length) return null
    return plan.scopes.find((sc) => sc.scope_id === focusScopeId) || null
  }, [focusScopeId, plan])

  const scheduledThisRun = useMemo(() => {
    const sumOne = (p: BuiltinTaskStatusItem | null | undefined): number => {
      if (!p) return 0
      if (typeof p.t0_gaps === 'number' && typeof p.t1_selected === 'number') {
        return p.t0_gaps + p.t1_selected
      }
      return p.total_gaps || 0
    }
    let total = sumOne(plan)
    for (const extra of extraPlans || []) total += sumOne(extra.plan)
    return total
  }, [plan, extraPlans])

  const combinedStats = useMemo(() => {
    const allPlans = [plan, ...(extraPlans || []).map((e) => e.plan)].filter(Boolean) as BuiltinTaskStatusItem[]
    let totalGaps = 0
    let t0Gaps = 0
    let t1Selected = 0
    let t1Deferred = 0
    for (const p of allPlans) {
      totalGaps += p.total_gaps || 0
      t0Gaps += p.t0_gaps || 0
      t1Selected += p.t1_selected ?? p.t1_gaps ?? 0
      t1Deferred += p.t1_deferred || 0
    }
    return { totalGaps, t0Gaps, t1Selected, t1Deferred, allPlans }
  }, [plan, extraPlans])

  const allIndicatorCount = useMemo(() => {
    const ids = new Set<string>()
    for (const g of scopeGroups) {
      for (const e of g.entries) ids.add(e.indicatorId)
    }
    return ids.size
  }, [scopeGroups])

  const openFullModal = (): void => {
    setPopoverOpen(false)
    setSearchText('')
    setTierFilter('all')
    setModalOpen(true)
  }

  const scheduleMetaLine = useMemo(() => {
    const parts: string[] = []
    if (schedule.primary_time) parts.push(`主调度 ${schedule.primary_time}`)
    if (schedule.retry_times?.length) parts.push(`重试 ${schedule.retry_times.join('/')}`)
    if (schedule.maintenance_window) parts.push(`静默 ${schedule.maintenance_window}`)
    return parts.join(' · ')
  }, [schedule])

  // ── 悬停精简摘要内容（不重复按钮上已有的时间文本，专注展示「执行内容」）──
  const popoverContent = useMemo(() => {
    const multiStation = scopeGroups.length > 1
    const focusedGroup = focusScopeId ? scopeGroups.find((g) => g.isFocused) : null
    const otherGroups = focusScopeId ? scopeGroups.filter((g) => !g.isFocused) : []

    if (!schedule.enabled) {
      return (
        <div className="sched-pop">
          <div className="sched-pop-head">
            <span className="sched-pop-title">自动调度已停用</span>
          </div>
          <div className="sched-pop-more-hint">开启任务开关后将按计划自动采集与补缺。</div>
          {onGoToTasks && (
            <div className="sched-pop-foot">
              <span className="sched-pop-rule">{scheduleMetaLine}</span>
              <button
                type="button"
                className="sched-pop-link"
                onClick={() => { setPopoverOpen(false); onGoToTasks() }}
              >
                去开启 <RightOutlined style={{ fontSize: 10 }} />
              </button>
            </div>
          )}
        </div>
      )
    }

    // 1. 有缺口/待补历史：展示本轮将执行的精确补采内容（自动压缩区间 + 限制 4 行）
    if ((hasGapFill || combinedStats.totalGaps > 0) && plan && combinedStats.totalGaps > 0) {
      return (
        <div className="sched-pop">
          <div className="sched-pop-head">
            <span className="sched-pop-title">
              本轮执行清单 · 补采 {scheduledThisRun} 项
            </span>
          </div>
          <div className="sched-pop-badges">
            {combinedStats.t0Gaps > 0 && (
              <span className="sched-pop-badge is-t0">
                近 {plan.hot_days || 7} 天优先 {combinedStats.t0Gaps}
              </span>
            )}
            {combinedStats.t1Selected > 0 && (
              <span className="sched-pop-badge">
                历史回填 {combinedStats.t1Selected}
              </span>
            )}
            {combinedStats.t1Deferred > 0 && (
              <span className="sched-pop-badge is-warn">
                下轮续补 +{combinedStats.t1Deferred}
              </span>
            )}
          </div>

          <div className="sched-pop-list">
            {/* 若在具体场站 Tab，优先展示当前场站待补内容 + 其余场站摘要 */}
            {focusScopeId && focusedScopeSummary ? (
              <>
                {focusedGroup ? (
                  <>
                    <div className="sched-pop-section-label">
                      当前场站 · {focusedGroup.scopeName}（{focusedGroup.gaps} 项）
                    </div>
                    {focusedGroup.entries.slice(0, 3).map((entry) => {
                      const { summary } = formatCompactSegments(entry.allPeriods, entry.kind, 2, currentYear)
                      return (
                        <div key={entry.indicatorId} className="sched-pop-row">
                          <span className="sched-pop-row-name" title={entry.label}>
                            {entry.label}
                          </span>
                          <span className="sched-pop-row-meta">{summary}</span>
                        </div>
                      )
                    })}
                    {focusedGroup.entries.length > 3 && (
                      <div className="sched-pop-more-hint">
                        … 该场站共 {focusedGroup.entries.length} 个指标待补
                      </div>
                    )}
                  </>
                ) : (
                  <div className="sched-pop-row">
                    <span className="sched-pop-row-name">当前场站（{focusedScopeSummary.scope_name}）</span>
                    <span className="sched-pop-row-meta" style={{ color: '#10b981', fontWeight: 500 }}>
                      已 100% 到位
                    </span>
                  </div>
                )}
                {otherGroups.length > 0 && (
                  <div className="sched-pop-more-hint">
                    同轮还将补采：{otherGroups.slice(0, 2).map((g) => `${g.scopeName}(${g.gaps})`).join('、')}
                    {otherGroups.length > 2 ? ` 等 ${otherGroups.length} 个场站` : ''}
                  </div>
                )}
              </>
            ) : multiStation ? (
              <>
                <div className="sched-pop-section-label">
                  涉及 {scopeGroups.length} 个场站 · {allIndicatorCount} 个指标
                </div>
                {scopeGroups.slice(0, POPOVER_MAX_ROWS).map((g) => (
                  <div key={g.scopeId} className="sched-pop-row">
                    <span className="sched-pop-row-name" title={g.scopeName}>
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis' }}>{g.scopeName}</span>
                      {g.hasT0 && <Tag color="blue" bordered={false} style={{ margin: 0, fontSize: 10.5, lineHeight: '16px', paddingInline: 5 }}>优先</Tag>}
                    </span>
                    <span className="sched-pop-row-meta">
                      {g.entries.length} 指标 · {g.gaps} 项
                    </span>
                  </div>
                ))}
                {scopeGroups.length > POPOVER_MAX_ROWS && (
                  <div className="sched-pop-more-hint">
                    … 其余 {scopeGroups.length - POPOVER_MAX_ROWS} 个场站未展开
                  </div>
                )}
              </>
            ) : (
              <>
                {(scopeGroups[0]?.entries || []).slice(0, POPOVER_MAX_ROWS).map((entry) => {
                  const { summary } = formatCompactSegments(entry.allPeriods, entry.kind, 2, currentYear)
                  return (
                    <div key={entry.indicatorId} className="sched-pop-row">
                      <span className="sched-pop-row-name" title={entry.label}>
                        {entry.label}
                      </span>
                      <span className="sched-pop-row-meta">{summary}</span>
                    </div>
                  )
                })}
                {(scopeGroups[0]?.entries.length || 0) > POPOVER_MAX_ROWS && (
                  <div className="sched-pop-more-hint">
                    … 还有 {(scopeGroups[0]?.entries.length || 0) - POPOVER_MAX_ROWS} 个指标未展开
                  </div>
                )}
              </>
            )}
          </div>

          <div className="sched-pop-foot">
            <span className="sched-pop-rule">{scheduleMetaLine}</span>
            <span className="sched-pop-actions">
              <button type="button" className="sched-pop-link" onClick={openFullModal}>
                完整清单 <RightOutlined style={{ fontSize: 10 }} />
              </button>
              {onGoToTasks && (
                <button
                  type="button"
                  className="sched-pop-link is-muted"
                  onClick={() => { setPopoverOpen(false); onGoToTasks() }}
                >
                  配置
                </button>
              )}
            </span>
          </div>
        </div>
      )
    }

    // 2. 已 100% 到位的日常定时采集，或自定义普通定时任务
    return (
      <div className="sched-pop">
        <div className="sched-pop-head">
          <span className="sched-pop-title">
            {plan && plan.total_cells > 0 ? '本轮执行：日常常规采集' : '本轮执行内容'}
          </span>
          {plan && plan.total_cells > 0 && plan.total_gaps === 0 && (
            <span className="sched-pop-badge is-ok">保留期 100% 到位</span>
          )}
        </div>

        <div className="sched-pop-list">
          {plan && plan.total_cells > 0 && plan.total_gaps === 0 ? (
            <>
              <div className="sched-pop-row">
                <span className="sched-pop-row-name">保留期完整度</span>
                <span className="sched-pop-row-meta">
                  {plan.ok_cells}/{plan.total_cells} 已齐（留 {plan.retention_days} 天）
                </span>
              </div>
              {schedule.skipped_retry_slots?.length > 0 && (
                <div className="sched-pop-more-hint">
                  今日补缺时段（{schedule.skipped_retry_slots.join(' / ')}）已自动跳过，下轮按主调度常规采集当期指标。
                </div>
              )}
            </>
          ) : fallbackLines && fallbackLines.length > 0 ? (
            <>
              {fallbackLines.slice(0, POPOVER_MAX_ROWS).map((line, idx) => (
                <div key={idx} className="sched-pop-row">
                  <span className="sched-pop-row-name" title={line}>{line}</span>
                </div>
              ))}
              {fallbackLines.length > POPOVER_MAX_ROWS && (
                <div className="sched-pop-more-hint">
                  … 共 {fallbackLines.length} 项日期范围配置
                </div>
              )}
            </>
          ) : (
            <div className="sched-pop-more-hint">下轮将按任务配置常规采集当期指标。</div>
          )}
        </div>

        <div className="sched-pop-foot">
          <span className="sched-pop-rule">{scheduleMetaLine}</span>
          <span className="sched-pop-actions">
            {((plan && plan.total_cells > 0) || (fallbackLines && fallbackLines.length > POPOVER_MAX_ROWS)) && (
              <button type="button" className="sched-pop-link" onClick={openFullModal}>
                详情 <RightOutlined style={{ fontSize: 10 }} />
              </button>
            )}
            {onGoToTasks && (
              <button
                type="button"
                className="sched-pop-link is-muted"
                onClick={() => { setPopoverOpen(false); onGoToTasks() }}
              >
                任务配置
              </button>
            )}
          </span>
        </div>
      </div>
    )
  }, [
    schedule,
    plan,
    extraPlans,
    hasGapFill,
    scopeGroups,
    focusScopeId,
    focusedScopeSummary,
    scheduledThisRun,
    combinedStats,
    allIndicatorCount,
    currentYear,
    scheduleMetaLine,
    fallbackLines,
    onGoToTasks
  ])

  // ── 完整清单弹窗筛选逻辑 ──
  const filteredGroups = useMemo(() => {
    const q = searchText.trim().toLowerCase()
    return scopeGroups
      .map((g) => {
        const scopeMatches = !q || g.scopeName.toLowerCase().includes(q)
        const entries = g.entries
          .map((e) => {
            const periods =
              tierFilter === 't0'
                ? e.t0Periods
                : tierFilter === 't1'
                  ? e.t1Periods
                  : e.allPeriods
            return { ...e, visiblePeriods: periods }
          })
          .filter((e) => {
            if (e.visiblePeriods.length === 0) return false
            if (scopeMatches) return true
            return (
              e.label.toLowerCase().includes(q) ||
              e.indicatorId.toLowerCase().includes(q) ||
              e.visiblePeriods.some((p) => p.toLowerCase().includes(q))
            )
          })
        return { ...g, filteredEntries: entries }
      })
      .filter((g) => g.filteredEntries.length > 0)
  }, [scopeGroups, searchText, tierFilter])

  const modalTitle = `${schedule.task_name || '任务'} · 下次执行计划（${schedule.next_run_label}）`

  return (
    <>
      <Popover
        open={popoverOpen}
        onOpenChange={setPopoverOpen}
        trigger="hover"
        mouseEnterDelay={0.18}
        mouseLeaveDelay={0.15}
        placement={placement}
        content={popoverContent}
      >
        <span style={{ display: 'inline-flex', maxWidth: '100%' }}>
          {children({ openModal: openFullModal })}
        </span>
      </Popover>

      <Modal
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        title={modalTitle}
        width={680}
        destroyOnClose
        footer={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
            <span className="sched-pop-rule">{scheduleMetaLine}</span>
            <Space size={8}>
              {onGoToTasks && (
                <Button
                  icon={<SettingOutlined />}
                  onClick={() => { setModalOpen(false); onGoToTasks() }}
                >
                  前往任务配置
                </Button>
              )}
              <Button onClick={() => setModalOpen(false)}>关闭</Button>
              {hasGapFill && onRunNow && (
                <Button
                  type="primary"
                  icon={<PlayCircleOutlined />}
                  onClick={() => { setModalOpen(false); onRunNow() }}
                >
                  立即补缺
                </Button>
              )}
            </Space>
          </div>
        }
      >
        {plan && combinedStats.totalGaps > 0 ? (
          <>
            <div className="sched-modal-kpi">
              <div className="sched-modal-kpi-card">
                <div className="sched-modal-kpi-label">本轮预计补采</div>
                <div className="sched-modal-kpi-val is-primary">{scheduledThisRun} 项</div>
              </div>
              <div className="sched-modal-kpi-card">
                <div className="sched-modal-kpi-label">近期优先（近 {plan.hot_days || 7} 天）</div>
                <div className="sched-modal-kpi-val">{combinedStats.t0Gaps} 项</div>
              </div>
              <div className="sched-modal-kpi-card">
                <div className="sched-modal-kpi-label">历史回填（本轮）</div>
                <div className="sched-modal-kpi-val">{combinedStats.t1Selected} 项</div>
              </div>
              {combinedStats.t1Deferred > 0 && (
                <div className="sched-modal-kpi-card">
                  <div className="sched-modal-kpi-label">超上限顺延下轮</div>
                  <div className="sched-modal-kpi-val is-warn">+{combinedStats.t1Deferred} 项</div>
                </div>
              )}
            </div>

            <div className="sched-modal-toolbar">
              <Input
                allowClear
                prefix={<SearchOutlined style={{ color: '#94a3b8' }} />}
                placeholder="搜索场站、指标名称或日期（如 12-18）"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                style={{ width: 260, maxWidth: '100%' }}
              />
              <Segmented
                value={tierFilter}
                onChange={(v) => setTierFilter(v as 'all' | 't0' | 't1')}
                options={[
                  { value: 'all', label: `全部 (${scheduledThisRun})` },
                  { value: 't0', label: `近期优先 (${combinedStats.t0Gaps})` },
                  { value: 't1', label: `历史回填 (${combinedStats.t1Selected})` }
                ]}
              />
            </div>

            <div className="sched-modal-scroll">
              {filteredGroups.length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的待补条目" />
              ) : (
                filteredGroups.map((group) => (
                  <div key={group.scopeId} className="sched-modal-group">
                    <div className="sched-modal-group-head">
                      <span className="sched-modal-group-title">
                        <span>{group.scopeName}</span>
                        {group.isFocused && <Tag color="processing" bordered={false} style={{ margin: 0 }}>当前场站</Tag>}
                        {group.hasT0 && <Tag color="blue" bordered={false} style={{ margin: 0 }}>含近期优先</Tag>}
                      </span>
                      <span className="sched-modal-item-count">
                        {group.filteredEntries.length} 指标 · {group.gaps} 项待补
                      </span>
                    </div>
                    <div className="sched-modal-items">
                      {group.filteredEntries.map((entry) => {
                        const showT0 = tierFilter !== 't1' && entry.t0Periods.length > 0
                        const showT1 = tierFilter !== 't0' && entry.t1Periods.length > 0
                        const t0Segs = showT0 ? formatCompactSegments(entry.t0Periods, entry.kind, 99, currentYear).segments : []
                        const t1Segs = showT1 ? formatCompactSegments(entry.t1Periods, entry.kind, 99, currentYear).segments : []
                        const fallbackSegs = !showT0 && !showT1
                          ? formatCompactSegments(entry.visiblePeriods, entry.kind, 99, currentYear).segments
                          : []
                        const unit = entry.kind === 'month' ? '月' : '天'
                        return (
                          <div key={entry.indicatorId} className="sched-modal-item">
                            <div className="sched-modal-item-top">
                              <span className="sched-modal-item-name">{entry.label}</span>
                              <span className="sched-modal-item-count">
                                共 {entry.visiblePeriods.length} {unit}
                              </span>
                            </div>
                            <div className="sched-modal-segs">
                              {t0Segs.map((seg, idx) => (
                                <span key={`t0-${idx}`} className="sched-modal-seg is-t0" title="近期优先（T0）">
                                  {seg}
                                </span>
                              ))}
                              {t1Segs.map((seg, idx) => (
                                <span key={`t1-${idx}`} className="sched-modal-seg" title="历史回填（T1）">
                                  {seg}
                                </span>
                              ))}
                              {fallbackSegs.map((seg, idx) => (
                                <span key={`fb-${idx}`} className="sched-modal-seg">
                                  {seg}
                                </span>
                              ))}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                ))
              )}
            </div>

            {(plan.max_historical_days || plan.max_run_minutes) && (
              <div className="sched-pop-rule" style={{ marginTop: 10 }}>
                执行策略：先补近 {plan.hot_days || 7} 天近期数据，再按时间倒序回填历史（单指标单轮上限 {plan.max_historical_days || 15} 天，单轮最长 {plan.max_run_minutes || 60} 分钟，未完部分下个时段自动续补）。
              </div>
            )}
          </>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {plan && plan.total_cells > 0 ? (
              <div className="sched-modal-kpi">
                <div className="sched-modal-kpi-card">
                  <div className="sched-modal-kpi-label">保留期完整度</div>
                  <div className="sched-modal-kpi-val is-ok">{plan.fill_rate_pct}%</div>
                </div>
                <div className="sched-modal-kpi-card">
                  <div className="sched-modal-kpi-label">已到位 / 总计</div>
                  <div className="sched-modal-kpi-val">{plan.ok_cells} / {plan.total_cells}</div>
                </div>
                <div className="sched-modal-kpi-card">
                  <div className="sched-modal-kpi-label">监测窗口</div>
                  <div className="sched-modal-kpi-val" style={{ fontSize: 13.5, paddingTop: 4 }}>
                    {plan.start_date.slice(5)} ～ {plan.end_date.slice(5)}
                  </div>
                </div>
              </div>
            ) : null}

            {fallbackLines && fallbackLines.length > 0 ? (
              <div className="sched-modal-group">
                <div className="sched-modal-group-head">
                  <span className="sched-modal-group-title">计划采集指标与日期范围（共 {fallbackLines.length} 项）</span>
                </div>
                <div className="sched-modal-items">
                  {fallbackLines.map((line, idx) => (
                    <div key={idx} className="sched-modal-item">
                      <span className="sched-modal-item-name">{line}</span>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="sched-pop-more-hint" style={{ fontSize: 13, lineHeight: 1.7 }}>
                {schedule.skipped_retry_slots?.length > 0
                  ? `当前保留期内全量数据已完整到位，今日剩余补缺时段（${schedule.skipped_retry_slots.join(' / ')}）将自动跳过。下次将在 ${schedule.next_run_at || schedule.next_run_label} 按主调度常规采集当期最新数据。`
                  : `下次将在 ${schedule.next_run_at || schedule.next_run_label} 按任务配置执行常规采集。`}
              </div>
            )}
          </div>
        )}
      </Modal>
    </>
  )
}
