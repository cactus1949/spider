import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Alert, App as AntApp, Button, Dropdown, Popconfirm, Segmented, Skeleton, Space, Spin, Tag, Tooltip } from 'antd'
import {
  AimOutlined,
  ClockCircleOutlined,
  CloseOutlined,
  CloudUploadOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownOutlined,
  DownloadOutlined,
  FileExcelOutlined,
  FileSearchOutlined,
  FolderOpenOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  SyncOutlined,
  UpOutlined
} from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  api,
  backendUrl,
  type BuiltinTaskScopeSummary,
  type BuiltinTaskStatusItem,
  type BuiltinTaskStatusResponse,
  type OverviewCell,
  type OverviewMatrixResult,
  type OverviewPackItemPayload,
  type OverviewPackLayout,
  type OverviewRow,
  type OverviewScope,
  type TaskScheduleInfo
} from '../services/api'
import ProgressModal, { type CatchupRun } from '../components/ProgressModal'
import SchedulePlanPopover from '../components/SchedulePlanPopover'
import CompletenessRuleModal from '../components/CompletenessRuleModal'
import OverviewPackModal from '../components/OverviewPackModal'
import { useRunMode } from '../runMode'
import { usePersonalPreflightGate } from '../components/PersonalEnvCheckModal'
import './DataOverview.css'

type Density = 'compact' | 'normal' | 'large'

interface MonthGroup {
  monthKey: string
  year: number
  month: number
  days: string[]
  startCol: number
  endCol: number
}

interface TipState {
  x: number
  y: number
  owner: string
  isPublic: boolean
  indicator: string
  period: string
  isMonth: boolean
  cell: OverviewCell
}

interface ContextMenuState {
  x: number
  y: number
  scopeId: string
  ownerName: string
  isPublic: boolean
  row: OverviewRow
  period: string
  cell: OverviewCell
}

interface FlatVisibleRow {
  rowIndex: number
  scope: OverviewScope
  row: OverviewRow
}

interface ScopeRetentionStat {
  retentionDays: number
  startDate: string
  endDate: string
  ok: number
  total: number
  miss: number
  incomplete: number
  gaps: number
  pct: number
  isPublic: boolean
}

function quotaColor(stat: Pick<ScopeRetentionStat, 'pct' | 'gaps' | 'miss' | 'total'>): string {
  if (stat.total <= 0) return '#94a3b8'
  if (stat.gaps === 0) return '#10B981'
  if (stat.miss > 0 && stat.pct < 75) return '#ef4444'
  if (stat.miss > 0) return '#f59e0b'
  return stat.pct >= 90 ? '#2563eb' : '#f59e0b'
}

function QuotaRing({
  pct,
  size = 16,
  stroke = 2.4,
  color = '#10B981'
}: {
  pct: number
  size?: number
  stroke?: number
  color?: string
}): JSX.Element {
  const clamped = Math.max(0, Math.min(100, pct))
  const r = (size - stroke) / 2
  const c = 2 * Math.PI * r
  const offset = c * (1 - clamped / 100)
  return (
    <span
      className="overview-quota-ring"
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`}>
        <circle
          className="overview-quota-track"
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          strokeWidth={stroke}
        />
        <circle
          className="overview-quota-arc"
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={color}
          strokeWidth={stroke}
          strokeDasharray={c}
          strokeDashoffset={offset}
          strokeLinecap="round"
          transform={`rotate(-90 ${size / 2} ${size / 2})`}
        />
      </svg>
    </span>
  )
}

const CELL_STEP: Record<Density, number> = {
  compact: 21.5,
  normal: 27,
  large: 31.5
}

const MIN_HISTORY_DATE = '2000-01-01'
const INITIAL_PAST_DAYS = 45
const INITIAL_FUTURE_DAYS = 21
const SCROLL_CHUNK_DAYS = 60
const MAX_WINDOW_DAYS = 365

const DATE_KIND_SORT_ORDER: Record<string, number> = {
  day: 0,
  week: 1,
  month: 2,
  year: 3
}

function sortRowsByDimension(rows: OverviewRow[]): OverviewRow[] {
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => {
      const ra = DATE_KIND_SORT_ORDER[(a.row.date_kind || 'day').toLowerCase()] ?? 4
      const rb = DATE_KIND_SORT_ORDER[(b.row.date_kind || 'day').toLowerCase()] ?? 4
      return ra !== rb ? ra - rb : a.index - b.index
    })
    .map((entry) => entry.row)
}

function formatOffsetLabel(lag: number, dateKind?: string): string {
  if (dateKind === 'year') return lag === 0 ? 'Y' : lag > 0 ? `Y+${lag}` : `Y${lag}`
  if (dateKind === 'month') return lag === 0 ? 'M' : lag > 0 ? `M+${lag}` : `M${lag}`
  if (lag === 0) return 'D'
  return lag > 0 ? `D+${lag}` : `D${lag}`
}

function formatBytes(size?: number): string {
  if (!size || size <= 0) return '—'
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function clampHistoryDate(iso: string): string {
  return iso < MIN_HISTORY_DATE ? MIN_HISTORY_DATE : iso
}

function mergeMatrices(
  base: OverviewMatrixResult | null,
  incoming: OverviewMatrixResult,
  extendDir?: 'left' | 'right'
): OverviewMatrixResult {
  if (!base) return incoming
  let dates = Array.from(new Set([...base.dates, ...incoming.dates])).sort()
  if (dates.length > MAX_WINDOW_DAYS) {
    if (extendDir === 'left') {
      dates = dates.slice(0, MAX_WINDOW_DAYS)
    } else if (extendDir === 'right') {
      dates = dates.slice(dates.length - MAX_WINDOW_DAYS)
    }
  }
  const months = Array.from(new Set([...(base.months || []), ...(incoming.months || [])])).sort()
  const mergedData: Record<string, { rows: OverviewRow[] }> = {}
  const scopeIds = new Set([...Object.keys(base.data), ...Object.keys(incoming.data)])

  for (const sid of scopeIds) {
    const baseRows = base.data[sid]?.rows || []
    const incRows = incoming.data[sid]?.rows || []
    const byId = new Map<string, OverviewRow>()
    for (const r of baseRows) byId.set(r.id, { ...r, cells: { ...r.cells } })
    for (const r of incRows) {
      const prev = byId.get(r.id)
      if (!prev) byId.set(r.id, { ...r, cells: { ...r.cells } })
      else byId.set(r.id, { ...r, cells: { ...prev.cells, ...r.cells } })
    }
    mergedData[sid] = { rows: sortRowsByDimension(Array.from(byId.values())) }
  }

  return {
    ...incoming,
    start: dates[0],
    end: dates[dates.length - 1],
    dates,
    months,
    scopes: incoming.scopes.length ? incoming.scopes : base.scopes,
    data: mergedData
  }
}

export default function DataOverview(): JSX.Element {
  const navigate = useNavigate()
  const { message, modal } = AntApp.useApp()
  const { isPersonal } = useRunMode()
  const { checking: personalChecking, gateRun, openManualCheck, preflightModal } = usePersonalPreflightGate()
  const todayIso = useMemo(() => dayjs().format('YYYY-MM-DD'), [])
  const [builtinStatusResp, setBuiltinStatusResp] = useState<BuiltinTaskStatusResponse | null>(null)
  const [range, setRange] = useState(() => ({
    start: dayjs().subtract(INITIAL_PAST_DAYS, 'day').format('YYYY-MM-DD'),
    end: dayjs().add(INITIAL_FUTURE_DAYS, 'day').format('YYYY-MM-DD')
  }))
  const [matrix, setMatrix] = useState<OverviewMatrixResult | null>(null)
  const [loadError, setLoadError] = useState('')
  const [loading, setLoading] = useState(true)
  const [currentScope, setCurrentScope] = useState<string>('all_all')
  const [onlyTodayIssues, setOnlyTodayIssues] = useState(false)
  const [density, setDensity] = useState<Density>('normal')
  const [selectedKeys, setSelectedKeys] = useState<Set<string>>(() => new Set())
  const [applyAllStations, setApplyAllStations] = useState(false)
  const [cartExpanded, setCartExpanded] = useState(false)
  const [tip, setTip] = useState<TipState | null>(null)
  const [ctxMenu, setCtxMenu] = useState<ContextMenuState | null>(null)
  const [ruleModal, setRuleModal] = useState<{
    indicatorId: string
    indicatorLabel: string
    initialFilePath?: string
  } | null>(null)
  const [packing, setPacking] = useState(false)
  const [packProgress, setPackProgress] = useState<{
    done: number
    total: number
    percent: number
    currentFile: string
  } | null>(null)
  const [uploadingSelected, setUploadingSelected] = useState(false)
  const [catchupProgressOpen, setCatchupProgressOpen] = useState(false)
  const [refetchQueue, setRefetchQueue] = useState<Array<{ title: string; run: CatchupRun }>>([])
  const [refetchIdx, setRefetchIdx] = useState(0)
  const [quickTaskQueue, setQuickTaskQueue] = useState<Array<{ id: string; title: string }>>([])
  const [quickTaskIdx, setQuickTaskIdx] = useState(0)
  const activeQuickTask = quickTaskQueue[quickTaskIdx] || null
  const [packModalOpen, setPackModalOpen] = useState(false)
  const [packModalMode, setPackModalMode] = useState<'zip' | 'folder'>('zip')

  const startBuiltinQueue = (queue: Array<{ id: string; title: string }>): void => {
    if (queue.length === 0) return
    setQuickTaskQueue(queue)
    setQuickTaskIdx(0)
  }

  const runSingleStationGapFill = (scopeSummary: BuiltinTaskScopeSummary): void => {
    const indDates = scopeSummary.indicator_dates || {}
    const indMonths = scopeSummary.indicator_months || {}
    const indicators = Array.from(new Set([...Object.keys(indDates), ...Object.keys(indMonths)]))
    if (indicators.length === 0) {
      message.info(`${scopeSummary.scope_name} 当前无待补缺口`)
      return
    }
    setRefetchQueue([
      {
        title: `补当前场站 · ${scopeSummary.scope_name}（${scopeSummary.gaps} 项）`,
        run: {
          login: '',
          indicators,
          indicatorDates: indDates,
          indicatorMonths: indMonths,
          outputDates: {},
          uploadProfileId: '',
          autoUpload: false,
          downloadDir: matrix?.download_dir || '',
          stationMode: 'all',
          ukeyStationIds: scopeSummary.scope_id === 'private_default' ? undefined : [scopeSummary.scope_id],
          waitForHardware: true,
          storageOverridden: false
        }
      }
    ])
    setRefetchIdx(0)
    setCatchupProgressOpen(true)
  }

  const indicatorLabels = useMemo<Record<string, string>>(() => {
    const map: Record<string, string> = {}
    if (!matrix?.data) return map
    for (const bucket of Object.values(matrix.data)) {
      for (const row of bucket.rows || []) {
        if (row.id && row.name) map[row.id] = row.name
      }
    }
    return map
  }, [matrix])

  // 无感横向滚动 refs（滑动窗口 + 像素锚定，支持向左滑至 2000-01-01、向右无限加载未来）
  const scrollRef = useRef<HTMLDivElement | null>(null)
  const initialScrolledRef = useRef(false)
  const pendingScrollToTodayRef = useRef(false)
  const scrollAnchorRef = useRef<{ date: string; relLeft: number } | null>(null)
  const extendingRef = useRef(false)
  const extendGenRef = useRef(0)
  const matrixRef = useRef<OverviewMatrixResult | null>(null)
  matrixRef.current = matrix
  const rangeRef = useRef(range)
  rangeRef.current = range

  // 默认即开启 2D 跨行跨列矩形拖选（支持同时框选日度方格与月度长条）
  const dragRectRef = useRef<{
    active: boolean
    add: boolean
    anchorRow: number
    anchorColStart: number
    anchorColEnd: number
    baseKeys: Set<string>
  } | null>(null)

  const captureScrollAnchor = useCallback((direction: 'left' | 'right'): void => {
    const el = scrollRef.current
    if (!el) return
    const ths = el.querySelectorAll<HTMLElement>('th[data-date]')
    if (ths.length === 0) return
    const elRect = el.getBoundingClientRect()
    const stickyEdge = elRect.left + 240
    let chosen: HTMLElement | null = null
    for (let i = 0; i < ths.length; i++) {
      const th = ths[i]
      if (th.getBoundingClientRect().left >= stickyEdge) {
        chosen = th
        break
      }
    }
    if (!chosen) {
      chosen = direction === 'left' ? ths[0] : ths[ths.length - 1]
    }
    const anchorDate = chosen.dataset.date
    if (anchorDate) {
      scrollAnchorRef.current = {
        date: anchorDate,
        relLeft: chosen.getBoundingClientRect().left - elRect.left
      }
    }
  }, [])

  const applyMatrixUpdate = useCallback(
    (incoming: OverviewMatrixResult, mode: 'replace' | 'merge', extendDir?: 'left' | 'right'): void => {
      if (mode === 'merge' && extendDir) {
        captureScrollAnchor(extendDir)
      }
      const next = mode === 'merge' ? mergeMatrices(matrixRef.current, incoming, extendDir) : incoming
      matrixRef.current = next
      setMatrix(next)
      const nextRange = { start: next.start, end: next.end }
      rangeRef.current = nextRange
      setRange(nextRange)
    },
    [captureScrollAnchor]
  )

  const loadRange = useCallback(
    async (
      start: string,
      end: string,
      mode: 'replace' | 'merge',
      extendDir?: 'left' | 'right',
      silent = false
    ): Promise<void> => {
      const safeStart = clampHistoryDate(start)
      const safeEnd = clampHistoryDate(end)
      if (!silent) setLoading(true)
      try {
        const res = mode === 'merge'
          ? await api.getOverviewMatrix(safeStart, safeEnd, safeStart.slice(0, 7), safeEnd.slice(0, 7))
          : await api.getOverviewMatrix(safeStart, safeEnd)
        setLoadError('')
        applyMatrixUpdate(res, mode, extendDir)
      } catch (err: unknown) {
        if (!silent || !matrixRef.current) {
          setLoadError(err instanceof Error ? err.message : '无法连接本地采集服务，请确认后端已就绪')
        }
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [applyMatrixUpdate]
  )

  const loadBuiltinSchedule = useCallback(async () => {
    try {
      const st = await api.getBuiltinTaskStatus()
      setBuiltinStatusResp(st)
    } catch {
      // ignore
    }
  }, [])

  useEffect(() => {
    void loadRange(range.start, range.end, 'replace')
    void loadBuiltinSchedule()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // 模式切换时刷新矩阵（个人单机模式会额外纳入自定义手动任务的下载目录）
  const prevPersonalRef = useRef(isPersonal)
  useEffect(() => {
    if (prevPersonalRef.current === isPersonal) return
    prevPersonalRef.current = isPersonal
    if (isPersonal) setOnlyTodayIssues(false)
    void loadRange(rangeRef.current.start, rangeRef.current.end, 'replace', undefined, true)
    if (!isPersonal) void loadBuiltinSchedule()
  }, [isPersonal, loadRange, loadBuiltinSchedule])

  // 无人值守画面自动刷新（每 30 秒静默同步本地最新采集文件，拖拽/补数弹窗期间跳过）
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (catchupProgressOpen || dragRectRef.current?.active || extendingRef.current) return
      void loadRange(rangeRef.current.start, rangeRef.current.end, 'replace', undefined, true)
      void loadBuiltinSchedule()
    }, 30000)
    return () => window.clearInterval(timer)
  }, [catchupProgressOpen, loadRange, loadBuiltinSchedule])

  useEffect(() => {
    if (!matrix || !matrix.scopes.length) return
    if (currentScope === 'all_all') {
      if (matrix.scopes.length <= 1) setCurrentScope(matrix.scopes[0].id)
      return
    }
    if (!matrix.scopes.some((s) => s.id === currentScope)) {
      setCurrentScope(matrix.scopes.length > 1 ? 'all_all' : matrix.scopes[0].id)
    }
  }, [matrix, currentScope])

  const monthGroups = useMemo<MonthGroup[]>(() => {
    const dates = matrix?.dates || []
    const groups: MonthGroup[] = []
    dates.forEach((d, colIdx) => {
      const mk = d.slice(0, 7)
      const last = groups[groups.length - 1]
      if (!last || last.monthKey !== mk) {
        groups.push({
          monthKey: mk,
          year: Number(d.slice(0, 4)),
          month: Number(d.slice(5, 7)),
          days: [d],
          startCol: colIdx,
          endCol: colIdx
        })
      } else {
        last.days.push(d)
        last.endCol = colIdx
      }
    })
    return groups
  }, [matrix?.dates])

  const privateScopes = useMemo(
    () => (matrix?.scopes || []).filter((s) => s.kind === 'private'),
    [matrix?.scopes]
  )

  // 汇总今天（公有 + 全部场站）应到位水位的更新情况
  const todayOverview = useMemo(() => {
    const baseToday = dayjs(matrix?.today || todayIso)
    let total = 0
    let ok = 0
    let miss = 0
    let part = 0
    const scopeStats: Record<string, { ok: number; miss: number; part: number; total: number }> = {}
    const issueRowKeys = new Set<string>()
    const catchupTargets: Array<{
      scopeId: string
      owner: string
      indicatorId: string
      indicator: string
      period: string
      isMonth: boolean
      status: OverviewCell['status']
    }> = []

    for (const sc of matrix?.scopes || []) {
      const rows = matrix?.data[sc.id]?.rows || []
      let scOk = 0
      let scMiss = 0
      let scPart = 0

      for (const r of rows) {
        const isMonth = r.date_kind === 'month'
        const target = isMonth
          ? baseToday.add(r.lag, 'month').format('YYYY-MM')
          : baseToday.add(r.lag, 'day').format('YYYY-MM-DD')
        const cell = r.cells[target]
        if (!cell || cell.status === 'future' || cell.status === 'no_data') continue
        total++
        if (cell.status === 'ok') {
          ok++
          scOk++
        } else if (cell.status === 'miss') {
          miss++
          scMiss++
          issueRowKeys.add(`${sc.id}|${r.id}`)
          catchupTargets.push({
            scopeId: sc.id,
            owner: sc.name,
            indicatorId: r.id,
            indicator: r.name,
            period: target,
            isMonth,
            status: cell.status
          })
        } else {
          part++
          scPart++
          issueRowKeys.add(`${sc.id}|${r.id}`)
          catchupTargets.push({
            scopeId: sc.id,
            owner: sc.name,
            indicatorId: r.id,
            indicator: r.name,
            period: target,
            isMonth,
            status: cell.status
          })
        }
      }

      scopeStats[sc.id] = { ok: scOk, miss: scMiss, part: scPart, total: scOk + scMiss + scPart }
    }

    return { total, ok, miss, part, issueCount: miss + part, scopeStats, issueRowKeys, catchupTargets }
  }, [matrix, todayIso])

  const visibleGroups = useMemo(() => {
    if (!matrix) return []
    if (onlyTodayIssues) {
      return matrix.scopes
        .map((sc) => ({
          scope: sc,
          rows: sortRowsByDimension(
            (matrix.data[sc.id]?.rows || []).filter((r) =>
              todayOverview.issueRowKeys.has(`${sc.id}|${r.id}`)
            )
          )
        }))
        .filter((g) => g.rows.length > 0)
    }
    if (currentScope === 'all_all') {
      return matrix.scopes.map((sc) => ({
        scope: sc,
        rows: sortRowsByDimension(matrix.data[sc.id]?.rows || [])
      }))
    }
    const sc = matrix.scopes.find((s) => s.id === currentScope)
    if (!sc) return []
    return [{ scope: sc, rows: sortRowsByDimension(matrix.data[sc.id]?.rows || []) }]
  }, [matrix, currentScope, onlyTodayIssues, todayOverview.issueRowKeys])

  const flatRows = useMemo<FlatVisibleRow[]>(() => {
    const out: FlatVisibleRow[] = []
    for (const g of visibleGroups) {
      for (const r of g.rows) {
        out.push({ rowIndex: out.length, scope: g.scope, row: r })
      }
    }
    return out
  }, [visibleGroups])

  const rowIndexMap = useMemo(() => {
    const map = new Map<string, number>()
    for (const fr of flatRows) {
      map.set(`${fr.scope.id}|${fr.row.id}`, fr.rowIndex)
    }
    return map
  }, [flatRows])

  const scrollToTodayNow = useCallback((smooth = false) => {
    const el = scrollRef.current
    const cur = matrixRef.current
    if (!el || !cur) return
    const step = CELL_STEP[density]
    const visibleDateWidth = Math.max(200, el.clientWidth - 240)
    const futurePaddingPx = Math.min(visibleDateWidth * 0.3, 11 * step)
    const todayTh = el.querySelector<HTMLElement>(`th[data-date="${cur.today}"]`)
    let todayOffset: number | null = null
    if (todayTh) {
      todayOffset = todayTh.getBoundingClientRect().left - el.getBoundingClientRect().left + el.scrollLeft - 240
    } else {
      const todayIndex = cur.dates.indexOf(cur.today)
      if (todayIndex >= 0) todayOffset = todayIndex * step
    }
    if (todayOffset === null) return
    const targetLeft = Math.max(0, todayOffset - (visibleDateWidth - futurePaddingPx))
    el.scrollTo({ left: targetLeft, behavior: smooth ? 'smooth' : 'auto' })
  }, [density])

  const scrollToToday = useCallback((smooth = false) => {
    const cur = matrixRef.current
    if (!cur) return
    if (cur.dates.includes(cur.today)) {
      scrollToTodayNow(smooth)
      return
    }
    const defaultStart = dayjs(cur.today).subtract(INITIAL_PAST_DAYS, 'day').format('YYYY-MM-DD')
    const defaultEnd = dayjs(cur.today).add(INITIAL_FUTURE_DAYS, 'day').format('YYYY-MM-DD')
    pendingScrollToTodayRef.current = true
    void loadRange(defaultStart, defaultEnd, 'replace')
  }, [scrollToTodayNow, loadRange])

  useLayoutEffect(() => {
    const el = scrollRef.current
    if (!el || !matrix) return
    if (scrollAnchorRef.current) {
      const { date: anchorDate, relLeft } = scrollAnchorRef.current
      scrollAnchorRef.current = null
      const th = el.querySelector<HTMLElement>(`th[data-date="${anchorDate}"]`)
      if (th) {
        const afterRel = th.getBoundingClientRect().left - el.getBoundingClientRect().left
        el.scrollLeft = Math.max(0, el.scrollLeft + (afterRel - relLeft))
      }
      extendingRef.current = false
      return
    }
    if (pendingScrollToTodayRef.current && matrix.dates.length > 0) {
      pendingScrollToTodayRef.current = false
      scrollToTodayNow(false)
      return
    }
    if (!initialScrolledRef.current && matrix.dates.length > 0) {
      initialScrolledRef.current = true
      scrollToTodayNow(false)
    }
  }, [matrix?.start, matrix?.end, matrix?.dates.length, scrollToTodayNow, matrix])

  const handleHorizontalScroll = useCallback(() => {
    setCtxMenu(null)
    const el = scrollRef.current
    const cur = matrixRef.current
    if (!el || !cur || extendingRef.current) return

    const threshold = 280
    const curStart = cur.start || rangeRef.current.start
    if (el.scrollLeft < threshold && curStart > MIN_HISTORY_DATE) {
      const gen = ++extendGenRef.current
      extendingRef.current = true
      const prevEnd = dayjs(curStart).subtract(1, 'day').format('YYYY-MM-DD')
      const newStart = clampHistoryDate(dayjs(curStart).subtract(SCROLL_CHUNK_DAYS, 'day').format('YYYY-MM-DD'))
      void loadRange(newStart, prevEnd, 'merge', 'left').finally(() => {
        window.setTimeout(() => {
          if (extendGenRef.current === gen) extendingRef.current = false
        }, 80)
      })
      return
    }

    const remainRight = el.scrollWidth - el.scrollLeft - el.clientWidth
    if (remainRight < threshold) {
      const gen = ++extendGenRef.current
      extendingRef.current = true
      const curEnd = cur.end || rangeRef.current.end
      const nextStart = dayjs(curEnd).add(1, 'day').format('YYYY-MM-DD')
      const newEnd = dayjs(curEnd).add(SCROLL_CHUNK_DAYS, 'day').format('YYYY-MM-DD')
      void loadRange(nextStart, newEnd, 'merge', 'right').finally(() => {
        window.setTimeout(() => {
          if (extendGenRef.current === gen) extendingRef.current = false
        }, 80)
      })
    }
  }, [loadRange])

  const handleWheel = useCallback((e: React.WheelEvent<HTMLDivElement>) => {
    if (!e.shiftKey || !scrollRef.current) return
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      e.preventDefault()
      scrollRef.current.scrollLeft += e.deltaY
    }
  }, [])

  const openNativeFile = useCallback(async (cell: OverviewCell, _fallbackName: string): Promise<void> => {
    if (cell.status === 'miss') {
      message.warning('本地暂无该文件，可右键点击「重采」')
      return
    }
    if (cell.file_path && window.api?.openFile) {
      await window.api.openFile(cell.file_path)
    } else {
      message.warning('本地未找到该文件路径')
    }
  }, [message])

  useEffect(() => {
    const onMouseUp = (): void => {
      dragRectRef.current = null
    }
    const onWindowClick = (): void => {
      setCtxMenu(null)
    }
    const onKeyDown = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') {
        if (ctxMenu) setCtxMenu(null)
        else if (cartExpanded) setCartExpanded(false)
      }
    }
    window.addEventListener('mouseup', onMouseUp)
    window.addEventListener('click', onWindowClick)
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.removeEventListener('mouseup', onMouseUp)
      window.removeEventListener('click', onWindowClick)
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [ctxMenu, cartExpanded])

  const applyRectSelection = useCallback((
    baseKeys: Set<string>,
    add: boolean,
    r1: number,
    r2: number,
    cStart1: number,
    cEnd1: number,
    cStart2: number,
    cEnd2: number
  ) => {
    if (!matrix) return
    const rLo = Math.min(r1, r2)
    const rHi = Math.max(r1, r2)
    const cLo = Math.min(cStart1, cStart2)
    const cHi = Math.max(cEnd1, cEnd2)
    const next = new Set(baseKeys)

    for (let rIdx = rLo; rIdx <= rHi; rIdx++) {
      const fr = flatRows[rIdx]
      if (!fr) continue
      if (fr.row.date_kind === 'month') {
        for (const g of monthGroups) {
          if (g.endCol < cLo || g.startCol > cHi) continue
          const cell = fr.row.cells[g.monthKey]
          if (!cell || cell.status === 'future') continue
          const k = `${fr.scope.id}|${fr.row.id}|${g.monthKey}`
          if (add) next.add(k)
          else next.delete(k)
        }
      } else {
        for (let c = cLo; c <= cHi; c++) {
          const d = matrix.dates[c]
          if (!d) continue
          const cell = fr.row.cells[d]
          if (!cell || cell.status === 'future') continue
          const k = `${fr.scope.id}|${fr.row.id}|${d}`
          if (add) next.add(k)
          else next.delete(k)
        }
      }
    }
    setSelectedKeys(next)
  }, [matrix, flatRows, monthGroups])

  const onCellMouseDown = useCallback((
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => {
    if (e.button !== 0 || cell.status === 'future') return
    setCtxMenu(null)
    const rowIndex = rowIndexMap.get(`${scope.id}|${row.id}`)
    if (rowIndex === undefined) return
    const key = `${scope.id}|${row.id}|${period}`
    const add = !selectedKeys.has(key)
    const baseKeys = new Set(selectedKeys)
    dragRectRef.current = {
      active: true,
      add,
      anchorRow: rowIndex,
      anchorColStart: colStart,
      anchorColEnd: colEnd,
      baseKeys
    }
    applyRectSelection(baseKeys, add, rowIndex, rowIndex, colStart, colEnd, colStart, colEnd)
  }, [rowIndexMap, selectedKeys, applyRectSelection])

  const onCellMouseEnter = useCallback((
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => {
    setTip({
      x: Math.min(window.innerWidth - 356, e.clientX + 14),
      y: Math.min(window.innerHeight - 140, e.clientY + 14),
      owner: scope.name,
      isPublic: scope.kind === 'public' || scope.id === 'public',
      indicator: row.name,
      period,
      isMonth: row.date_kind === 'month',
      cell
    })

    const drag = dragRectRef.current
    if (!drag || !drag.active) return
    const rowIndex = rowIndexMap.get(`${scope.id}|${row.id}`)
    if (rowIndex === undefined) return
    applyRectSelection(
      drag.baseKeys,
      drag.add,
      drag.anchorRow,
      rowIndex,
      drag.anchorColStart,
      drag.anchorColEnd,
      colStart,
      colEnd
    )
  }, [rowIndexMap, applyRectSelection])

  const onCellContextMenu = useCallback((
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    cell: OverviewCell
  ) => {
    e.preventDefault()
    if (cell.status === 'future') return
    setTip(null)
    const menuW = 224
    const menuH = 196
    setCtxMenu({
      x: Math.min(window.innerWidth - menuW - 8, e.clientX),
      y: Math.min(window.innerHeight - menuH - 8, e.clientY),
      scopeId: scope.id,
      ownerName: scope.name,
      isPublic: scope.kind === 'public' || scope.id === 'public',
      row,
      period,
      cell
    })
  }, [])

  // 已选数据清单
  const selectedItems = useMemo(() => {
    if (!matrix || selectedKeys.size === 0) return []
    const out: Array<{
      key: string
      rawKey: string
      scopeId: string
      owner: string
      indicatorId: string
      indicator: string
      isMonth: boolean
      period: string
      cell: OverviewCell
    }> = []
    const dedup = new Set<string>()

    selectedKeys.forEach((rawKey) => {
      const [sid, indId, period] = rawKey.split('|')
      const sc = matrix.scopes.find((s) => s.id === sid)
      const targetScopes =
        applyAllStations && sc?.kind === 'private' ? privateScopes : sc ? [sc] : []
      for (const tsc of targetScopes) {
        const row = matrix.data[tsc.id]?.rows.find((r) => r.id === indId)
        const cell = row?.cells[period]
        if (!row || !cell || cell.status === 'future') continue
        const dk = `${tsc.id}|${row.id}|${period}`
        if (dedup.has(dk)) continue
        dedup.add(dk)
        out.push({
          key: dk,
          rawKey,
          scopeId: tsc.id,
          owner: tsc.name,
          indicatorId: row.id,
          indicator: row.name,
          isMonth: row.date_kind === 'month',
          period,
          cell
        })
      }
    })
    out.sort((a, b) => (a.scopeId === b.scopeId ? (a.indicatorId === b.indicatorId ? a.period.localeCompare(b.period) : a.indicator.localeCompare(b.indicator)) : a.scopeId.localeCompare(b.scopeId)))
    return out
  }, [matrix, selectedKeys, applyAllStations, privateScopes])

  const cartGroups = useMemo(() => {
    const map = new Map<string, {
      groupKey: string
      scopeId: string
      owner: string
      indicatorId: string
      indicator: string
      isMonth: boolean
      items: typeof selectedItems
    }>()
    for (const it of selectedItems) {
      const gk = `${it.scopeId}|${it.indicatorId}`
      const existing = map.get(gk)
      if (existing) existing.items.push(it)
      else {
        map.set(gk, {
          groupKey: gk,
          scopeId: it.scopeId,
          owner: it.owner,
          indicatorId: it.indicatorId,
          indicator: it.indicator,
          isMonth: it.isMonth,
          items: [it]
        })
      }
    }
    return Array.from(map.values())
  }, [selectedItems])

  const cartSummary = useMemo(() => {
    let ok = 0
    let part = 0
    let miss = 0
    let hasPrivate = false
    for (const item of selectedItems) {
      if (item.scopeId !== 'public') hasPrivate = true
      if (item.cell.status === 'ok') ok++
      else if (item.cell.status === 'miss') miss++
      else part++
    }
    return { total: selectedItems.length, ok, part, miss, hasPrivate }
  }, [selectedItems])

  const packableItems = useMemo<OverviewPackItemPayload[]>(() => {
    const out: OverviewPackItemPayload[] = []
    for (const it of selectedItems) {
      const multi = Array.isArray(it.cell.files) ? it.cell.files.filter(Boolean) : []
      const single = it.cell.file_path || ''
      if (multi.length === 0 && !single) continue
      out.push({
        owner: it.owner,
        indicator: it.indicator,
        indicator_id: it.indicatorId,
        date: it.period,
        file_path: single || multi[0] || '',
        ...(multi.length > 0 ? { files: multi } : {})
      })
    }
    return out
  }, [selectedItems])

  const openPackModal = (mode: 'zip' | 'folder'): void => {
    if (selectedItems.length === 0 || packing) return
    if (packableItems.length === 0) {
      message.warning('所选格子里暂无本地文件，可先点击「重采缺口」下载')
      return
    }
    setPackModalMode(mode)
    setPackModalOpen(true)
  }

  const handleManualUploadSelected = async (): Promise<void> => {
    if (selectedItems.length === 0 || uploadingSelected) return
    const seenPaths = new Set<string>()
    const paths: string[] = []
    for (const it of selectedItems) {
      const cands = Array.isArray(it.cell.files) && it.cell.files.length > 0
        ? it.cell.files
        : (it.cell.file_path ? [it.cell.file_path] : [])
      for (const p of cands) {
        if (p && !seenPaths.has(p)) {
          seenPaths.add(p)
          paths.push(p)
        }
      }
    }
    if (paths.length === 0) {
      message.warning('所选格子里暂无本地文件可补传')
      return
    }
    modal.confirm({
      title: `确认手动补传 ${paths.length} 个本地文件到云端？`,
      okText: '立即补传',
      cancelText: '取消',
      content: (
        <div style={{ fontSize: 13, lineHeight: 1.65 }}>
          <div>将使用「设置 → 数据上传」中当前启用的上传目标推送所选存量/历史文件。</div>
          <div style={{ fontSize: 12, color: '#8c929a', marginTop: 4 }}>
            注：日常自动上传默认仅推送近期日常产物，历史旧数据与手工存量在此按需手动补传。
          </div>
        </div>
      ),
      onOk: async () => {
        setUploadingSelected(true)
        try {
          const res = await api.uploadOverviewSelected({ paths })
          if (res.ok) {
            message.success(`已通过「${res.profile_name}」补传 ${res.uploaded_count} 个文件`)
          } else {
            message.warning(res.message || '补传未全部成功，请查看执行日志')
          }
        } catch (err: unknown) {
          message.error(err instanceof Error ? err.message : '手动补传失败')
        } finally {
          setUploadingSelected(false)
        }
      }
    })
  }

  const handlePackDownload = async (
    mode: 'zip' | 'folder',
    layout: OverviewPackLayout = 'original',
    customStructure = ''
  ): Promise<void> => {
    if (packableItems.length === 0 || packing) return

    // 始终调起本机文件夹选择器（与设置里的采集下载目录完全独立）
    const pickedDir = window.api?.pickDir ? await window.api.pickDir() : null
    if (!pickedDir) return

    setPackModalOpen(false)
    const packLabel = `电力数据取数包_${dayjs().format('YYYYMMDD_HHmm')}`
    const packFilename = mode === 'zip' ? `${packLabel}.zip` : packLabel

    setPacking(true)
    setPackProgress({ done: 0, total: packableItems.length, percent: 0, currentFile: '正在开始…' })
    try {
      const url = await backendUrl('/api/overview/pack/stream')
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          items: packableItems,
          target_path: pickedDir,
          mode,
          layout,
          filename: packFilename,
          custom_structure: layout === 'custom_structure' ? customStructure : ''
        })
      })
      if (!res.ok || !res.body) {
        throw new Error(`导出请求失败 (HTTP ${res.status})`)
      }
      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buf = ''
      let finalResult: { ok?: boolean; count?: number; output?: string; error?: string } | null = null

      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buf += decoder.decode(value, { stream: true })
        const lines = buf.split('\n')
        buf = lines.pop() || ''
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue
          try {
            const ev = JSON.parse(line.slice(6)) as {
              event?: string
              done?: number
              total?: number
              percent?: number
              current_file?: string
              ok?: boolean
              count?: number
              output?: string
              error?: string
            }
            if (ev.event === 'progress') {
              setPackProgress({
                done: ev.done ?? 0,
                total: ev.total ?? packableItems.length,
                percent: ev.percent ?? 0,
                currentFile: ev.current_file || ''
              })
            } else if (ev.event === 'done') {
              finalResult = ev
            }
          } catch { /* ignore malformed chunk */ }
        }
      }

      if (finalResult?.ok) {
        message.success(`已导出 ${finalResult.count ?? packableItems.length} 份最新文件`)
        if (mode === 'zip' && finalResult.output && window.api?.revealFile) {
          await window.api.revealFile(finalResult.output)
        } else if (mode === 'folder' && finalResult.output && window.api?.openDir) {
          await window.api.openDir(finalResult.output)
        }
        setSelectedKeys(new Set())
        setCartExpanded(false)
      } else {
        message.error(finalResult?.error || '打包导出失败')
      }
    } catch (err) {
      message.error(err instanceof Error ? err.message : '打包失败')
    } finally {
      setPacking(false)
      setPackProgress(null)
    }
  }

  const executeCatchupBatches = (
    items: Array<{
      scopeId: string
      owner: string
      indicatorId: string
      indicator: string
      period: string
      isMonth?: boolean
      status?: OverviewCell['status']
    }>,
    clearSelectionAfter = false
  ): void => {
    // 按公有 / 各私有场站拆批串行执行，避免公有与不同场站 UKey 上下文混跑
    const byScope = new Map<string, { scopeId: string; owner: string; list: typeof items }>()
    for (const it of items) {
      const existing = byScope.get(it.scopeId)
      if (existing) existing.list.push(it)
      else byScope.set(it.scopeId, { scopeId: it.scopeId, owner: it.owner, list: [it] })
    }

    const scopeBatches = Array.from(byScope.values())
    const built: Array<{ title: string; run: CatchupRun }> = scopeBatches.map((grp, idx) => {
      const indicatorDates: Record<string, string[]> = {}
      const indicatorMonths: Record<string, string[]> = {}
      const indSet = new Set<string>()
      for (const it of grp.list) {
        indSet.add(it.indicatorId)
        if (it.isMonth || it.period.length === 7) {
          const list = indicatorMonths[it.indicatorId] || []
          if (!list.includes(it.period)) list.push(it.period)
          indicatorMonths[it.indicatorId] = list.sort()
        } else {
          const list = indicatorDates[it.indicatorId] || []
          if (!list.includes(it.period)) list.push(it.period)
          indicatorDates[it.indicatorId] = list.sort()
        }
      }
      const indicators = Array.from(indSet)
      const isPublic = grp.scopeId === 'public'
      const batchPrefix = scopeBatches.length > 1 ? `(${idx + 1}/${scopeBatches.length}) ` : ''
      return {
        title: `重采 ${batchPrefix}${grp.owner} · ${indicators.length} 项指标`,
        run: {
          login: '',
          indicators,
          indicatorDates,
          indicatorMonths,
          outputDates: {},
          uploadProfileId: '',
          autoUpload: false,
          downloadDir: matrix?.download_dir || '',
          stationMode: isPublic ? 'any_one' : 'all',
          ukeyStationIds: isPersonal || isPublic || grp.scopeId === 'private_default' ? undefined : [grp.scopeId],
          waitForHardware: !isPersonal,
          storageOverridden: false
        }
      }
    })

    if (clearSelectionAfter) {
      setSelectedKeys(new Set())
      setCartExpanded(false)
    }
    setRefetchQueue(built)
    setRefetchIdx(0)
    setCatchupProgressOpen(true)
  }

  const triggerCatchupForItems = (
    items: Array<{
      scopeId: string
      owner: string
      indicatorId: string
      indicator: string
      period: string
      isMonth?: boolean
      status?: OverviewCell['status']
    }>,
    clearSelectionAfter = false
  ): void => {
    if (items.length === 0) return
    const okCount = items.filter((it) => it.status === 'ok').length
    const scopeCounts = new Map<string, number>()
    for (const it of items) {
      const label = it.scopeId === 'public' ? '公有' : it.owner
      scopeCounts.set(label, (scopeCounts.get(label) || 0) + 1)
    }
    const scopeSummary = Array.from(scopeCounts.entries())
      .map(([name, cnt]) => `${name} ${cnt} 份`)
      .join(' · ')

    modal.confirm({
      title: `确认重采 ${items.length} 份数据？`,
      okText: '开始重采',
      cancelText: '取消',
      content: (
        <div style={{ fontSize: 13, lineHeight: 1.65, color: 'var(--app-text, #374151)' }}>
          <div>范围：{scopeSummary}</div>
          {okCount > 0 && (
            <div style={{ color: '#10b981' }}>
              其中 {okCount} 份当前已到位，重采后将对比哈希覆盖更新。
            </div>
          )}
          <div style={{ fontSize: 12, color: '#8c929a', marginTop: 4 }}>
            {isPersonal
              ? '执行前将自动检测本机网络与 U-Key 状态；执行过程将显式打开浏览器。'
              : '执行过程将显式打开浏览器；若当前有自动采集任务正在运行，会自动单轨排队等待完成后执行，不产生冲突。'}
          </div>
        </div>
      ),
      onOk: () => {
        gateRun('开始重采', () => executeCatchupBatches(items, clearSelectionAfter))
      }
    })
  }

  const totalColumns = (matrix?.dates.length || 0) + Math.max(0, monthGroups.length - 1) + 1

  const retentionByScope = useMemo<Record<string, ScopeRetentionStat>>(() => {
    const map: Record<string, ScopeRetentionStat> = {}
    const items = builtinStatusResp?.items || {}
    const pub = items.builtin_public
    const pri = items.builtin_private
    if (pub) {
      map.public = {
        retentionDays: pub.retention_days || 30,
        startDate: pub.start_date || '',
        endDate: pub.end_date || '',
        ok: pub.ok_cells,
        total: pub.total_cells,
        miss: pub.missing_cells,
        incomplete: pub.incomplete_cells,
        gaps: pub.total_gaps,
        pct: pub.total_cells > 0 ? pub.fill_rate_pct : 100,
        isPublic: true
      }
    }
    if (pri) {
      for (const s of pri.scopes || []) {
        const pct = s.total > 0 ? Math.round((s.ok * 1000) / s.total) / 10 : 100
        map[s.scope_id] = {
          retentionDays: pri.retention_days || 60,
          startDate: pri.start_date || '',
          endDate: pri.end_date || '',
          ok: s.ok,
          total: s.total,
          miss: s.miss,
          incomplete: s.incomplete,
          gaps: s.gaps,
          pct,
          isPublic: false
        }
      }
      map.__private_all = {
        retentionDays: pri.retention_days || 60,
        startDate: pri.start_date || '',
        endDate: pri.end_date || '',
        ok: pri.ok_cells,
        total: pri.total_cells,
        miss: pri.missing_cells,
        incomplete: pri.incomplete_cells,
        gaps: pri.total_gaps,
        pct: pri.total_cells > 0 ? pri.fill_rate_pct : 100,
        isPublic: false
      }
    }
    if (pub || pri) {
      const ok = (pub?.ok_cells || 0) + (pri?.ok_cells || 0)
      const total = (pub?.total_cells || 0) + (pri?.total_cells || 0)
      const miss = (pub?.missing_cells || 0) + (pri?.missing_cells || 0)
      const incomplete = (pub?.incomplete_cells || 0) + (pri?.incomplete_cells || 0)
      const gaps = (pub?.total_gaps || 0) + (pri?.total_gaps || 0)
      const starts = [pub?.start_date, pri?.start_date].filter((x): x is string => Boolean(x)).sort()
      const ends = [pub?.end_date, pri?.end_date].filter((x): x is string => Boolean(x)).sort()
      map.all_all = {
        retentionDays: Math.max(pub?.retention_days || 0, pri?.retention_days || 0) || 30,
        startDate: starts[0] || '',
        endDate: ends[ends.length - 1] || '',
        ok,
        total,
        miss,
        incomplete,
        gaps,
        pct: total > 0 ? Math.round((ok * 1000) / total) / 10 : 100,
        isPublic: false
      }
    }
    return map
  }, [builtinStatusResp])

  const renderRetentionTooltip = (label: string, stat?: ScopeRetentionStat): JSX.Element => {
    if (!stat) return <span>{label}</span>
    const isFull = stat.gaps === 0 && stat.total > 0
    return (
      <div style={{ fontSize: 12, lineHeight: 1.65 }}>
        <div style={{ fontWeight: 600 }}>
          {label} · 维护范围 {stat.startDate.slice(5)} ～ {stat.endDate.slice(5)}（近 {stat.retentionDays} 天）
        </div>
        <div>
          本机到位 <strong>{stat.ok}/{stat.total}</strong>（{stat.pct}%）
          {isFull ? ' · 已全满' : ` · 待补 ${stat.gaps}`}
        </div>
        {!isFull && (
          <div style={{ opacity: 0.85 }}>
            缺失 {stat.miss} · 空表/残缺 {stat.incomplete}
          </div>
        )}
      </div>
    )
  }

  const statusLabel = (s: OverviewCell['status']): string => {
    if (s === 'ok') return '完整到位'
    if (s === 'partial') return '部分有数（缺 Sheet 或缺列）'
    if (s === 'empty') return '空表头 / 全 0'
    if (s === 'miss') return '缺失未到'
    if (s === 'no_data') return '已确认无数据（已免自动重试）'
    return '未到水位期'
  }

  return (
    <div className="overview-page">
      {/* 顶部控制条 */}
      <div className="overview-toolbar">
        <div className="overview-scopes">
          {(matrix?.scopes.length || 0) > 1 && (() => {
            const allRet = isPersonal ? undefined : retentionByScope.all_all
            const allStats = Object.values(todayOverview.scopeStats)
            const hasMiss = allStats.some((s) => s.miss > 0)
            const hasPart = allStats.some((s) => s.part > 0)
            const allLvl: 'err' | 'warn' | 'ok' = isPersonal ? 'ok' : (hasMiss ? 'err' : hasPart ? 'warn' : 'ok')
            const ringCol = allRet ? quotaColor(allRet) : '#10B981'
            const pctStr = allRet && allRet.total > 0 ? `${Math.round(allRet.pct)}%` : ''
            return (
              <>
                <Tooltip
                  title={
                    isPersonal
                      ? '查看本机全部已下载数据（拖拽可框选重采或打包导出）'
                      : (allRet ? renderRetentionTooltip('全部总览', allRet) : `全部总览 · 今日到位 ${todayOverview.ok}/${todayOverview.total}`)
                  }
                  placement="bottom"
                >
                  <button
                    type="button"
                    className={`overview-scope-btn${!onlyTodayIssues && currentScope === 'all_all' ? ' active' : ''}`}
                    onClick={() => {
                      setOnlyTodayIssues(false)
                      setCurrentScope('all_all')
                    }}
                  >
                    {allRet ? (
                      <QuotaRing pct={allRet.pct} size={16} stroke={2.4} color={ringCol} />
                    ) : (
                      <i className={`overview-dot ${allLvl}`} />
                    )}
                    <span>全部总览</span>
                    {pctStr && <span className="overview-scope-pct" style={{ color: allRet?.gaps === 0 ? '#059669' : undefined }}>{pctStr}</span>}
                  </button>
                </Tooltip>
                <span className="overview-scope-sep" />
              </>
            )
          })()}
          {(matrix?.scopes || []).map((sc, idx) => {
            const prev = idx > 0 ? matrix?.scopes[idx - 1] : null
            const needSep = prev && prev.kind !== sc.kind
            const st = todayOverview.scopeStats[sc.id]
            const lvl: 'err' | 'warn' | 'ok' = isPersonal ? 'ok' : (st?.miss ? 'err' : st?.part ? 'warn' : 'ok')
            const scRet = isPersonal ? undefined : retentionByScope[sc.id]
            const ringCol = scRet ? quotaColor(scRet) : '#10B981'
            const pctStr = scRet && scRet.total > 0 ? `${Math.round(scRet.pct)}%` : ''
            const fallbackTip = isPersonal
              ? `查看「${sc.name}」本机已下载数据`
              : (st
                ? `今日到位 ${st.ok}/${st.total}${st.miss ? ` · 缺 ${st.miss}` : ''}${st.part ? ` · 空/残 ${st.part}` : ''}`
                : sc.name)
            return (
              <span key={sc.id} style={{ display: 'inline-flex', alignItems: 'center' }}>
                {needSep && <span className="overview-scope-sep" />}
                <Tooltip title={scRet ? renderRetentionTooltip(sc.name, scRet) : fallbackTip} placement="bottom">
                  <button
                    type="button"
                    className={`overview-scope-btn${!onlyTodayIssues && currentScope === sc.id ? ' active' : ''}`}
                    onClick={() => {
                      setOnlyTodayIssues(false)
                      setCurrentScope(sc.id)
                    }}
                  >
                    {scRet ? (
                      <QuotaRing pct={scRet.pct} size={16} stroke={2.4} color={ringCol} />
                    ) : (
                      <i className={`overview-dot ${lvl}`} />
                    )}
                    <span>{sc.name}</span>
                    {pctStr && <span className="overview-scope-pct" style={{ color: scRet?.gaps === 0 ? '#059669' : undefined }}>{pctStr}</span>}
                  </button>
                </Tooltip>
              </span>
            )
          })}
        </div>

        <Space size={8} wrap>
          <Segmented
            value={density}
            onChange={(v) => setDensity(v as Density)}
            options={[
              { label: '密', value: 'compact' },
              { label: '标准', value: 'normal' },
              { label: '大', value: 'large' }
            ]}
          />
          <Button icon={<AimOutlined />} onClick={() => scrollToToday(true)}>
            回到今天
          </Button>
          <Button
            icon={<ReloadOutlined spin={loading} />}
            onClick={() => void loadRange(range.start, range.end, 'replace')}
          />
        </Space>
      </div>

      {loadError && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 10, flexShrink: 0 }}
          message="数据总览加载失败（未显示模拟数据）"
          description={loadError}
          action={
            <Button onClick={() => void loadRange(range.start, range.end, 'replace')}>
              重试
            </Button>
          }
        />
      )}

      {/* 主热力矩阵卡片 */}
      <div className="overview-card">
        <div className="overview-legend-bar">
          <div className="overview-legend-items">
            <span className="overview-lg"><i className="overview-lg-box ok" /> 完整到位</span>
            <span className="overview-lg"><i className="overview-lg-box partial" /> 部分有数（缺 Sheet/列）</span>
            <span className="overview-lg"><i className="overview-lg-box empty" /> 空表头 / 全 0</span>
            <span className="overview-lg"><i className="overview-lg-box miss" /> 缺失未到</span>
            <span className="overview-lg"><i className="overview-lg-box no_data" /> 已确认无数据</span>
            <span className="overview-lg"><i className="overview-lg-box future" /> 未到水位期</span>
            <span className="overview-lg"><i className="overview-lg-box upd" /> 今日覆盖更新</span>
          </div>
          <div className="overview-legend-right">
            {isPersonal ? (
              <Tooltip title="检测本机网络与 U-Key 状态">
                <Button
                  size="small"
                  icon={<SafetyCertificateOutlined />}
                  loading={personalChecking}
                  onClick={openManualCheck}
                >
                  环境自检
                </Button>
              </Tooltip>
            ) : (
            <>
            {(() => {
              const items = builtinStatusResp?.items || {}
              const pubPlan = items.builtin_public
              const privPlan = items.builtin_private
              const pubHasGap = Boolean(pubPlan && pubPlan.total_gaps > 0)
              const privHasGap = Boolean(privPlan && privPlan.total_gaps > 0)
              const privGapScopes = (privPlan?.scopes || []).filter((s) => s.gaps > 0)
              const privStationCount = privGapScopes.length

              let activeSched: TaskScheduleInfo | null | undefined = null
              let activePlan: BuiltinTaskStatusItem | null | undefined = null
              let extraPlans: Array<{ title: string; plan: BuiltinTaskStatusItem }> | undefined = undefined
              let prefix = ''
              let focusScope: string | undefined = undefined

              if (currentScope === 'public') {
                activePlan = pubPlan
                activeSched = pubPlan?.schedule
                prefix = '公有'
              } else if (currentScope === 'all_all') {
                activeSched = builtinStatusResp?.next_overall || privPlan?.schedule || pubPlan?.schedule
                if (pubHasGap && privHasGap && pubPlan && privPlan) {
                  activePlan = activeSched?.task_id === 'builtin_private' ? privPlan : pubPlan
                  extraPlans = activePlan === pubPlan
                    ? [{ title: '私有', plan: privPlan }]
                    : [{ title: '公有', plan: pubPlan }]
                } else {
                  activePlan = privHasGap ? privPlan : (pubHasGap ? pubPlan : (privPlan || pubPlan))
                }
                prefix = activeSched?.task_name || ''
              } else {
                activePlan = privPlan
                activeSched = privPlan?.schedule
                prefix = '私有'
                focusScope = currentScope
              }
              if (!activeSched) return null

              const hasGapFill = currentScope === 'all_all'
                ? (pubHasGap || privHasGap)
                : (activeSched.next_run_kind === 'gap_retry' || activeSched.next_run_kind === 'daily_fill')

              let chipText = ''
              if (!activeSched.enabled) {
                chipText = `${prefix}自动调度已停用`
              } else if (currentScope === 'all_all' && pubHasGap && privHasGap) {
                const privSummary = privStationCount > 1
                  ? `私有${privStationCount}站缺${privPlan!.total_gaps}`
                  : `私有缺${privPlan!.total_gaps}`
                chipText = `下次 ${activeSched.next_run_label}（公有缺${pubPlan!.total_gaps} · ${privSummary}）`
              } else {
                chipText = `${prefix}下次 ${activeSched.next_run_label}${activeSched.countdown_text ? `（${activeSched.countdown_text}）` : ''}`
              }

              // 构造 Bambu Studio 风格的「主按钮 + 下拉选项」补缺动作
              const runPublic = (): void => startBuiltinQueue([{ id: 'builtin_public', title: '公有补缺' }])
              const runAllPrivate = (): void => startBuiltinQueue([{ id: 'builtin_private', title: '全部私有补缺' }])
              const runBoth = (): void => startBuiltinQueue([
                { id: 'builtin_public', title: '(1/2) 公有补缺' },
                { id: 'builtin_private', title: '(2/2) 全部私有补缺' }
              ])

              type BackfillAction = { key: string; label: string; onRun: () => void }
              let primaryBtn: { label: string; tip: string; onRun: () => void } | null = null
              let menuActions: BackfillAction[] = []

              if (currentScope === 'all_all') {
                if (pubHasGap && privHasGap) {
                  primaryBtn = {
                    label: '全部补缺',
                    tip: `依次补采公有（${pubPlan!.total_gaps} 项）与全部私有（${privPlan!.total_gaps} 项）`,
                    onRun: runBoth
                  }
                  menuActions = [
                    { key: 'both', label: `全部补缺（公有 ${pubPlan!.total_gaps} + 私有 ${privPlan!.total_gaps}）`, onRun: runBoth },
                    { key: 'public', label: `仅补公有（${pubPlan!.total_gaps} 项）`, onRun: runPublic },
                    { key: 'private', label: `仅补全部私有（${privStationCount > 0 ? `${privStationCount} 站 · ` : ''}${privPlan!.total_gaps} 项）`, onRun: runAllPrivate }
                  ]
                } else if (pubHasGap) {
                  primaryBtn = { label: '补公有数据', tip: `立即补采公有缺口（${pubPlan!.total_gaps} 项）`, onRun: runPublic }
                } else if (privHasGap) {
                  primaryBtn = { label: '补全部私有', tip: `立即补采全部私有场站缺口（${privPlan!.total_gaps} 项）`, onRun: runAllPrivate }
                }
              } else if (currentScope === 'public') {
                if (pubHasGap) {
                  primaryBtn = { label: '补公有数据', tip: `立即补采公有缺口（${pubPlan!.total_gaps} 项）`, onRun: runPublic }
                  if (privHasGap) {
                    menuActions = [
                      { key: 'public', label: `仅补公有数据（${pubPlan!.total_gaps} 项）`, onRun: runPublic },
                      { key: 'private', label: `补全部私有（${privStationCount > 0 ? `${privStationCount} 站 · ` : ''}${privPlan!.total_gaps} 项）`, onRun: runAllPrivate },
                      { key: 'both', label: `全部补缺（公有 + 私有）`, onRun: runBoth }
                    ]
                  }
                }
              } else {
                const curStationScope = (privPlan?.scopes || []).find((s) => s.scope_id === currentScope)
                const curStationGaps = curStationScope?.gaps || 0
                const otherStations = privGapScopes.filter((s) => s.scope_id !== currentScope)
                if (curStationScope && curStationGaps > 0) {
                  const runCurrent = (): void => runSingleStationGapFill(curStationScope)
                  primaryBtn = {
                    label: '补当前场站',
                    tip: `仅补「${curStationScope.scope_name}」缺口（${curStationGaps} 项），不影响其他场站`,
                    onRun: runCurrent
                  }
                  if (otherStations.length > 0 || pubHasGap) {
                    menuActions = [
                      { key: 'current', label: `补当前场站（${curStationScope.scope_name} · ${curStationGaps} 项）`, onRun: runCurrent },
                      { key: 'all_private', label: `补全部私有（${privStationCount} 站 · ${privPlan!.total_gaps} 项）`, onRun: runAllPrivate },
                      ...(pubHasGap
                        ? [{ key: 'both', label: `全部补缺（公有 + 私有）`, onRun: runBoth }]
                        : [])
                    ]
                  }
                } else if (privHasGap) {
                  const label = otherStations.length > 0 ? `补其余 ${otherStations.length} 站` : '补全部私有'
                  primaryBtn = {
                    label,
                    tip: `当前场站已 100% 到位；点击补采其余待补场站（共 ${privPlan!.total_gaps} 项）`,
                    onRun: runAllPrivate
                  }
                  if (pubHasGap) {
                    menuActions = [
                      { key: 'all_private', label: `${label}（${privPlan!.total_gaps} 项）`, onRun: runAllPrivate },
                      { key: 'both', label: `全部补缺（公有 + 私有）`, onRun: runBoth }
                    ]
                  }
                }
              }

              return (
                <Space size={6}>
                  <SchedulePlanPopover
                    schedule={activeSched}
                    plan={activePlan}
                    extraPlans={extraPlans}
                    focusScopeId={focusScope}
                    indicatorLabels={indicatorLabels}
                    placement="bottomRight"
                    onRunNow={primaryBtn?.onRun}
                    onGoToTasks={() => navigate('/tasks')}
                  >
                    {({ openModal }) => (
                      <button
                        type="button"
                        className="overview-anomaly-btn"
                        style={{
                          color: !activeSched!.enabled
                            ? '#8c929a'
                            : hasGapFill
                              ? '#1d4ed8'
                              : '#047857',
                          borderColor: !activeSched!.enabled
                            ? 'var(--app-border, #e5e7eb)'
                            : hasGapFill
                              ? '#bfdbfe'
                              : '#a7f3d0',
                          background: !activeSched!.enabled
                            ? 'var(--app-surface-subtle, #f8fafc)'
                            : hasGapFill
                              ? '#eff6ff'
                              : '#ecfdf5'
                        }}
                        onClick={openModal}
                      >
                        <ClockCircleOutlined />
                        {chipText}
                      </button>
                    )}
                  </SchedulePlanPopover>
                  {primaryBtn && (
                    menuActions.length > 1 ? (
                      <Tooltip title={primaryBtn.tip}>
                        <Dropdown.Button
                          type="primary"
                          icon={<DownOutlined />}
                          onClick={primaryBtn.onRun}
                          menu={{
                            items: menuActions.map((a) => ({ key: a.key, label: a.label })),
                            onClick: ({ key }) => {
                              const found = menuActions.find((a) => a.key === key)
                              found?.onRun()
                            }
                          }}
                        >
                          <PlayCircleOutlined /> {primaryBtn.label}
                        </Dropdown.Button>
                      </Tooltip>
                    ) : (
                      <Tooltip title={primaryBtn.tip}>
                        <Button
                          type="primary"
                          icon={<PlayCircleOutlined />}
                          onClick={primaryBtn.onRun}
                        >
                          {primaryBtn.label}
                        </Button>
                      </Tooltip>
                    )
                  )}
                </Space>
              )
            })()}
            {todayOverview.total > 0 && (
              <>
                <span className="overview-today-text">
                  今日到位 <strong>{todayOverview.ok}/{todayOverview.total}</strong>
                </span>
                {todayOverview.issueCount > 0 && (
                  <>
                    <button
                      type="button"
                      className={`overview-anomaly-btn${onlyTodayIssues ? ' active' : ''}`}
                      onClick={() => setOnlyTodayIssues((v) => !v)}
                    >
                      <i className={`overview-dot ${todayOverview.miss > 0 ? 'err' : 'warn'}`} />
                      {onlyTodayIssues ? '返回全部' : `只看今日异常 (${todayOverview.issueCount})`}
                    </button>
                    {onlyTodayIssues && (
                      <button
                        type="button"
                        className="overview-anomaly-btn"
                        onClick={() => triggerCatchupForItems(todayOverview.catchupTargets)}
                      >
                        <SyncOutlined /> 重采全部 ({todayOverview.catchupTargets.length})
                      </button>
                    )}
                  </>
                )}
              </>
            )}
            </>
            )}
          </div>
        </div>

        {!matrix && loading ? (
          <div style={{ padding: '28px 24px', flex: 1, minHeight: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 18, color: 'var(--app-text-muted, #6b7280)', fontSize: 13 }}>
              <Spin size="small" />
              <span>正在加载数据总览与本地落盘状态…</span>
            </div>
            <Skeleton active title={{ width: '28%' }} paragraph={{ rows: 6 }} />
          </div>
        ) : (
          <div
            ref={scrollRef}
            className="overview-scroll"
            onScroll={handleHorizontalScroll}
            onWheel={handleWheel}
          >
            <table className={`overview-table density-${density}`}>
            <thead>
              <tr>
                <th className="col-ind" rowSpan={2}>
                  {(() => {
                    if (onlyTodayIssues) {
                      return (
                        <div className="overview-corner-head">
                          <span className="overview-corner-title is-issue">今日异常汇总</span>
                          <span className="overview-corner-meta">共 {todayOverview.issueCount} 项待处理</span>
                        </div>
                      )
                    }
                    if (currentScope === 'all_all') {
                      if (isPersonal) {
                        return (
                          <div className="overview-corner-head">
                            <span className="overview-corner-title">全部总览</span>
                            <span className="overview-corner-meta">本机已下载</span>
                          </div>
                        )
                      }
                      const pubDays = retentionByScope.public?.retentionDays
                      const priDays = retentionByScope.__private_all?.retentionDays
                      const metaText = pubDays && priDays
                        ? (pubDays === priDays ? `维护近 ${pubDays} 天 · 公有+${privateScopes.length}站` : `公有近${pubDays}天 · 私有近${priDays}天`)
                        : `公有 + ${privateScopes.length} 场站`
                      return (
                        <div className="overview-corner-head">
                          <span className="overview-corner-title">全部总览</span>
                          <span className="overview-corner-meta">{metaText}</span>
                        </div>
                      )
                    }
                    const sc = matrix?.scopes.find((s) => s.id === currentScope)
                    const cornerStat = retentionByScope[currentScope]
                    const ret = cornerStat?.retentionDays || sc?.retention_days
                    const rangeSub = cornerStat?.startDate && cornerStat?.endDate
                      ? ` · ${cornerStat.startDate.slice(5)}~${cornerStat.endDate.slice(5)}`
                      : ''
                    const retText = isPersonal ? '本机已下载' : (ret ? `近${ret}天${rangeSub}` : '本地留存')
                    if (currentScope === 'public') {
                      return (
                        <div className="overview-corner-head">
                          <span className="overview-corner-title is-public">公有指标</span>
                          <span className="overview-corner-meta">{retText}</span>
                        </div>
                      )
                    }
                    return (
                      <div className="overview-corner-head">
                        <span className="overview-corner-title is-public">{sc?.name || '私有'}</span>
                        <span className="overview-corner-meta">{retText}</span>
                      </div>
                    )
                  })()}
                </th>
                {monthGroups.map((g, gi) => (
                  <FragmentMonthHeader key={g.monthKey} group={g} withGap={gi > 0} />
                ))}
              </tr>
              <tr>
                {monthGroups.map((g, gi) => (
                  <FragmentDayHeader
                    key={`${g.monthKey}-days`}
                    group={g}
                    withGap={gi > 0}
                    todayIso={matrix?.today || todayIso}
                    density={density}
                  />
                ))}
              </tr>
            </thead>
            <tbody>
              {visibleGroups.length === 0 ? (
                <tr>
                  <td colSpan={Math.max(2, totalColumns)} style={{ padding: 36, textAlign: 'center', color: '#8c929a' }}>
                    {isPersonal ? (
                      <>
                        暂无本地数据，请前往
                        <Button type="link" size="small" style={{ padding: '0 4px', height: 'auto' }} onClick={() => navigate('/tasks')}>
                          我的任务
                        </Button>
                        执行采集或补数据。
                      </>
                    ) : (
                      '当前还没有已配置的采集任务或本地数据文件，请先到「更多功能 → 任务配置」检查或点击右上角刷新。'
                    )}
                  </td>
                </tr>
              ) : (
                visibleGroups.map(({ scope, rows }) => (
                  <FragmentScopeRows
                    key={scope.id}
                    scope={scope}
                    rows={rows}
                    showGroupHeader={onlyTodayIssues || currentScope === 'all_all'}
                    monthGroups={monthGroups}
                    selectedKeys={selectedKeys}
                    totalColumns={totalColumns}
                    onMouseDown={onCellMouseDown}
                    onMouseEnter={onCellMouseEnter}
                    onMouseLeave={() => setTip(null)}
                    onContextMenu={onCellContextMenu}
                    onOpenRule={(row) =>
                      setRuleModal({
                        indicatorId: row.id,
                        indicatorLabel: row.name
                      })
                    }
                  />
                ))
              )}
            </tbody>
          </table>
          </div>
        )}
      </div>

      {/* 跟随鼠标的轻量 Tooltip */}
      {tip && !ctxMenu && (
        <div className="overview-tooltip" style={{ left: tip.x, top: tip.y }}>
          <div className="overview-tooltip-title">
            {tip.isPublic ? '公有' : tip.owner} - {tip.indicator}
          </div>
          <div className="overview-tooltip-sub">
            {tip.isMonth ? `${tip.period}（月度）` : tip.period} · {statusLabel(tip.cell.status)}
            {tip.cell.updated_today ? ' · 今日已覆盖' : ''}
          </div>
          {tip.cell.summary && (
            <div style={{ marginTop: 4, color: '#f8d488' }}>{tip.cell.summary}</div>
          )}
          {tip.cell.status !== 'miss' && tip.cell.status !== 'future' && (
            <div className="overview-tooltip-sub" style={{ marginTop: 2 }}>
              {formatBytes(tip.cell.size)} · {tip.cell.mtime || ''}
            </div>
          )}
        </div>
      )}

      {/* 极简方格右键菜单 */}
      {ctxMenu && (
        <div
          className="overview-ctx-menu"
          style={{ left: ctxMenu.x, top: ctxMenu.y }}
          onClick={(e) => e.stopPropagation()}
        >
          <div className="overview-ctx-header">
            <div className="overview-ctx-title" title={`${ctxMenu.isPublic ? '公有' : ctxMenu.ownerName} - ${ctxMenu.row.name}`}>
              {ctxMenu.isPublic ? '公有' : ctxMenu.ownerName} - {ctxMenu.row.name}
            </div>
            <div className="overview-ctx-sub">
              {ctxMenu.row.date_kind === 'month' ? `${ctxMenu.period}（月度）` : ctxMenu.period}
            </div>
          </div>
          <button
            type="button"
            className="overview-ctx-item"
            disabled={ctxMenu.cell.status === 'miss' || ctxMenu.cell.status === 'no_data'}
            onClick={() => {
              const target = ctxMenu
              setCtxMenu(null)
              void openNativeFile(target.cell, target.row.name)
            }}
          >
            <FileExcelOutlined /> 打开文件
          </button>
          <button
            type="button"
            className="overview-ctx-item"
            disabled={!ctxMenu.cell.file_path}
            onClick={() => {
              const fp = ctxMenu.cell.file_path
              setCtxMenu(null)
              if (fp && window.api?.revealFile) void window.api.revealFile(fp)
            }}
          >
            <FolderOpenOutlined /> 打开所在目录
          </button>
          <div className="overview-ctx-sep" />
          <button
            type="button"
            className="overview-ctx-item"
            onClick={() => {
              const target = ctxMenu
              setCtxMenu(null)
              triggerCatchupForItems([{
                scopeId: target.scopeId,
                owner: target.ownerName,
                indicatorId: target.row.id,
                indicator: target.row.name,
                period: target.period,
                isMonth: target.row.date_kind === 'month',
                status: target.cell.status
              }])
            }}
          >
            <SyncOutlined /> 重采
          </button>
          {!isPersonal && (ctxMenu.cell.status === 'no_data' || ctxMenu.cell.cooldown?.active) && ctxMenu.cell.cooldown && (
            <button
              type="button"
              className="overview-ctx-item"
              onClick={async () => {
                const cd = ctxMenu.cell.cooldown!
                setCtxMenu(null)
                try {
                  await api.clearOverviewCooldowns({
                    scope_id: cd.scope_id,
                    indicator_id: cd.indicator_id,
                    period: cd.period
                  })
                  message.success('已解除无数据/冷却标记，下次将重新纳入自动补采')
                  void loadRange(range.start, range.end, 'replace')
                } catch (err: unknown) {
                  message.error(err instanceof Error ? err.message : '解除失败')
                }
              }}
            >
              <ReloadOutlined /> 恢复自动补采
            </button>
          )}
          <button
            type="button"
            className="overview-ctx-item"
            onClick={() => {
              const target = ctxMenu
              setCtxMenu(null)
              setRuleModal({
                indicatorId: target.row.id,
                indicatorLabel: target.row.name,
                initialFilePath: target.cell.file_path
              })
            }}
          >
            <FileSearchOutlined /> 配置 Excel 体检规则
          </button>
          <button
            type="button"
            className="overview-ctx-item"
            disabled={!ctxMenu.cell.file_path && !ctxMenu.cell.file_name}
            onClick={() => {
              const text = ctxMenu.cell.file_path || ctxMenu.cell.file_name || ''
              setCtxMenu(null)
              if (text && navigator.clipboard?.writeText) {
                void navigator.clipboard.writeText(text)
                message.success('已复制文件路径')
              }
            }}
          >
            <CopyOutlined /> 复制文件路径
          </button>
        </div>
      )}

      {/* 右下角极简悬浮胶囊 + 点击向上展开清单详情 */}
      {(cartSummary.total > 0 || packProgress) && (
        <div className="overview-cart-dock">
          {cartExpanded && (
            <div className="overview-cart-panel">
              <div className="overview-cart-panel-head">
                <span style={{ fontWeight: 600, fontSize: 13 }}>
                  待下载数据清单（{cartSummary.total} 份）
                </span>
                <Space size={4}>
                  <Popconfirm
                    title={`确认清空已选的 ${cartSummary.total} 份数据清单？`}
                    okText="清空"
                    cancelText="取消"
                    okButtonProps={{ danger: true }}
                    onConfirm={() => {
                      setSelectedKeys(new Set())
                      setApplyAllStations(false)
                      setCartExpanded(false)
                    }}
                  >
                    <Button
                      type="text"
                      danger
                      icon={<DeleteOutlined />}
                    >
                      清空
                    </Button>
                  </Popconfirm>
                  <Button
                    type="text"
                    icon={<CloseOutlined />}
                    onClick={() => setCartExpanded(false)}
                  />
                </Space>
              </div>

              <div className="overview-cart-panel-body">
                {cartGroups.map((g) => (
                  <div key={g.groupKey} className="overview-cart-group">
                    <div className="overview-cart-group-head">
                      <div className="overview-cart-group-title" title={`${g.owner} · ${g.indicator}`}>
                        <Tag bordered={false} style={{ margin: 0, fontSize: 11 }}>{g.owner}</Tag>
                        <span>{g.indicator}</span>
                        <span style={{ fontSize: 11, color: '#8c929a', fontWeight: 400 }}>({g.items.length})</span>
                      </div>
                      <Button
                        type="text"
                        icon={<CloseOutlined style={{ fontSize: 11 }} />}
                        onClick={() => {
                          setSelectedKeys((prev) => {
                            const next = new Set(prev)
                            for (const it of g.items) next.delete(it.rawKey)
                            return next
                          })
                        }}
                      />
                    </div>
                    <div className="overview-cart-chips">
                      {g.items.map((it) => {
                        const shortTag =
                          it.cell.status === 'partial'
                            ? '残缺'
                            : it.cell.status === 'empty'
                              ? '空表'
                              : it.cell.status === 'miss'
                                ? '缺失'
                                : ''
                        return (
                          <span
                            key={it.key}
                            className={`overview-cart-chip ${it.cell.status}`}
                            title={`${it.period} · ${statusLabel(it.cell.status)}`}
                          >
                            <span>{it.isMonth ? `${it.period} 月` : it.period.slice(5)}</span>
                            {shortTag && <span className="overview-cart-chip-tag">{shortTag}</span>}
                            <button
                              type="button"
                              className="overview-cart-chip-del"
                              aria-label="移除"
                              onClick={() => {
                                setSelectedKeys((prev) => {
                                  const next = new Set(prev)
                                  next.delete(it.rawKey)
                                  return next
                                })
                              }}
                            >
                              ×
                            </button>
                          </span>
                        )
                      })}
                    </div>
                  </div>
                ))}
              </div>

              <div className="overview-cart-panel-foot">
                {cartSummary.hasPrivate && privateScopes.length > 1 && (
                  <label className="overview-cart-check">
                    <input
                      type="checkbox"
                      checked={applyAllStations}
                      onChange={(e) => setApplyAllStations(e.target.checked)}
                    />
                    <span>同步打包全部 {privateScopes.length} 个场站相同区间</span>
                  </label>
                )}
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <Space size={6}>
                    <Button
                      icon={<SyncOutlined />}
                      onClick={() =>
                        triggerCatchupForItems(
                          selectedItems.map((it) => ({
                            scopeId: it.scopeId,
                            owner: it.owner,
                            indicatorId: it.indicatorId,
                            indicator: it.indicator,
                            period: it.period,
                            isMonth: it.isMonth,
                            status: it.cell.status
                          })),
                          true
                        )
                      }
                    >
                      重采已选 ({cartSummary.total})
                    </Button>
                    <Button
                      loading={packing}
                      icon={<FolderOpenOutlined />}
                      onClick={() => openPackModal('folder')}
                    >
                      导出文件夹
                    </Button>
                    {!isPersonal && (
                      <Button
                        loading={uploadingSelected}
                        icon={<CloudUploadOutlined />}
                        onClick={() => void handleManualUploadSelected()}
                      >
                        补传云端
                      </Button>
                    )}
                  </Space>
                  <Button
                    type="primary"
                    loading={packing}
                    icon={<DownloadOutlined />}
                    onClick={() => openPackModal('zip')}
                  >
                    打包下载（可选结构）
                  </Button>
                </div>
              </div>
            </div>
          )}

          <div className="overview-cart-pill">
            {packProgress ? (
              <div className="overview-pack-progress">
                <div className="overview-pack-progress-info">
                  <div className="overview-pack-progress-text">
                    <span style={{ fontWeight: 600 }}>
                      正在导出 {packProgress.done}/{packProgress.total}
                    </span>
                    <span style={{ color: '#93c5fd', fontWeight: 600 }}>{packProgress.percent}%</span>
                  </div>
                  <div className="overview-pack-bar">
                    <div className="overview-pack-bar-fill" style={{ width: `${packProgress.percent}%` }} />
                  </div>
                  {packProgress.currentFile && (
                    <div className="overview-pack-progress-file" title={packProgress.currentFile}>
                      {packProgress.currentFile}
                    </div>
                  )}
                </div>
              </div>
            ) : (
              <>
                <Popconfirm
                  title={`确认清空已选的 ${cartSummary.total} 份数据清单？`}
                  okText="清空"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => {
                    setSelectedKeys(new Set())
                    setApplyAllStations(false)
                    setCartExpanded(false)
                  }}
                >
                  <Tooltip title="清空已选">
                    <button
                      type="button"
                      className="overview-cart-pill-clear"
                      aria-label="清空已选"
                    >
                      <DeleteOutlined />
                    </button>
                  </Tooltip>
                </Popconfirm>
                <button
                  type="button"
                  className="overview-cart-pill-trigger"
                  onClick={() => setCartExpanded((v) => !v)}
                >
                  <span style={{ fontWeight: 600 }}>已选 {cartSummary.total} 份数据</span>
                  {cartExpanded ? <DownOutlined style={{ fontSize: 11 }} /> : <UpOutlined style={{ fontSize: 11 }} />}
                </button>

                {cartSummary.ok === 0 ? (
                  <Button
                    type="primary"
                    shape="round"
                    icon={<SyncOutlined />}
                    onClick={() =>
                      triggerCatchupForItems(
                        selectedItems.map((it) => ({
                          scopeId: it.scopeId,
                          owner: it.owner,
                          indicatorId: it.indicatorId,
                          indicator: it.indicator,
                          period: it.period,
                          isMonth: it.isMonth,
                          status: it.cell.status
                        })),
                        true
                      )
                    }
                  >
                    重采
                  </Button>
                ) : (
                  <Button
                    type="primary"
                    shape="round"
                    loading={packing}
                    icon={<DownloadOutlined />}
                    onClick={() => openPackModal('zip')}
                  >
                    打包下载
                  </Button>
                )}
              </>
            )}
          </div>
        </div>
      )}

      <ProgressModal
        open={catchupProgressOpen && Boolean(refetchQueue[refetchIdx])}
        workflowName="补数据"
        title={refetchQueue[refetchIdx]?.title || '重采数据'}
        headless={false}
        minimized={false}
        isTask={true}
        catchup={refetchQueue[refetchIdx]?.run || null}
        suppressResultModal={true}
        autoCloseOnFinish={true}
        onAutoFinish={() => {
          if (refetchIdx + 1 < refetchQueue.length) {
            setRefetchIdx((i) => i + 1)
          } else {
            setCatchupProgressOpen(false)
            setRefetchQueue([])
            setRefetchIdx(0)
            void loadRange(range.start, range.end, 'replace')
          }
        }}
        onClose={() => {
          setCatchupProgressOpen(false)
          setRefetchQueue([])
          setRefetchIdx(0)
          void loadRange(range.start, range.end, 'replace')
          void loadBuiltinSchedule()
        }}
      />

      <ProgressModal
        open={Boolean(activeQuickTask)}
        workflowName={activeQuickTask?.id || ''}
        title={activeQuickTask?.title || '执行任务'}
        headless={false}
        minimized={false}
        isTask={true}
        suppressResultModal={quickTaskQueue.length > 1 && quickTaskIdx + 1 < quickTaskQueue.length}
        autoCloseOnFinish={quickTaskQueue.length > 1 && quickTaskIdx + 1 < quickTaskQueue.length}
        onAutoFinish={() => {
          if (quickTaskIdx + 1 < quickTaskQueue.length) {
            setQuickTaskIdx((i) => i + 1)
          } else {
            setQuickTaskQueue([])
            setQuickTaskIdx(0)
            void loadRange(range.start, range.end, 'replace')
            void loadBuiltinSchedule()
          }
        }}
        onClose={() => {
          setQuickTaskQueue([])
          setQuickTaskIdx(0)
          void loadRange(range.start, range.end, 'replace')
          void loadBuiltinSchedule()
        }}
      />
      <CompletenessRuleModal
        open={Boolean(ruleModal)}
        indicatorId={ruleModal?.indicatorId || ''}
        indicatorLabel={ruleModal?.indicatorLabel || ''}
        initialFilePath={ruleModal?.initialFilePath}
        onCancel={() => setRuleModal(null)}
        onSaved={() => {
          void loadRange(range.start, range.end, 'replace')
        }}
      />

      {/* 打包下载：目录结构选择 + 实时树形预览 */}
      <OverviewPackModal
        open={packModalOpen}
        initialMode={packModalMode}
        items={packableItems}
        selectedCellCount={selectedItems.length}
        missingCellCount={Math.max(0, selectedItems.length - packableItems.length)}
        hasPrivate={cartSummary.hasPrivate}
        privateStationCount={privateScopes.length}
        applyAllStations={applyAllStations}
        onApplyAllStationsChange={setApplyAllStations}
        downloadRoot={matrix?.download_dir || ''}
        packing={packing}
        onCancel={() => setPackModalOpen(false)}
        onConfirm={({ mode, layout, customStructure }) => {
          void handlePackDownload(mode, layout, customStructure)
        }}
      />
      {preflightModal}
    </div>
  )
}

function FragmentMonthHeader({ group, withGap }: { group: MonthGroup; withGap: boolean }): JSX.Element {
  const label = group.days.length >= 3 ? `${group.year}年${group.month}月` : `${group.month}月`
  return (
    <>
      {withGap && <th className="month-gap" />}
      <th className="col-month" colSpan={group.days.length}>{label}</th>
    </>
  )
}

function FragmentDayHeader({
  group,
  withGap,
  todayIso,
  density
}: {
  group: MonthGroup
  withGap: boolean
  todayIso: string
  density: Density
}): JSX.Element {
  return (
    <>
      {withGap && <th className="month-gap" />}
      {group.days.map((d) => {
        const dayNum = Number(d.slice(8, 10))
        const isToday = d === todayIso
        const text =
          density === 'compact'
            ? (isToday || dayNum === 1 || dayNum % 2 === 1 ? d.slice(8, 10) : '')
            : d.slice(8, 10)
        return (
          <th key={d} data-date={d} className={`col-day${isToday ? ' today-col' : ''}`} title={d}>
            {text}
          </th>
        )
      })}
    </>
  )
}

function FragmentScopeRows({
  scope,
  rows,
  showGroupHeader,
  monthGroups,
  selectedKeys,
  totalColumns,
  onMouseDown,
  onMouseEnter,
  onMouseLeave,
  onContextMenu,
  onOpenRule
}: {
  scope: OverviewScope
  rows: OverviewRow[]
  showGroupHeader: boolean
  monthGroups: MonthGroup[]
  selectedKeys: Set<string>
  totalColumns: number
  onMouseDown: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => void
  onMouseEnter: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => void
  onMouseLeave: () => void
  onContextMenu: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    cell: OverviewCell
  ) => void
  onOpenRule: (row: OverviewRow) => void
}): JSX.Element {
  const isPub = scope.kind === 'public' || scope.id === 'public'
  return (
    <>
      {showGroupHeader && (
        <tr className={`overview-group-row${isPub ? ' is-public' : ''}`}>
          <td className="col-ind">
            <div className="overview-group-label">
              {isPub ? (
                <span className="overview-group-badge is-public">公有</span>
              ) : (
                <span className="overview-group-badge is-private">
                  {scope.slot ? String(scope.slot).padStart(2, '0') : '站'}
                </span>
              )}
              <span className="overview-group-title" title={scope.name}>{scope.name}</span>
              <span className="overview-group-count">{rows.length}</span>
            </div>
          </td>
          <td className="group-fill" colSpan={Math.max(1, totalColumns - 1)} />
        </tr>
      )}
      {rows.map((row) => {
        const isMonth = row.date_kind === 'month'
        return (
          <tr key={`${scope.id}-${row.id}`}>
            <td className="col-ind">
              <div className="overview-ind-wrap">
                <span className="overview-ind-name" title={row.name}>{row.name}</span>
                <div className="overview-ind-right">
                  <span className={`overview-ind-lag${isMonth ? ' month' : row.lag > 0 ? ' pos' : ''}`}>
                    {formatOffsetLabel(row.lag, row.date_kind)}
                  </span>
                  <Tooltip title={row.has_completeness_rule ? '已配置 Excel 体检规则（点击编辑）' : '配置 Excel 体检规则'}>
                    <button
                      type="button"
                      className={`overview-ind-rule-btn${row.has_completeness_rule ? ' active' : ''}`}
                      aria-label={`配置 ${row.name} 的 Excel 体检规则`}
                      onClick={(e) => {
                        e.stopPropagation()
                        onOpenRule(row)
                      }}
                    >
                      <FileSearchOutlined />
                    </button>
                  </Tooltip>
                </div>
              </div>
            </td>
            {monthGroups.map((g, gi) => (
              <FragmentGroupCells
                key={`${scope.id}-${row.id}-${g.monthKey}`}
                scope={scope}
                row={row}
                group={g}
                withGap={gi > 0}
                selectedKeys={selectedKeys}
                onMouseDown={onMouseDown}
                onMouseEnter={onMouseEnter}
                onMouseLeave={onMouseLeave}
                onContextMenu={onContextMenu}
              />
            ))}
          </tr>
        )
      })}
    </>
  )
}

function monthBarLabel(month: number, status: OverviewCell['status'], daysLen: number): string {
  if (daysLen < 4) return ''
  const suffix =
    status === 'ok'
      ? '已到位'
      : status === 'partial'
        ? '部分有数'
        : status === 'empty'
          ? '空表头'
          : status === 'miss'
            ? '缺失'
            : '未出账'
  return daysLen >= 8 ? `${month}月 · ${suffix}` : `${month}月`
}

function FragmentGroupCells({
  scope,
  row,
  group,
  withGap,
  selectedKeys,
  onMouseDown,
  onMouseEnter,
  onMouseLeave,
  onContextMenu
}: {
  scope: OverviewScope
  row: OverviewRow
  group: MonthGroup
  withGap: boolean
  selectedKeys: Set<string>
  onMouseDown: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => void
  onMouseEnter: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    colStart: number,
    colEnd: number,
    cell: OverviewCell
  ) => void
  onMouseLeave: () => void
  onContextMenu: (
    e: React.MouseEvent,
    scope: OverviewScope,
    row: OverviewRow,
    period: string,
    cell: OverviewCell
  ) => void
}): JSX.Element {
  if (row.date_kind === 'month') {
    const cell: OverviewCell = row.cells[group.monthKey] || { status: 'future' }
    const key = `${scope.id}|${row.id}|${group.monthKey}`
    const isSelected = selectedKeys.has(key)
    const cls = `hm-month-bar ${cell.status}${cell.updated_today ? ' updated' : ''}${isSelected ? ' selected' : ''}`
    return (
      <>
        {withGap && <td className="month-gap" />}
        <td className="hm-month-td" colSpan={group.days.length}>
          <div
            className={cls}
            onMouseDown={(e) => onMouseDown(e, scope, row, group.monthKey, group.startCol, group.endCol, cell)}
            onMouseEnter={(e) => onMouseEnter(e, scope, row, group.monthKey, group.startCol, group.endCol, cell)}
            onMouseLeave={onMouseLeave}
            onContextMenu={(e) => onContextMenu(e, scope, row, group.monthKey, cell)}
          >
            <span className="hm-month-label">{monthBarLabel(group.month, cell.status, group.days.length)}</span>
          </div>
        </td>
      </>
    )
  }

  return (
    <>
      {withGap && <td className="month-gap" />}
      {group.days.map((d, dayOffset) => {
        const colIdx = group.startCol + dayOffset
        const cell: OverviewCell = row.cells[d] || { status: 'future' }
        const key = `${scope.id}|${row.id}|${d}`
        const isSelected = selectedKeys.has(key)
        const cls = `hm-sq ${cell.status}${cell.updated_today ? ' updated' : ''}${isSelected ? ' selected' : ''}`
        return (
          <td key={d}>
            <div
              className={cls}
              onMouseDown={(e) => onMouseDown(e, scope, row, d, colIdx, colIdx, cell)}
              onMouseEnter={(e) => onMouseEnter(e, scope, row, d, colIdx, colIdx, cell)}
              onMouseLeave={onMouseLeave}
              onContextMenu={(e) => onContextMenu(e, scope, row, d, cell)}
            />
          </td>
        )
      })}
    </>
  )
}
