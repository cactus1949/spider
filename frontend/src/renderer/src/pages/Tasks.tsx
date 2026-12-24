import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Card,
  Button,
  Dropdown,
  Input,
  InputNumber,
  Tag,
  Space,
  Empty,
  Modal,
  Popconfirm,
  Form,
  Select,
  TimePicker,
  Switch,
  Checkbox,
  Badge,
  Tooltip,
  Steps,
  Segmented,
  Skeleton,
  App as AntApp
} from 'antd'
import {
  EditOutlined,
  EllipsisOutlined,
  DeleteOutlined,
  PlayCircleOutlined,
  PlusOutlined,
  ClockCircleOutlined,
  CalendarOutlined,
  ReloadOutlined,
  ExportOutlined,
  FolderOutlined,
  FolderOpenOutlined,
  AppstoreOutlined,
  ExclamationCircleOutlined,
  LockOutlined,
  UnlockOutlined,
  DownOutlined,
  RightOutlined
} from '@ant-design/icons'
import dayjs, { type Dayjs } from 'dayjs'
import { api, settingsStore, type BuiltinTaskStatusItem, type TaskScheduleInfo, type WorkflowInfo, type WorkflowGroup, type WorkflowOutput } from '../services/api'
import IndicatorTreeSelect from '../components/IndicatorTreeSelect'
import StoragePathModal, {
  DEFAULT_PATH_TEMPLATE,
  LEGACY_PATH_TEMPLATE,
  type PathFolder
} from '../components/StoragePathModal'
import type { CustomFileNames } from '../components/customFilename'
import { workflowPath } from '../components/workflowTree'
import ProgressModal, { type CatchupRun } from '../components/ProgressModal'
import SchedulePlanPopover from '../components/SchedulePlanPopover'
import TaskUploadFields from '../components/TaskUploadFields'
import CatchupModal from '../components/CatchupModal'
import { useRunMode } from '../runMode'
import { usePersonalPreflightGate } from '../components/PersonalEnvCheckModal'
import { formatPeriodSummary, type PeriodKind } from '../components/catchupDates'
import { TASK_EDITOR_STEPS } from '../components/taskEditorSteps'
import { OutputName, OutputPanel } from '../components/OutputPanel'
import DateWindowSlider, {
  MonthWindowSlider,
  WeekWindowSlider,
  clampMonthSpan,
  clampWeekSpan,
  describeMonthWindow,
  describeWeekWindow,
  describeWindow,
  formatDOffset,
  formatMOffset,
  formatWOffset,
  legacyWindowText,
  offsetsFromBackfill
} from '../components/DateWindowSlider'

const WEEKDAY_LABELS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']

interface AutoTask {
  id: string
  name: string
  login: string
  indicators: string[]
  repeat: 'daily' | 'weekly'
  weekdays?: number[]
  time: string
  backfillDays: number
  coverDays: number
  indicatorWindows?: Record<string, { start: number; end: number }>
  /** 单个导出另配的范围，键是 指标::输出key；没配的跟随指标 */
  outputWindows?: Record<string, { start: number; end: number }>
  pathTemplate?: string
  pathFolders?: PathFolder[]
  pathStructure?: string
  customFilenames?: CustomFileNames
  downloadDir?: string
  uploadProfileId?: string
  autoUpload?: boolean
  indicatorRetry?: number
  ukeyStationIds?: string[]
  stationMode?: 'all' | 'any_one'
  builtinRole?: 'public' | 'private' | ''
  retentionDays?: number
  retryTimes?: string[]
  autoFillGaps?: boolean
  syncAllIndicators?: boolean
  enabled: boolean
  remark?: string
  createdAt: number
}

type BuiltinFillStatus = BuiltinTaskStatusItem

function parseRetryTimesInput(raw: string | undefined, primaryTime: string): string[] {
  if (!raw?.trim()) return []
  const seen = new Set<string>()
  const out: string[] = []
  for (const part of raw.split(/[,，;\s]+/)) {
    const m = /^(\d{1,2}):(\d{2})$/.exec(part.trim())
    if (!m) continue
    const hh = Number(m[1])
    const mm = Number(m[2])
    if (hh < 0 || hh > 23 || mm < 0 || mm > 59) continue
    const norm = `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`
    if (norm === primaryTime || seen.has(norm)) continue
    seen.add(norm)
    out.push(norm)
  }
  return out.sort()
}

function parseWindows(raw: unknown): Record<string, { start: number; end: number }> {
  let value = raw
  if (typeof value === 'string' && value.trim()) {
    try {
      value = JSON.parse(value)
    } catch {
      return {}
    }
  }
  if (!value || typeof value !== 'object') return {}
  const parsed: Record<string, { start: number; end: number }> = {}
  for (const [key, item] of Object.entries(value as Record<string, { start?: number; end?: number }>)) {
    const start = Number(item?.start)
    const end = Number(item?.end)
    if (Number.isFinite(start) && Number.isFinite(end)) parsed[key] = { start, end }
  }
  return parsed
}

function describeStorage(template: string | undefined): string {
  const value = template || ''
  if (!value) return '下载根目录'
  if (value === '{SSID}') return 'WiFi 一级'
  if (value === '{SSID}/{YYYY-MM}') return 'WiFi + 月'
  if (value === '{SSID}/{YYYY-MM}/{YYYY-MM-DD}') return 'WiFi + 月 + 日'
  if (value === LEGACY_PATH_TEMPLATE) return '只按日期（旧）'
  return value
}

function describeTaskDateLines(task: AutoTask, workflowList: WorkflowInfo[], groups: WorkflowGroup[]): string[] {
  const saved = task.indicatorWindows || {}
  const names = task.indicators.length ? task.indicators : Object.keys(saved)
  if (!names.length) return [legacyWindowText(task.backfillDays, task.coverDays)]
  const legacy = Object.keys(saved).length === 0
  const [legacyStart, legacyEnd] = offsetsFromBackfill(task.backfillDays, task.coverDays)
  return names.map((name) => {
    const workflow = workflowList.find((item) => item.name === name)
    const month = workflow?.date_kind === 'month'
    const week = workflow?.date_kind === 'week'
    const window = saved[name] || (month
      ? legacy
        ? { start: -1, end: -1 }
        : { start: workflow?.window_start ?? -1, end: workflow?.window_end ?? -1 }
      : week
        ? { start: workflow?.window_start ?? 0, end: workflow?.window_end ?? 0 }
      : legacy
        ? { start: legacyStart, end: legacyEnd }
        : { start: workflow?.window_start ?? -1, end: workflow?.window_end ?? -1 })
    const format = month ? formatMOffset : week ? formatWOffset : formatDOffset
    const own = month || week ? [] : Object.entries(task.outputWindows || {})
      .filter(([key]) => key.startsWith(`${name}::`))
      .map(([key, item]) => {
        const output = workflow?.outputs?.find((entry) => `${name}::${entry.key}` === key)
        return `${output?.label || key.slice(name.length + 2)} ${format(item.start)} ～ ${format(item.end)}`
      })
    const extra = own.length ? `（${own.join('；')}）` : ''
    return `${workflow ? workflowPath(workflow, groups) : name}：${format(window.start)} ～ ${format(window.end)}${extra}`
  })
}

interface FormValues {
  name: string
  login: string
  indicators: string[]
  repeat: 'daily' | 'weekly'
  weekdays?: number[]
  time: Dayjs
  enabled: boolean
  remark?: string
  uploadProfileId?: string
  autoUpload?: boolean
  indicatorRetry?: number
  ukeyStationIds?: string[]
  stationMode?: 'all' | 'any_one'
  retentionDays?: number
  retryTimesText?: string
  autoFillGaps?: boolean
  syncAllIndicators?: boolean
}

async function loadTasksFromApi(): Promise<AutoTask[]> {
  try {
    const configs = await api.listTaskConfigs()
    if (configs.length > 0) {
      const tasks: AutoTask[] = configs.map((c: any) => ({
        id: c.id,
        name: c.name,
        login: c.login || '',
        indicators: c.indicators || [],
        repeat: c.repeat || 'daily',
        weekdays: c.weekdays || [],
        time: c.time || '09:00',
        backfillDays: c.backfill_days ?? 1,
        coverDays: c.cover_days ?? 0,
        indicatorWindows: parseWindows(c.indicator_windows),
        outputWindows: parseWindows(c.output_windows),
        pathTemplate: c.path_template || '',
        pathFolders: Array.isArray(c.path_folders) ? c.path_folders as PathFolder[] : [],
        pathStructure: typeof c.path_structure === 'string' ? c.path_structure : '',
        customFilenames: parseCustomFilenames(c.custom_filenames),
        uploadProfileId: typeof c.upload_profile_id === 'string' ? c.upload_profile_id : '',
        autoUpload: Boolean(c.auto_upload),
        indicatorRetry: Number(c.indicator_retry ?? 3),
        ukeyStationIds: Array.isArray(c.ukey_station_ids) ? c.ukey_station_ids.map(String) : [],
        stationMode: c.station_mode === 'any_one' ? 'any_one' : 'all',
        builtinRole: c.builtin_role === 'public' || c.builtin_role === 'private' ? c.builtin_role : '',
        retentionDays: Number(c.retention_days ?? 0),
        retryTimes: Array.isArray(c.retry_times) ? c.retry_times.map(String) : [],
        autoFillGaps: Boolean(c.auto_fill_gaps),
        syncAllIndicators: Boolean(c.sync_all_indicators),
        downloadDir: c.download_dir_custom ? (c.download_dir || '') : '',
        enabled: c.enabled ?? true,
        remark: c.remark || '',
        createdAt: c.created_at ? c.created_at * 1000 : Date.now()
      }))
      return tasks
    }
    return []
  } catch {
    return []
  }
}

async function saveTaskConfigs(tasks: AutoTask[]): Promise<void> {
  for (const t of tasks) {
    await api.saveTaskConfig(t.id, {
      name: t.name,
      login: t.login || '',
      indicators: t.indicators,
      repeat: t.repeat,
      time: t.time,
      weekdays: t.weekdays || [],
      backfill_days: t.backfillDays,
      cover_days: t.coverDays,
      indicator_windows: t.indicatorWindows || {},
      output_windows: t.outputWindows || {},
      path_template: t.pathTemplate || '',
      path_folders: t.pathFolders || [],
      path_structure: t.pathStructure || '',
      custom_filenames: t.customFilenames || {},
      upload_profile_id: t.uploadProfileId || '',
      auto_upload: Boolean(t.autoUpload),
      indicator_retry: t.indicatorRetry ?? 3,
      ukey_station_ids: t.ukeyStationIds || [],
      station_mode: t.stationMode || 'all',
      builtin_role: t.builtinRole || '',
      retention_days: t.retentionDays ?? 0,
      retry_times: t.retryTimes || [],
      auto_fill_gaps: Boolean(t.autoFillGaps),
      sync_all_indicators: Boolean(t.syncAllIndicators),
      enabled: t.enabled,
      remark: t.remark || '',
      download_dir: t.downloadDir || '',
      download_dir_custom: Boolean(t.downloadDir?.trim())
    })
  }
}

function parseCustomFilenames(raw: unknown): CustomFileNames {
  let value = raw
  if (typeof value === 'string' && value.trim()) {
    try {
      value = JSON.parse(value)
    } catch {
      return {}
    }
  }
  if (!value || typeof value !== 'object') return {}
  const result: CustomFileNames = {}
  for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
    if (!item || typeof item !== 'object') continue
    const template = String((item as { template?: unknown }).template || '').trim()
    if (!template) continue
    result[key] = {
      enabled: Boolean((item as { enabled?: unknown }).enabled),
      template
    }
  }
  return result
}

function uid(): string {
  return `t_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`
}

function formatWeekdays(days: number[] | undefined): string {
  if (!days || days.length === 0) return ''
  const sorted = [...days].sort((a, b) => a - b)
  // 检测是否为周一到周五
  if (sorted.length === 5 && sorted.every((v, i) => v === i + 1)) {
    return '周一至周五'
  }
  if (sorted.length === 2 && sorted[0] === 0 && sorted[1] === 6) {
    return '周末'
  }
  if (sorted.length === 7) {
    return '每天'
  }
  return sorted.map((d) => WEEKDAY_LABELS[d]).join('、')
}

function formatSchedule(task: AutoTask): string {
  const base = task.repeat === 'daily'
    ? `每天 ${task.time}`
    : `每周 ${formatWeekdays(task.weekdays)} ${task.time}`
  if (task.retryTimes && task.retryTimes.length > 0) {
    return `${base}（缺口重试：${task.retryTimes.join(' / ')}）`
  }
  return base
}

function nextRun(task: AutoTask, now: Dayjs = dayjs()): Dayjs | null {
  const times = [task.time, ...(task.retryTimes || [])].filter(Boolean)
  let earliest: Dayjs | null = null
  for (const t of times) {
    const [hh, mm] = t.split(':').map((s) => parseInt(s, 10))
    if (Number.isNaN(hh) || Number.isNaN(mm)) continue
    let candidate: Dayjs | null = null
    if (task.repeat === 'daily') {
      candidate = now.hour(hh).minute(mm).second(0).millisecond(0)
      if (!candidate.isAfter(now)) candidate = candidate.add(1, 'day')
    } else {
      const days = task.weekdays || []
      if (days.length === 0) continue
      for (let offset = 0; offset < 14; offset++) {
        const c = now.add(offset, 'day').hour(hh).minute(mm).second(0).millisecond(0)
        if (days.includes(c.day()) && c.isAfter(now)) {
          candidate = c
          break
        }
      }
    }
    if (candidate && (!earliest || candidate.isBefore(earliest))) {
      earliest = candidate
    }
  }
  return earliest
}

function defaultLoginOf(taskList: AutoTask[], workflowList: WorkflowInfo[]): string {
  const fromTasks = [...new Set(taskList.map((item) => item.login).filter(Boolean))]
  if (fromTasks.length === 1) return fromTasks[0]
  const logins = workflowList.filter((item) => item.type === 'login')
  return logins.length === 1 ? logins[0].name : ''
}

function summarizeForm(values: Partial<FormValues>): string {
  const time = values.time ? values.time.format('HH:mm') : '--:--'
  if (values.repeat === 'weekly') {
    const days = values.weekdays && values.weekdays.length ? formatWeekdays(values.weekdays) : '请选择'
    return `每周 ${days} ${time}`
  }
  return `每天 ${time}`
}

export default function Tasks(): JSX.Element {
  const navigate = useNavigate()
  const { message, modal } = AntApp.useApp()
  const { isPersonal } = useRunMode()
  const {
    checking: personalChecking,
    lastResult: envStatus,
    gateRun,
    openManualCheck,
    silentProbe,
    preflightModal
  } = usePersonalPreflightGate()

  useEffect(() => {
    if (!isPersonal) return
    void silentProbe()
  }, [isPersonal, silentProbe])
  const [tasks, setTasks] = useState<AutoTask[]>([])
  const [initialLoading, setInitialLoading] = useState(true)
  const [unlockedBuiltinIds, setUnlockedBuiltinIds] = useState<Set<string>>(() => new Set())
  const [builtinStatus, setBuiltinStatus] = useState<Record<string, BuiltinFillStatus>>({})
  const [taskSchedules, setTaskSchedules] = useState<Record<string, TaskScheduleInfo>>({})
  const [keyword, setKeyword] = useState('')
  const [stationOptions, setStationOptions] = useState<{ value: string; label: string }[]>([])
  useEffect(() => {
    let alive = true
    api.getSettings().then((result) => {
      if (!alive) return
      const raw = result.settings?.stationProfiles || ''
      let rows: Array<Record<string, unknown>> = []
      try {
        const parsed = JSON.parse(raw)
        if (Array.isArray(parsed)) rows = parsed
      } catch {
        rows = []
      }
      setStationOptions(rows.flatMap((item) => {
        const id = String(item.id || '')
        const name = String(item.name || '').trim()
        if (!id || !name) return []
        const orgName = String(item.orgName || '').trim()
        return [{ value: id, label: orgName ? `${name} / ${orgName}` : name }]
      }))
    }).catch(() => {
      if (alive) setStationOptions([])
    })
    return () => { alive = false }
  }, [])
  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<AutoTask | null>(null)
  const [form] = Form.useForm<FormValues>()
  const repeatWatch = Form.useWatch('repeat', form)
  const weekdaysWatch = Form.useWatch('weekdays', form)
  const timeWatch = Form.useWatch('time', form)
  const nameWatch = Form.useWatch('name', form)
  const indicatorsWatch = Form.useWatch('indicators', form)
  const autoFillWatch = Form.useWatch('autoFillGaps', form)
  const selectedIndicators = useMemo(() => indicatorsWatch || [], [indicatorsWatch])
  const [windows, setWindows] = useState<Record<string, [number, number]>>({})
  const [outputWindows, setOutputWindows] = useState<Record<string, [number, number]>>({})
  const [pathTemplate, setPathTemplate] = useState(DEFAULT_PATH_TEMPLATE)
  const [pathFolders, setPathFolders] = useState<PathFolder[]>([])
  const [pathStructure, setPathStructure] = useState('')
  const [customFilenames, setCustomFilenames] = useState<CustomFileNames>({})
  const [taskDownloadDir, setTaskDownloadDir] = useState('')
  const [structureBlocked, setStructureBlocked] = useState(false)
  // 进过第 3 步才会把回显的文件夹结构提交上来
  const [structureSeen, setStructureSeen] = useState(false)
  const [step, setStep] = useState(0)
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([])
  const [groups, setGroups] = useState<WorkflowGroup[]>([])
  const workflowLabels = useMemo<Record<string, string>>(
    () => Object.fromEntries(workflows.map((item) => [item.name, item.label || item.name])),
    [workflows]
  )
  const [downloadRoot, setDownloadRoot] = useState('')
  const [taskProgressOpen, setTaskProgressOpen] = useState(false)
  const [taskProgressName, setTaskProgressName] = useState('')
  const [taskProgressTitle, setTaskProgressTitle] = useState('')
  const [taskProgressForceRerun, setTaskProgressForceRerun] = useState(false)
  const [catchupOpen, setCatchupOpen] = useState(false)
  const [catchupSeed, setCatchupSeed] = useState(0)
  const [catchupProgressOpen, setCatchupProgressOpen] = useState(false)
  const [catchupRun, setCatchupRun] = useState<CatchupRun | null>(null)
  const [catchupTitle, setCatchupTitle] = useState('补数据')

  useEffect(() => {
    let alive = true
    const pull = (): void => {
      settingsStore.load().then((settings) => {
        if (alive) setDownloadRoot(settings.downloadDir || '')
      }).catch(() => undefined)
    }
    pull()
    window.addEventListener('settings-updated', pull)
    return () => {
      alive = false
      window.removeEventListener('settings-updated', pull)
    }
  }, [])

  useEffect(() => {
    if (!modalOpen || !indicatorsWatch) return
    setWindows((prev) => {
      let changed = false
      const next = { ...prev }
      const saved = editing?.indicatorWindows || {}
      const legacy = Boolean(editing) && Object.keys(saved).length === 0
      const legacySpan = legacy ? offsetsFromBackfill(editing?.backfillDays ?? 1, editing?.coverDays ?? 0) : null
      for (const name of indicatorsWatch) {
        if (next[name]) continue
        const workflow = workflows.find((item) => item.name === name)
        if (!workflow) continue
        if (workflow.date_kind === 'month') {
          next[name] = legacy ? [-1, -1] : clampMonthSpan([workflow.window_start ?? -1, workflow.window_end ?? -1])
        } else if (workflow.date_kind === 'week') {
          next[name] = clampWeekSpan([workflow.window_start ?? 0, workflow.window_end ?? 0])
        } else if (legacySpan) {
          next[name] = legacySpan
        } else {
          next[name] = [workflow.window_start ?? -1, workflow.window_end ?? -1]
        }
        changed = true
      }
      for (const key of Object.keys(next)) {
        if (!indicatorsWatch.includes(key)) {
          delete next[key]
          changed = true
        }
      }
      return changed ? next : prev
    })
  }, [modalOpen, indicatorsWatch, workflows, editing])

  const refreshBuiltinStatus = useCallback(async () => {
    try {
      const res = await api.getBuiltinTaskStatus()
      setBuiltinStatus(res.items || {})
      setTaskSchedules(res.schedules || {})
    } catch {
      // ignore if backend not ready
    }
  }, [])

  // 每分钟刷新「下次执行」倒计时与缺口状态
  const [, setTick] = useState(0)
  useEffect(() => {
    const t = setInterval(() => {
      setTick((x) => x + 1)
      void refreshBuiltinStatus()
    }, 60_000)
    return () => clearInterval(t)
  }, [refreshBuiltinStatus])

  useEffect(() => {
    let alive = true
    const init = async () => {
      try {
        const remote = await loadTasksFromApi()
        if (alive) setTasks(remote)
        void refreshBuiltinStatus()
      } finally {
        if (alive) setInitialLoading(false)
      }
    }
    void init()
    api.listWorkflows().then((rows) => { if (alive) setWorkflows(rows) }).catch(() => {})
    api.listWorkflowGroups().then((rows) => { if (alive) setGroups(rows) }).catch(() => {})
    return () => {
      alive = false
    }
  }, [refreshBuiltinStatus])

  const persist = useCallback(async (next: AutoTask[], dirty: AutoTask[]): Promise<boolean> => {
    const prev = tasks
    setTasks(next)
    if (!dirty.length) return true
    try {
      await saveTaskConfigs(dirty)
      void refreshBuiltinStatus()
      return true
    } catch (err) {
      setTasks(prev)
      message.error('保存任务失败：' + (err instanceof Error ? err.message : String(err)))
      return false
    }
  }, [tasks, message, refreshBuiltinStatus])

  const [showLegacyTasks, setShowLegacyTasks] = useState(false)

  const filtered = useMemo(() => {
    const kw = keyword.trim().toLowerCase()
    if (!kw) return tasks
    return tasks.filter(
      (t) =>
        t.name.toLowerCase().includes(kw) ||
        t.indicators.some((id) => {
          const item = workflows.find((workflow) => workflow.name === id)
          return (item ? workflowPath(item, groups) : id).toLowerCase().includes(kw)
        }) ||
        (t.remark || '').toLowerCase().includes(kw)
    )
  }, [tasks, keyword, workflows, groups])

  const builtinFiltered = useMemo(
    () => filtered.filter((t) => Boolean(t.builtinRole) || t.id === 'builtin_public' || t.id === 'builtin_private'),
    [filtered]
  )
  const legacyCustomFiltered = useMemo(
    () => filtered.filter((t) => !(Boolean(t.builtinRole) || t.id === 'builtin_public' || t.id === 'builtin_private')),
    [filtered]
  )

  const goNext = async (): Promise<void> => {
    if (step === 0) {
      try {
        await form.validateFields()
      } catch {
        return
      }
    }
    setStep((current) => Math.min(current + 1, TASK_EDITOR_STEPS.length - 1))
  }

  const openCreate = (): void => {
    setEditing(null)
    form.setFieldsValue({
      name: '',
      login: defaultLoginOf(tasks, workflows),
      indicators: [],
      repeat: 'daily',
      weekdays: [1, 2, 3, 4, 5],
      time: dayjs('09:00', 'HH:mm'),
      enabled: false,
      remark: '',
      uploadProfileId: undefined,
      autoUpload: false,
      indicatorRetry: 3,
      ukeyStationIds: [],
      stationMode: 'all',
      retentionDays: 30,
      retryTimesText: '',
      autoFillGaps: false,
      syncAllIndicators: false
    })
    setWindows({})
    setOutputWindows({})
    setPathTemplate(DEFAULT_PATH_TEMPLATE)
    setPathFolders([])
    setPathStructure('')
    setCustomFilenames({})
    setTaskDownloadDir('')
    setStructureBlocked(false)
    setStructureSeen(false)
    setStep(0)
    setModalOpen(true)
  }

  const pickTaskDownloadDir = async (): Promise<void> => {
    if (!window.api?.pickDir) {
      message.warning('请在桌面端里选择文件夹，或直接输入完整路径')
      return
    }
    const picked = await window.api.pickDir()
    if (picked) setTaskDownloadDir(picked)
  }

  const openEdit = (task: AutoTask): void => {
    setEditing(task)
    form.setFieldsValue({
      name: task.name,
      login: task.login || '',
      indicators: task.indicators,
      repeat: task.repeat,
      weekdays: task.weekdays || [1, 2, 3, 4, 5],
      time: dayjs(task.time, 'HH:mm'),
      enabled: task.enabled,
      remark: task.remark || '',
      uploadProfileId: task.uploadProfileId || undefined,
      autoUpload: Boolean(task.autoUpload),
      indicatorRetry: task.indicatorRetry ?? 3,
      ukeyStationIds: task.ukeyStationIds || [],
      stationMode: task.stationMode || 'all',
      retentionDays: task.retentionDays || (task.builtinRole === 'private' ? 60 : 30),
      retryTimesText: (task.retryTimes || []).join(', '),
      autoFillGaps: Boolean(task.autoFillGaps),
      syncAllIndicators: Boolean(task.syncAllIndicators)
    })
    const saved = Object.fromEntries(
      Object.entries(task.indicatorWindows || {}).map(([name, window]) => [name, [window.start, window.end] as [number, number]])
    )
    setWindows(saved)
    setOutputWindows(Object.fromEntries(
      Object.entries(task.outputWindows || {}).map(([key, window]) => [key, [window.start, window.end] as [number, number]])
    ))
    setPathTemplate(task.pathTemplate || '')
    setPathFolders(task.pathFolders || [])
    setPathStructure(task.pathStructure || '')
    setCustomFilenames(task.customFilenames || {})
    setTaskDownloadDir(task.downloadDir || '')
    setStructureBlocked(false)
    setStructureSeen(false)
    setStep(0)
    setModalOpen(true)
  }

  const handleSubmit = async (): Promise<void> => {
    if (structureBlocked) {
      message.error('存储结构有错误，先在「存储结构」里处理')
      setStep(2)
      return
    }
    const savedAsFolders = !structureSeen && !pathStructure.trim() && selectedIndicators.some((name) =>
      (workflows.find((item) => item.name === name)?.outputs || []).some((output) => /[\\/]/.test(output.save_as || '')))
    if (savedAsFolders) {
      // 运行时已忽略 save_as 里的目录，不确认结构的话同名文件会落到根目录互相覆盖
      message.warning('工作流 save_as 里写了目录，先确认存储结构再保存')
      setStep(2)
      return
    }
    try {
      const values = await form.validateFields()
      const indicatorWindows: Record<string, { start: number; end: number }> = {}
      let dayWindow: { start: number; end: number } | undefined
      const legacy = Boolean(editing) && Object.keys(editing?.indicatorWindows || {}).length === 0
      for (const name of values.indicators || []) {
        const workflow = workflows.find((item) => item.name === name)
        const month = workflow?.date_kind === 'month'
        const week = workflow?.date_kind === 'week'
        const fallback: [number, number] = month
          ? (legacy ? [-1, -1] : [workflow?.window_start ?? -1, workflow?.window_end ?? -1])
          : week
            ? [workflow?.window_start ?? 0, workflow?.window_end ?? 0]
          : legacy
            ? offsetsFromBackfill(editing?.backfillDays ?? 1, editing?.coverDays ?? 0)
            : [workflow?.window_start ?? -1, workflow?.window_end ?? -1]
        const span = month ? clampMonthSpan(windows[name] || fallback)
          : week ? clampWeekSpan(windows[name] || fallback) : (windows[name] || fallback)
        indicatorWindows[name] = { start: span[0], end: span[1] }
        if (!month && !week && !dayWindow) dayWindow = indicatorWindows[name]
      }
      const savedOutputWindows: Record<string, { start: number; end: number }> = {}
      for (const [key, span] of Object.entries(outputWindows)) {
        if ((values.indicators || []).some((name) => key.startsWith(`${name}::`))) {
          savedOutputWindows[key] = { start: span[0], end: span[1] }
        }
      }
      const timeStr = values.time ? values.time.format('HH:mm') : (editing?.time || '09:00')
      const resolvedRepeat: 'daily' | 'weekly' = values.repeat || editing?.repeat || 'daily'
      const nextIndicators = values.indicators || []
      const prevIndicators = editing?.indicators || []
      const indicatorsEdited = Boolean(
        editing?.builtinRole && (
          nextIndicators.length !== prevIndicators.length
          || nextIndicators.some((id, idx) => id !== prevIndicators[idx])
        )
      )
      // 解锁手工改过内置任务的指标清单后，自动关闭自动全量同步，避免下次刷新被自动刷回原清单
      const autoDisabledSync = indicatorsEdited && Boolean(editing?.syncAllIndicators) && Boolean(values.syncAllIndicators)
      const resolvedSyncAll = autoDisabledSync ? false : Boolean(values.syncAllIndicators)
      const payload: AutoTask = {
        id: editing?.id || uid(),
        name: values.name.trim(),
        login: values.login || '',
        indicators: nextIndicators,
        repeat: resolvedRepeat,
        weekdays: resolvedRepeat === 'weekly' ? values.weekdays : undefined,
        time: timeStr,
        backfillDays: dayWindow ? (dayWindow.start < 0 ? -dayWindow.start : 0) : (editing?.backfillDays ?? 1),
        coverDays: dayWindow ? (dayWindow.end >= 0 ? dayWindow.end + 1 : 0) : (editing?.coverDays ?? 0),
        indicatorWindows,
        outputWindows: savedOutputWindows,
        pathTemplate,
        // 内置公有/私有任务统一走全局目录；手动任务支持单独指定下载根目录
        downloadDir: editing?.builtinRole ? '' : taskDownloadDir.trim(),
        pathFolders,
        pathStructure,
        customFilenames,
        uploadProfileId: isPersonal ? '' : (values.uploadProfileId || ''),
        autoUpload: isPersonal ? false : Boolean(values.autoUpload),
        indicatorRetry: Number(values.indicatorRetry ?? 3),
        ukeyStationIds: isPersonal ? [] : (values.ukeyStationIds || []),
        stationMode: isPersonal ? 'all' : (values.stationMode === 'any_one' ? 'any_one' : 'all'),
        builtinRole: editing?.builtinRole || '',
        retentionDays: !isPersonal && values.autoFillGaps ? Math.max(1, Number(values.retentionDays ?? 30)) : 0,
        retryTimes: isPersonal ? [] : parseRetryTimesInput(values.retryTimesText, timeStr),
        autoFillGaps: isPersonal ? false : Boolean(values.autoFillGaps),
        syncAllIndicators: isPersonal ? false : resolvedSyncAll,
        enabled: isPersonal ? false : Boolean(values.enabled),
        remark: values.remark?.trim() || undefined,
        createdAt: editing?.createdAt || Date.now()
      }
      if (autoDisabledSync) {
        message.info('已保留你的手工指标清单，并自动关闭「自动同步新指标」以防被覆盖')
      }
      const next = editing
        ? tasks.map((t) => (t.id === editing.id ? payload : t))
        : [payload, ...tasks]
      const savedOk = await persist(next, [payload])
      if (!savedOk) return

      // 同时保存为后端 YAML 任务文件（含调度信息）
      try {
        const weekdaysStr = payload.weekdays?.length
          ? `\nweekdays:\n${payload.weekdays.map((d: number) => `  - ${d}`).join('\n')}`
          : ''
        const yamlText = [
          `name: "${payload.name}"`,
          `description: "${payload.remark || ''}"`,
          `login: ${payload.login || ''}`,
          `start_page: "https://pm.gd.csg.cn/portal/#/home"`,
          `stop_on_error: true`,
          `enabled: ${payload.enabled ? 'true' : 'false'}`,
          `repeat: ${payload.repeat}`,
          `time: "${payload.time}"`,
          `backfill_days: ${payload.backfillDays}`,
          `cover_days: ${payload.coverDays}`,
          `indicator_retry: ${payload.indicatorRetry ?? 3}`,
          weekdaysStr,
          'indicator_windows:',
          ...Object.entries(payload.indicatorWindows || {}).flatMap(([name, window]) => [
            `  ${JSON.stringify(name)}:`,
            `    start: ${window.start}`,
            `    end: ${window.end}`
          ]),
          ...(Object.keys(payload.outputWindows || {}).length ? ['output_windows:'] : []),
          ...Object.entries(payload.outputWindows || {}).flatMap(([key, window]) => [
            `  ${JSON.stringify(key)}:`,
            `    start: ${window.start}`,
            `    end: ${window.end}`
          ]),
          `indicators:`,
          ...payload.indicators.map((i: string) => `  - ${i}`),
          '',
        ].filter(l => l !== '').join('\n')
        await api.saveTask(payload.id, { name: payload.name, yaml_text: yamlText })
      } catch { /* ignore if backend not available */ }

      if (editing?.builtinRole) {
        setUnlockedBuiltinIds((prev) => {
          const copy = new Set(prev)
          copy.delete(editing.id)
          return copy
        })
      }
      setModalOpen(false)
      message.success(editing ? '已保存任务' : '任务已创建')
    } catch {
      // 校验错误都在基本信息里，跳回去让人看到提示
      setStep(0)
    }
  }

  const handleDelete = (task: AutoTask): void => {
    modal.confirm({
      title: `删除任务"${task.name}"？`,
      content: '删除后将不再按计划执行，已生成的历史数据不受影响。',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await api.deleteTaskConfig(task.id)
          await persist(tasks.filter((t) => t.id !== task.id), [])
          message.success('已删除')
        } catch (err) {
          message.error('删除任务失败：' + (err instanceof Error ? err.message : String(err)))
          throw err
        }
      }
    })
  }

  const toggleEnabled = (task: AutoTask, enabled: boolean): void => {
    const updated = { ...task, enabled }
    void persist(tasks.map((t) => (t.id === task.id ? updated : t)), [updated])
  }

  const startTaskProgress = (task: AutoTask, forceRerun = false): void => {
    setTaskProgressName(task.id)
    setTaskProgressTitle(forceRerun ? `${task.name}（手动试跑）` : task.name)
    setTaskProgressForceRerun(forceRerun)
    setTaskProgressOpen(true)
  }

  const runNow = async (task: AutoTask, options?: { forceRerun?: boolean }): Promise<void> => {
    const forceRerun = Boolean(options?.forceRerun)
    if (isPersonal) {
      gateRun(`执行「${task.name}」`, () => startTaskProgress(task, true))
      return
    }
    try {
      const pre = await api.checkPreflight(task.id)
      if (!pre.ok && pre.issues.length > 0) {
        modal.confirm({
          title: '运行前就绪检查提示',
          width: 480,
          okText: '仍要继续执行',
          cancelText: '先去准备硬件/网络',
          content: (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
              {pre.issues.map((issue, idx) => (
                <div
                  key={idx}
                  style={{
                    padding: '8px 12px',
                    borderRadius: 8,
                    background: 'var(--app-warn-soft, #fffbe6)',
                    border: '1px solid var(--app-warn-border, #ffe58f)',
                    fontSize: 13
                  }}
                >
                  <div style={{ fontWeight: 600, color: '#d97706', marginBottom: 2 }}>
                    {issue.kind === 'wifi' ? '📶 ' : '🔑 '}
                    {issue.title}
                  </div>
                  <div style={{ color: 'var(--app-text-secondary, #59606b)', fontSize: 12.5, lineHeight: 1.55 }}>{issue.detail}</div>
                </div>
              ))}
            </div>
          ),
          onOk: () => startTaskProgress(task, forceRerun)
        })
        return
      }
    } catch {
      // 检查接口不可用时不阻断用户执行
    }
    startTaskProgress(task, forceRerun)
  }

  const confirmManualTestRun = (task: AutoTask): void => {
    modal.confirm({
      title: `手动试跑「${task.name}」一次？`,
      width: 440,
      okText: '开始试跑',
      cancelText: '取消',
      content: task.autoFillGaps
        ? '仅用于联调验证或平台订正后强制重采当期日常窗口（不会修改定时计划，也不会重采全部历史保留期）。'
        : '仅按本任务配置的指标日期与上传设置临时执行一次，用于联调验证或强制重跑，不会修改定时计划。',
      onOk: () => { void runNow(task, { forceRerun: true }) }
    })
  }

  // ---- 导出全部任务配置 ----
  const handleExportAllTaskConfigs = useCallback(() => {
    void api.exportAllTaskConfigs().then((url) => window.open(url))
  }, [])

  return (
    <div style={{ padding: '0 16px' }}>
      {/* 顶部工具栏：个人单机模式支持自建手动任务，公共值守模式保持内置双核心任务 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 16,
          gap: 12,
          flexWrap: 'wrap'
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
          <Input.Search
            placeholder={isPersonal ? '搜索任务名、指标或备注' : '搜索指标或备注'}
            allowClear
            style={{ width: 260 }}
            onChange={(e) => setKeyword(e.target.value)}
            onSearch={setKeyword}
          />
          {!isPersonal && (
            <span style={{ fontSize: 12.5, color: 'var(--app-text-muted, #6b7280)' }}>
              系统由内置「公有 / 私有」双任务全量覆盖，按需取数请直接在
              <Button type="link" size="small" style={{ padding: '0 4px', height: 'auto' }} onClick={() => navigate('/')}>
                数据总览
              </Button>
              框选打包下载
            </span>
          )}
        </div>
        <Space>
          <Tooltip title={isPersonal ? '刷新任务列表' : '重新加载本地任务与补缺进度'}>
            <Button icon={<ReloadOutlined />} onClick={async () => {
              const remote = await loadTasksFromApi()
              setTasks(remote)
              if (!isPersonal) void refreshBuiltinStatus()
            }} />
          </Tooltip>
          {isPersonal ? (
            <>
              {(() => {
                const netCheck = envStatus?.checks?.find((c) => c.key === 'network')
                const ukeyCheck = envStatus?.checks?.find((c) => c.key === 'ukey')
                const dotColor = !envStatus
                  ? '#94a3b8'
                  : envStatus.canAutoRun
                    ? '#10b981'
                    : envStatus.hasError
                      ? '#ef4444'
                      : '#f59e0b'
                const statusLabel = !envStatus
                  ? '环境自检'
                  : envStatus.canAutoRun
                    ? '环境就绪'
                    : netCheck && netCheck.status !== 'ok'
                      ? '网络未通'
                      : ukeyCheck && ukeyCheck.status !== 'ok'
                        ? '待插 U-Key'
                        : '环境待确认'
                return (
                  <Tooltip title="点击查看网络与 U-Key 实时状态并重新检测">
                    <Button
                      loading={personalChecking}
                      onClick={openManualCheck}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
                    >
                      {!personalChecking && (
                        <span
                          style={{
                            width: 7,
                            height: 7,
                            borderRadius: '50%',
                            background: dotColor,
                            display: 'inline-block',
                            flexShrink: 0
                          }}
                        />
                      )}
                      <span>{statusLabel}</span>
                    </Button>
                  </Tooltip>
                )
              })()}
              <Button icon={<CalendarOutlined />} onClick={() => {
                setCatchupSeed((n) => n + 1)
                setCatchupOpen(true)
              }}>
                补数据
              </Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
                新建手动任务
              </Button>
            </>
          ) : (
            <>
              <Button icon={<ExportOutlined />} onClick={handleExportAllTaskConfigs}>
                导出配置
              </Button>
              <Button icon={<CalendarOutlined />} onClick={() => {
                setCatchupSeed((n) => n + 1)
                setCatchupOpen(true)
              }}>
                补数据
              </Button>
            </>
          )}
        </Space>
      </div>

      {/* 个人单机：手动任务列表 */}
      {isPersonal ? (
        initialLoading ? (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))',
              gap: 16
            }}
          >
            {[0, 1].map((idx) => (
              <Card key={idx} style={{ borderRadius: 12 }}>
                <Skeleton active title={{ width: '45%' }} paragraph={{ rows: 3 }} />
              </Card>
            ))}
          </div>
        ) : legacyCustomFiltered.length === 0 ? (
          <Card style={{ textAlign: 'center', padding: '44px 16px', borderRadius: 12 }}>
            <Empty
              description={keyword ? '没有匹配的任务' : '暂无手动任务'}
            >
              {!keyword && (
                <Space>
                  <Button type="primary" icon={<PlusOutlined />} onClick={openCreate}>
                    新建手动任务
                  </Button>
                  <Button icon={<CalendarOutlined />} onClick={() => {
                    setCatchupSeed((n) => n + 1)
                    setCatchupOpen(true)
                  }}>
                    补数据
                  </Button>
                </Space>
              )}
            </Empty>
          </Card>
        ) : (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))',
              gap: 16
            }}
          >
            {legacyCustomFiltered.map((task) => {
              const dateLines = describeTaskDateLines(task, workflows, groups)
              return (
                <Card
                  key={task.id}
                  styles={{
                    body: {
                      padding: 18,
                      height: '100%',
                      display: 'flex',
                      flexDirection: 'column'
                    }
                  }}
                  style={{
                    borderRadius: 12,
                    height: '100%',
                    position: 'relative',
                    background: 'var(--app-surface, #ffffff)'
                  }}
                  hoverable
                >
                  <div style={{ position: 'absolute', top: 12, right: 12, display: 'flex', gap: 4 }}>
                    <Tooltip title="编辑任务">
                      <Button type="text" icon={<EditOutlined />} onClick={() => openEdit(task)} />
                    </Tooltip>
                    <Tooltip title="删除任务">
                      <Button type="text" danger icon={<DeleteOutlined />} onClick={() => handleDelete(task)} />
                    </Tooltip>
                  </div>

                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 8,
                      flexWrap: 'nowrap',
                      minWidth: 0,
                      marginBottom: 12,
                      paddingRight: 72
                    }}
                  >
                    <Tooltip title={task.name}>
                      <span
                        style={{
                          fontSize: 16,
                          fontWeight: 600,
                          color: 'var(--app-text, #1A1D21)',
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                          minWidth: 0
                        }}
                      >
                        {task.name}
                      </span>
                    </Tooltip>
                    <Tag color="cyan" bordered={false} style={{ margin: 0, flexShrink: 0 }}>
                      手动任务
                    </Tag>
                    <Tag bordered={false} style={{ margin: 0, flexShrink: 0 }}>
                      {task.indicators.length} 项指标
                    </Tag>
                  </div>

                  <div style={{ fontSize: 13, color: '#5A6068', lineHeight: 1.9, display: 'flex', flexDirection: 'column', gap: 2, marginBottom: 14 }}>
                    <InfoLine
                      icon={<CalendarOutlined />}
                      label="指标日期"
                      value={dateLines.join('；')}
                      tooltip={
                        <div>{dateLines.map((line, index) => <div key={index} style={{ whiteSpace: 'nowrap' }}>{line}</div>)}</div>
                      }
                    />
                    <InfoLine
                      icon={<FolderOutlined />}
                      label="存储结构"
                      value={task.pathStructure?.trim() ? '自定义目录结构' : describeStorage(task.pathTemplate)}
                    />
                    {task.downloadDir?.trim() && (
                      <InfoLine
                        icon={<FolderOpenOutlined />}
                        label="下载目录"
                        value={task.downloadDir.trim()}
                      />
                    )}
                    {task.remark?.trim() && (
                      <InfoLine
                        icon={<ExclamationCircleOutlined />}
                        label="备注"
                        value={task.remark.trim()}
                      />
                    )}
                  </div>

                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      marginTop: 'auto',
                      paddingTop: 12,
                      borderTop: '1px solid var(--app-border-subtle, #F0F1F2)'
                    }}
                  >
                    <span style={{ fontSize: 12, color: 'var(--app-text-muted, #8A8F95)' }}>
                      手动执行
                    </span>
                    <Button
                      type="primary"
                      icon={<PlayCircleOutlined />}
                      loading={personalChecking}
                      onClick={() => { void runNow(task, { forceRerun: true }) }}
                    >
                      立即运行
                    </Button>
                  </div>
                </Card>
              )
            })}
          </div>
        )
      ) : (
      <>
      {/* 内置公有 / 私有核心任务卡片网格 */}
      {initialLoading ? (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))',
            gap: 16
          }}
        >
          {[0, 1].map((idx) => (
            <Card key={idx} style={{ borderRadius: 12 }}>
              <Skeleton active title={{ width: '45%' }} paragraph={{ rows: 4 }} />
            </Card>
          ))}
        </div>
      ) : builtinFiltered.length === 0 ? (
        <Card style={{ textAlign: 'center', padding: '40px 0' }}>
          <Empty
            description={keyword ? '没有匹配的内置任务' : '内置「公有 / 私有」任务尚未初始化，请点击右上角刷新重试'}
          />
        </Card>
      ) : (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))',
            gap: 16
          }}
        >
          {builtinFiltered.map((task) => {
            const next = task.enabled ? nextRun(task) : null
            const dateLines = describeTaskDateLines(task, workflows, groups)
            const isBuiltin = Boolean(task.builtinRole)
            const isLocked = isBuiltin && !unlockedBuiltinIds.has(task.id)
            const toggleBuiltinLock = (): void => {
              if (!isLocked) {
                setUnlockedBuiltinIds((prev) => {
                  const copy = new Set(prev)
                  copy.delete(task.id)
                  return copy
                })
                message.info(`已重新锁定「${task.name}」`)
                return
              }
              modal.confirm({
                title: `解锁内置任务「${task.name}」？`,
                icon: <ExclamationCircleOutlined />,
                content: '该任务由系统内置维护标准存储目录与全量补缺策略，非必要不建议修改。确认临时解锁进行编辑吗？',
                okText: '确认解锁',
                cancelText: '取消',
                onOk: () => {
                  setUnlockedBuiltinIds((prev) => {
                    const copy = new Set(prev)
                    copy.add(task.id)
                    return copy
                  })
                  message.warning(`已临时解锁「${task.name}」，保存后将自动重新锁定`)
                }
              })
            }
            const fillStat = builtinStatus[task.id]
            const cardSched = fillStat?.schedule || taskSchedules[task.id]
            const hasGapWork = Boolean(
              task.autoFillGaps && (
                (fillStat ? fillStat.total_gaps > 0 : false)
                || cardSched?.next_run_kind === 'gap_retry'
                || cardSched?.next_run_kind === 'daily_fill'
              )
            )
            const retentionDays = task.retentionDays || (task.builtinRole === 'private' ? 60 : 30)
            const fillPct = fillStat && fillStat.total_cells > 0 ? fillStat.fill_rate_pct : 0
            const fillFull = Boolean(fillStat && fillStat.total_gaps === 0 && fillStat.total_cells > 0)
            const fillColor = fillFull
              ? '#10B981'
              : fillStat && fillStat.total_cells > 0
                ? 'var(--app-primary, #1F5FFF)'
                : 'var(--app-text-muted, #8c95a2)'
            const fillTooltip = fillStat ? (
              <div style={{ fontSize: 12, lineHeight: 1.6 }}>
                <div style={{ fontWeight: 600, marginBottom: 2 }}>
                  保留期 {fillStat.start_date.slice(5)} ～ {fillStat.end_date.slice(5)}（留 {retentionDays} 天）
                </div>
                {fillStat.total_cells === 0 ? (
                  <div>导入指标工作流后自动纳入监测</div>
                ) : (
                  <>
                    <div>
                      到位率 <strong>{fillStat.fill_rate_pct}%</strong>
                      {fillStat.total_gaps === 0 ? ' · 已全满' : ` · 缺 ${fillStat.total_gaps}`}
                    </div>
                    <div style={{ opacity: 0.85 }}>
                      完整 {fillStat.ok_cells}/{fillStat.total_cells} · 缺失 {fillStat.missing_cells} · 空表/缺列 {fillStat.incomplete_cells}
                    </div>
                  </>
                )}
              </div>
            ) : null
            return (
              <Card
                key={task.id}
                styles={{
                  body: {
                    padding: task.autoFillGaps && fillStat ? '18px 18px 20px' : 18,
                    height: '100%',
                    display: 'flex',
                    flexDirection: 'column'
                  }
                }}
                style={{
                  borderRadius: 12,
                  height: '100%',
                  position: 'relative',
                  overflow: 'hidden',
                  background: task.builtinRole === 'public'
                    ? 'var(--app-primary-soft, #f8faff)'
                    : task.builtinRole === 'private'
                      ? 'var(--app-success-soft, #f6fbf8)'
                      : 'var(--app-surface, #ffffff)',
                  borderColor: task.builtinRole === 'public'
                    ? 'var(--app-primary-border, #e4ecfb)'
                    : task.builtinRole === 'private'
                      ? 'var(--app-success-border, #e0efe6)'
                      : undefined
                }}
                hoverable
              >
                {/* 右上角操作 */}
                <div
                  style={{
                    position: 'absolute',
                    top: 12,
                    right: 12,
                    display: 'flex',
                    gap: 4
                  }}
                >
                  {isBuiltin && (
                    <Tooltip title={isLocked ? '已锁定（内置核心任务，点击解锁后才可修改）' : '已临时解锁（点击重新锁定）'}>
                      <Button
                        type="text"
                        icon={isLocked ? <LockOutlined style={{ color: '#d97706' }} /> : <UnlockOutlined style={{ color: '#1F5FFF' }} />}
                        onClick={toggleBuiltinLock}
                        aria-label={isLocked ? '解锁内置任务' : '重新锁定内置任务'}
                      />
                    </Tooltip>
                  )}
                  <Tooltip title={isLocked ? '内置任务已锁定，请先点击锁图标解锁' : '编辑'}>
                    <Button
                      type="text"
                      icon={<EditOutlined />}
                      disabled={isLocked}
                      onClick={() => openEdit(task)}
                    />
                  </Tooltip>
                  {!isBuiltin && (
                    <Tooltip title="删除">
                      <Button
                        type="text"
                        danger
                        icon={<DeleteOutlined />}
                        onClick={() => handleDelete(task)}
                      />
                    </Tooltip>
                  )}
                  {!hasGapWork && (
                    <Dropdown
                      trigger={['click']}
                      placement="bottomRight"
                      menu={{
                        items: [
                          {
                            key: 'manual-test-run',
                            icon: <PlayCircleOutlined />,
                            label: '手动试跑一次',
                            onClick: () => confirmManualTestRun(task)
                          }
                        ]
                      }}
                    >
                      <Tooltip title="更多">
                        <Button
                          type="text"
                          icon={<EllipsisOutlined />}
                          aria-label="更多操作"
                        />
                      </Tooltip>
                    </Dropdown>
                  )}
                </div>

                {/* 标题 + 内置标签 + 紧凑到位率数字 */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 8,
                    flexWrap: 'nowrap',
                    minWidth: 0,
                    marginBottom: 12,
                    paddingRight: isBuiltin ? (hasGapWork ? 74 : 110) : (hasGapWork ? 74 : 110)
                  }}
                >
                  <Tooltip title={task.name}>
                    <span
                      style={{
                        fontSize: 16,
                        fontWeight: 600,
                        color: 'var(--app-text, #1A1D21)',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        minWidth: 0
                      }}
                    >
                      {task.name}
                    </span>
                  </Tooltip>
                  {isBuiltin && (
                    <Tag color={task.builtinRole === 'public' ? 'blue' : 'green'} bordered={false} style={{ margin: 0, flexShrink: 0 }}>
                      {task.builtinRole === 'public' ? '内置 · 公有' : '内置 · 私有'}
                    </Tag>
                  )}
                  {task.autoFillGaps && (
                    <Tag bordered={false} style={{ margin: 0, flexShrink: 0 }}>
                      留 {retentionDays} 天
                    </Tag>
                  )}
                  {task.autoFillGaps && fillStat && (
                    <Tooltip title={fillTooltip}>
                      <span
                        className="task-card-fill-stat"
                        style={{
                          marginLeft: 'auto',
                          flexShrink: 0,
                          fontSize: 12,
                          fontWeight: 600,
                          fontVariantNumeric: 'tabular-nums',
                          color: fillColor,
                          cursor: 'pointer'
                        }}
                        onClick={() => navigate('/')}
                      >
                        {fillStat.total_cells === 0
                          ? '待配指标'
                          : fillStat.total_gaps === 0
                            ? '100%'
                            : `${fillStat.fill_rate_pct}% · 缺 ${fillStat.total_gaps}`}
                      </span>
                    </Tooltip>
                  )}
                </div>

                {/* 信息行（全部单行不换行，超出省略号 + hover 完整提示） */}
                <div style={{ fontSize: 13, color: '#5A6068', lineHeight: 1.9, display: 'flex', flexDirection: 'column', gap: 2, marginBottom: 14 }}>
                  <InfoLine
                    icon={<CalendarOutlined />}
                    label="调度"
                    value={formatSchedule(task)}
                  />
                  <InfoLine
                    icon={<ReloadOutlined />}
                    label={task.autoFillGaps ? '指标' : '日期'}
                    value={task.autoFillGaps
                      ? (task.indicators.length > 0 ? `${task.indicators.length} 项` : '未配置')
                      : dateLines.join('；')}
                    tooltip={!task.autoFillGaps ? (
                      <div>{dateLines.map((line, index) => <div key={index} style={{ whiteSpace: 'nowrap' }}>{line}</div>)}</div>
                    ) : undefined}
                  />
                  <InfoLine
                    icon={<FolderOutlined />}
                    label="存储"
                    value={task.pathStructure?.trim() ? '自定义结构（YAML）' : describeStorage(task.pathTemplate)}
                  />
                  {(() => {
                    const sched = cardSched
                    const fallbackText = task.enabled && next ? next.format('YYYY-MM-DD HH:mm') : '已禁用'
                    const nextText = !task.enabled
                      ? '已禁用'
                      : sched?.next_run_label
                        ? `${sched.next_run_label}${sched.countdown_text ? ` · ${sched.countdown_text}` : ''}`
                        : fallbackText
                    if (!task.enabled || !sched) {
                      return (
                        <InfoLine
                          icon={<ClockCircleOutlined />}
                          label="下次执行"
                          value={nextText}
                        />
                      )
                    }
                    return (
                      <SchedulePlanPopover
                        schedule={sched}
                        plan={fillStat}
                        indicatorLabels={workflowLabels}
                        fallbackLines={!task.autoFillGaps ? dateLines : undefined}
                        placement="bottomLeft"
                        onRunNow={hasGapWork ? () => { void runNow(task) } : undefined}
                      >
                        {({ openModal }) => (
                          <div
                            onClick={openModal}
                            style={{ cursor: 'pointer', width: '100%' }}
                          >
                            <InfoLine
                              icon={<ClockCircleOutlined />}
                              label="下次执行"
                              value={nextText}
                              disableTooltip
                            />
                          </div>
                        )}
                      </SchedulePlanPopover>
                    )
                  })()}
                </div>

                {/* 状态 + 操作 */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginTop: 'auto',
                    paddingTop: 12,
                    borderTop: '1px solid var(--app-border-subtle, #F0F1F2)'
                  }}
                >
                  <Space size={8}>
                    <Tooltip title={isLocked ? '内置任务已锁定，请先点击右上角锁图标解锁' : undefined}>
                      <Switch
                        checked={task.enabled}
                        disabled={isLocked}
                        onChange={(v) => toggleEnabled(task, v)}
                      />
                    </Tooltip>
                    <Badge
                      status={task.enabled ? 'success' : 'default'}
                      text={
                        <span style={{ fontSize: 13, color: task.enabled ? '#10B981' : '#8A8F95' }}>
                          {task.enabled ? '已启用' : '已禁用'}
                        </span>
                      }
                    />
                  </Space>
                  <Space size={6}>
                    {isBuiltin && (
                      <Button icon={<AppstoreOutlined />} onClick={() => navigate('/')}>
                        到位图
                      </Button>
                    )}
                    {hasGapWork && (
                      <Tooltip
                        title={
                          fillStat && fillStat.total_gaps > 0
                            ? `保留期当前缺 ${fillStat.total_gaps} 项，点击立即补采`
                            : '存在待补缺口或历史数据，点击立即补采'
                        }
                      >
                        <Button
                          type="primary"
                          icon={<PlayCircleOutlined />}
                          onClick={() => { void runNow(task) }}
                        >
                          立即补缺
                        </Button>
                      </Tooltip>
                    )}
                  </Space>
                </div>

                {/* 底部贴边保留期完整度进度条（hover 展开详情，点击跳到位图） */}
                {task.autoFillGaps && fillStat && (
                  <Tooltip title={fillTooltip} placement="bottom">
                    <div
                      className="task-card-progress-hit"
                      role="progressbar"
                      aria-valuenow={Math.round(fillPct)}
                      aria-valuemin={0}
                      aria-valuemax={100}
                      onClick={() => navigate('/')}
                    >
                      <div className="task-card-progress-track">
                        <div
                          className="task-card-progress-fill"
                          style={{
                            width: `${Math.max(fillPct, fillStat.total_cells > 0 ? 2 : 0)}%`,
                            background: fillColor
                          }}
                        />
                      </div>
                    </div>
                  </Tooltip>
                )}
              </Card>
            )
          })}
        </div>
      )}

      {/* 历史遗留自定义任务折叠区（不再参与总览，仅支持查看/清理） */}
      {!initialLoading && legacyCustomFiltered.length > 0 && (
        <div style={{ marginTop: 20 }}>
          <Button
            type="text"
            size="small"
            icon={showLegacyTasks ? <DownOutlined /> : <RightOutlined />}
            style={{ color: 'var(--app-text-muted, #6b7280)', paddingLeft: 0 }}
            onClick={() => setShowLegacyTasks((v) => !v)}
          >
            历史自定义任务（{legacyCustomFiltered.length} 条 · 已归档，不再参与数据总览）
          </Button>
          {showLegacyTasks && (
            <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 8 }}>
              {legacyCustomFiltered.map((task) => (
                <Card key={task.id} size="small" style={{ borderRadius: 10 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      <strong style={{ fontSize: 13.5 }}>{task.name}</strong>
                      <Tag>{task.enabled ? '已启用' : '已停用'}</Tag>
                      <span style={{ fontSize: 12, color: 'var(--app-text-muted, #6b7280)' }}>
                        {task.indicators.length} 项指标：{task.indicators.slice(0, 4).join('、')}{task.indicators.length > 4 ? ' 等' : ''}
                      </span>
                    </div>
                    <Space size={6}>
                      {task.enabled && (
                        <Button size="small" onClick={() => toggleEnabled(task, false)}>
                          停用
                        </Button>
                      )}
                      <Button size="small" danger icon={<DeleteOutlined />} onClick={() => handleDelete(task)}>
                        删除
                      </Button>
                    </Space>
                  </div>
                </Card>
              ))}
            </div>
          )}
        </div>
      )}
      </>
      )}

      {/* 编辑任务 Modal */}
      <Modal
        title={
          editing
            ? (isPersonal ? '编辑手动任务' : '编辑任务')
            : (isPersonal ? '新建手动任务' : '新建采集任务')
        }
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        width={1100}
        destroyOnClose
        maskClosable={false}
        styles={{ body: { display: 'flex', flexDirection: 'column', maxHeight: '72vh', minHeight: 0 } }}
        footer={[
          <Button key="cancel" onClick={() => setModalOpen(false)}>取消</Button>,
          step > 0 && <Button key="prev" onClick={() => setStep(step - 1)}>上一步</Button>,
          step < TASK_EDITOR_STEPS.length - 1 && (
            <Button key="next" type={editing ? 'default' : 'primary'} onClick={goNext}>下一步</Button>
          ),
          (editing || step === TASK_EDITOR_STEPS.length - 1) && (
            <Button key="ok" type="primary" onClick={handleSubmit}>{editing ? '保存' : '创建任务'}</Button>
          )
        ]}
      >
        <Steps
          current={step}
          style={{ flexShrink: 0, margin: '8px 0 16px' }}
          onChange={(next) => {
            // 新建只能回头改，往前走要经过「下一步」校验；编辑时随便跳
            if (editing || next < step) setStep(next)
          }}
          items={TASK_EDITOR_STEPS.map((title, index) => ({ title, disabled: !editing && index > step }))}
        />
        {/* 步骤条固定，只有下面的内容滚动 */}
        <div className="task-editor-scroll">
        <div style={{ display: step === 0 ? 'block' : 'none' }}>
        <Form
          form={form}
          layout="vertical"
          requiredMark="optional"
          className="task-editor"
          style={{ marginTop: 8 }}
          initialValues={{
            repeat: 'daily',
            enabled: true
          }}
        >
          <div className="task-form-grid">
            <Form.Item label="任务名称" name="name" rules={[{ required: true, message: '请输入任务名称' }]}>
              <Input placeholder="例如：现货出清电量采集" maxLength={64} showCount value={nameWatch} />
            </Form.Item>
            {!isPersonal && (
              <>
                <Form.Item label="UKey" name="ukeyStationIds">
                  <Select
                    mode="multiple"
                    allowClear
                    placeholder="选择场站"
                    options={stationOptions}
                  />
                </Form.Item>
                <Form.Item
                  label="多场站策略"
                  name="stationMode"
                  tooltip="专有数据逐个场站轮询下载；公有数据只需任意一套可用 WiFi+UKey 成功下载即结束，优先选用已在线设备"
                >
                  <Select
                    options={[
                      { label: '专有数据（全部选中场站轮询）', value: 'all' },
                      { label: '公有数据（任一可用场站成功即止）', value: 'any_one' }
                    ]}
                  />
                </Form.Item>
              </>
            )}
            <Form.Item label="登录方式" name="login" tooltip="选择用于登录的工作流">
              <Select
                placeholder="选择登录工作流"
                allowClear
                options={workflows.filter(w => w.type === 'login').map((v) => ({ label: v.label || v.name, value: v.name }))}
              />
            </Form.Item>
            {isPersonal && (
              <Form.Item
                label="单指标重试次数"
                name="indicatorRetry"
                tooltip="下载超时、元素等待超时、业务页丢失、导航失败时，先回到工作台再试。默认 3 次。"
              >
                <InputNumber min={0} max={10} precision={0} style={{ width: '100%' }} />
              </Form.Item>
            )}
          </div>

          <Form.Item
            label="采集指标"
            name="indicators"
            rules={editing?.builtinRole ? [] : [
              { required: true, message: '至少选择一个指标' },
              {
                validator: (_, val: string[]) =>
                  val && val.length > 0
                    ? Promise.resolve()
                    : Promise.reject(new Error('至少选择一个指标'))
              }
            ]}
          >
            <IndicatorTreeSelect workflows={workflows} groups={groups} placeholder="选择采集指标" />
          </Form.Item>

          {!isPersonal && (
            <>
              {/* 保留期全量补缺 */}
              <div
                style={{
                  background: 'var(--app-surface-subtle, #fafbf9)',
                  border: '1px solid var(--app-border, #e7e8e3)',
                  borderRadius: 10,
                  padding: '10px 14px',
                  marginBottom: 14
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: autoFillWatch ? 10 : 0 }}>
                  <span style={{ fontWeight: 600, fontSize: 13.5, color: 'var(--app-text, #1A1D21)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <span>保留期自动补缺</span>
                    <Tooltip title="自动扫描本地缺失、空表或缺列文件，在重试时段再次尝试，已完整到位的自动跳过">
                      <ExclamationCircleOutlined style={{ color: '#98a2b3', fontSize: 13, cursor: 'help' }} />
                    </Tooltip>
                  </span>
                  <Form.Item name="autoFillGaps" valuePropName="checked" style={{ marginBottom: 0 }}>
                    <Switch checkedChildren="开" unCheckedChildren="关" />
                  </Form.Item>
                </div>
                {autoFillWatch && (
                  <div className="task-form-grid" style={{ marginTop: 8 }}>
                    <Form.Item
                      label="保留天数"
                      name="retentionDays"
                      tooltip="保证最近 N 天内到期数据本地齐全"
                    >
                      <InputNumber min={1} max={365} precision={0} addonAfter="天" style={{ width: '100%' }} />
                    </Form.Item>
                    <Form.Item
                      label="重试时间点"
                      name="retryTimesText"
                      tooltip="逗号分隔，如 11:30, 15:00, 18:30, 21:30；已满自动跳过"
                    >
                      <Input placeholder="11:30, 15:00, 18:30, 21:30" />
                    </Form.Item>
                    {editing?.builtinRole && (
                      <Form.Item
                        label="自动同步新指标"
                        name="syncAllIndicators"
                        tooltip="导入新的公有或私有指标工作流时自动纳入本任务"
                        valuePropName="checked"
                      >
                        <Switch checkedChildren="开" unCheckedChildren="关" />
                      </Form.Item>
                    )}
                  </div>
                )}
              </div>

              <div className="task-form-grid task-schedule-grid">
                <Form.Item label="执行时间" required style={{ marginBottom: 8 }}>
                  <Space.Compact style={{ width: '100%' }}>
                    <Form.Item name="repeat" noStyle>
                      <Select
                        style={{ width: 120 }}
                        options={[
                          { label: '每天', value: 'daily' },
                          { label: '每周', value: 'weekly' }
                        ]}
                      />
                    </Form.Item>
                    <Form.Item
                      name="time"
                      noStyle
                      rules={[{ required: true, message: '请选择时间' }]}
                    >
                      <TimePicker
                        format="HH:mm"
                        minuteStep={5}
                        style={{ flex: 1 }}
                        placeholder="选择时间"
                        needConfirm={false}
                      />
                    </Form.Item>
                  </Space.Compact>
                </Form.Item>

                <Form.Item label="状态" name="enabled" valuePropName="checked">
                  <Switch checkedChildren="启用" unCheckedChildren="关闭" />
                </Form.Item>
                <Form.Item
                  label="单指标重试次数"
                  name="indicatorRetry"
                  tooltip="下载超时、元素等待超时、业务页丢失、导航失败时，先回到工作台再试。默认 3 次。登录失败、证书错误和第二次 HTTP 400 会停止整个任务。"
                >
                  <InputNumber min={0} max={10} precision={0} style={{ width: '100%' }} />
                </Form.Item>
              </div>

              {repeatWatch === 'weekly' && (
                <Form.Item
                  name="weekdays"
                  rules={[
                    {
                      validator: (_, val: number[]) =>
                        val && val.length > 0 ? Promise.resolve() : Promise.reject(new Error('请选择星期'))
                    }
                  ]}
                  style={{ marginBottom: 12 }}
                >
                  <Checkbox.Group
                    options={WEEKDAY_LABELS.map((label, idx) => ({
                      label,
                      // 业务习惯：周一到周日的展示顺序，但 value 仍按 dayjs 习惯（0=周日）
                      value: idx
                    })).sort((a, b) => {
                      const order = (v: number): number => (v === 0 ? 7 : v)
                      return order(a.value) - order(b.value)
                    })}
                  />
                </Form.Item>
              )}

              <div className="task-schedule-summary">
                执行计划：
                <strong>
                  {summarizeForm({
                    repeat: repeatWatch,
                    weekdays: weekdaysWatch,
                    time: timeWatch
                  })}
                </strong>
              </div>

              <TaskUploadFields active={modalOpen && step === 0} />
            </>
          )}

          <Form.Item label="备注" name="remark">
            <Input.TextArea
              rows={2}
              maxLength={200}
              showCount
              placeholder="可选：补充说明"
            />
          </Form.Item>
        </Form>
        </div>

        {step === 1 && (
          <>
            <div className="task-window-help" style={{ marginBottom: 12 }}>
              D = 运行当天，M = 运行当月。修改仅影响当前任务，不会更改指标配置；补数据时选择的日期会覆盖任务范围。
            </div>
            {selectedIndicators.length === 0 ? (
              <div className="task-window-empty">先在「基本信息」里选择采集指标，再设置各自的时间范围。</div>
            ) : (
              selectedIndicators.map((name) => {
                const workflow = workflows.find((item) => item.name === name)
                const month = workflow?.date_kind === 'month'
                const week = workflow?.date_kind === 'week'
                const fallback: [number, number] = [
                  workflow?.window_start ?? (week ? 0 : -1),
                  workflow?.window_end ?? (week ? 0 : -1)
                ]
                const span = windows[name] || fallback
                const update = (next: [number, number]): void => setWindows((prev) => ({ ...prev, [name]: next }))
                return (
                  <div key={name} className="task-window-block">
                    <div className="task-window-row">
                      <div className="task-window-label">
                        <Tag color={month ? 'cyan' : week ? 'purple' : 'blue'}>{month ? '按月' : week ? '按周' : '按日'}</Tag>
                        <span>{workflow ? workflowPath(workflow, groups) : name}</span>
                      </div>
                      {month ? (
                        <MonthWindowSlider compact value={span} onChange={update} />
                      ) : week ? (
                        <WeekWindowSlider compact value={span} onChange={update} />
                      ) : (
                        <DateWindowSlider compact value={span} onChange={update} />
                      )}
                      <span className="task-window-range">
                        {month
                          ? describeMonthWindow(...clampMonthSpan(span))
                          : week ? describeWeekWindow(...clampWeekSpan(span))
                          : describeWindow(span[0], span[1])}
                      </span>
                    </div>
                    {!month && !week && (
                      <OutputWindowList
                        indicator={name}
                        outputs={workflow?.outputs || []}
                        fallback={span}
                        value={outputWindows}
                        onChange={setOutputWindows}
                      />
                    )}
                  </div>
                )
              })
            )}
          </>
        )}

        {step === 2 && (
          <>
            {!editing?.builtinRole && (
              <div style={{ marginBottom: 12 }}>
                <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 6, color: 'var(--app-text, #1A1D21)' }}>
                  下载目录（可选）
                </div>
                <Space.Compact style={{ width: '100%' }}>
                  <Input
                    value={taskDownloadDir}
                    placeholder={downloadRoot ? `留空默认使用全局目录：${downloadRoot}` : '留空则使用设置里的全局下载目录'}
                    onChange={(e) => setTaskDownloadDir(e.target.value)}
                    allowClear
                  />
                  <Button icon={<FolderOpenOutlined />} onClick={() => { void pickTaskDownloadDir() }}>
                    选择
                  </Button>
                </Space.Compact>
              </div>
            )}
            <StoragePathModal
              embedded
              open
              root={taskDownloadDir.trim() || downloadRoot}
              structure={pathStructure}
              template={pathTemplate}
              folders={pathFolders}
              indicators={selectedIndicators}
              workflows={workflows}
              indicatorWindows={windows}
              customNames={customFilenames}
              onCustomNamesChange={setCustomFilenames}
              onChange={(nextStructure, blocked) => {
                setPathStructure(nextStructure)
                setStructureBlocked(blocked)
                setStructureSeen(true)
              }}
            />
          </>
        )}
        </div>
      </Modal>

      <CatchupModal
        key={catchupSeed}
        open={catchupOpen}
        workflows={workflows}
        groups={groups}
        defaultLogin={defaultLoginOf(isPersonal ? legacyCustomFiltered : tasks, workflows)}
        onCancel={() => setCatchupOpen(false)}
        tasks={isPersonal ? tasks.filter((t) => !(Boolean(t.builtinRole) || t.id === 'builtin_public' || t.id === 'builtin_private')) : tasks}
        onRun={(selection) => {
          const periodEntries: { kind: PeriodKind; values: string[] }[] = [
            ...Object.entries(selection.indicatorDates).map(([name, values]) => {
              const wf = workflows.find((item) => item.name === name)
              const kind: PeriodKind = wf?.date_kind === 'week' ? 'week' : 'day'
              return { kind, values }
            }),
            ...Object.values(selection.indicatorMonths).map((values) => ({
              kind: 'month' as PeriodKind,
              values
            }))
          ].filter((entry) => entry.values.length > 0)
          const same = periodEntries.length > 0 && periodEntries.every(
            (entry) => entry.kind === periodEntries[0].kind && entry.values.join() === periodEntries[0].values.join()
          )
          const title = same
            ? formatPeriodSummary(periodEntries[0].values, periodEntries[0].kind, 2)
            : `${selection.indicators.length} 个指标分别补数`
          setCatchupOpen(false)
          gateRun('开始补数', () => {
            setCatchupTitle(`补数据：${title}`)
            setCatchupRun({
              login: selection.login,
              indicators: selection.indicators,
              indicatorDates: selection.indicatorDates,
              indicatorMonths: selection.indicatorMonths,
              outputDates: selection.outputDates,
              uploadProfileId: isPersonal ? '' : (selection.uploadProfileId || ''),
              autoUpload: isPersonal ? false : Boolean(selection.autoUpload),
              downloadDir: selection.downloadDir,
              pathTemplate: selection.pathTemplate,
              pathFolders: selection.pathFolders,
              pathStructure: selection.pathStructure,
              customFilenames: selection.customFilenames,
              waitForHardware: !isPersonal
            })
            setTaskProgressOpen(false)
            setCatchupProgressOpen(true)
          })
        }}
      />

      <ProgressModal
        open={taskProgressOpen}
        indicatorLabels={Object.fromEntries(workflows.map((item) => [item.name, workflowPath(item, groups)]))}
        workflowName={taskProgressName}
        title={taskProgressTitle}
        headless={false}
        minimized={false}
        isTask={true}
        forceRerun={taskProgressForceRerun}
        onClose={() => {
          setTaskProgressOpen(false)
          setTaskProgressForceRerun(false)
          void refreshBuiltinStatus()
        }}
      />
      <ProgressModal
        open={catchupProgressOpen}
        indicatorLabels={Object.fromEntries(workflows.map((item) => [item.name, workflowPath(item, groups)]))}
        workflowName="补数据"
        title={catchupTitle}
        headless={false}
        minimized={false}
        isTask={true}
        catchup={catchupRun}
        onClose={() => {
          setCatchupProgressOpen(false)
          if (!isPersonal) void refreshBuiltinStatus()
        }}
      />
      {preflightModal}
    </div>
  )
}

interface OutputWindowListProps {
  indicator: string
  outputs: WorkflowOutput[]
  /** 指标自己的范围，导出没另配时跟随它 */
  fallback: [number, number]
  value: Record<string, [number, number]>
  onChange: React.Dispatch<React.SetStateAction<Record<string, [number, number]>>>
}

function OutputWindowList({ indicator, outputs, fallback, value, onChange }: OutputWindowListProps): JSX.Element | null {
  const prefix = `${indicator}::`
  const own = Object.keys(value).filter((key) => key.startsWith(prefix))
  const known = new Set(outputs.map((item) => item.key))
  const stale = own.filter((key) => !known.has(key.slice(prefix.length)))
  const [open, setOpen] = useState(own.length > 0)
  if (outputs.length < 2 && stale.length === 0) return null
  const remove = (key: string): void => onChange((prev) => {
    const next = { ...prev }
    delete next[key]
    return next
  })
  return (
    <OutputPanel
      title="按导出另配"
      count={own.length - stale.length}
      total={outputs.length}
      open={open}
      onToggle={() => setOpen((prev) => !prev)}
      extra={stale.length > 0 && <Tag color="red" bordered={false}>{stale.length} 项已失效</Tag>}
    >
      {outputs.map((output) => {
        const key = `${prefix}${output.key}`
        const span = value[key]
        // 跟随 = 指标里给这个导出写的范围，没写就是指标范围
        const follow: [number, number] = output.window ? [output.window[0], output.window[1]] : fallback
        return (
          <div key={key} className={`task-output-item${output.in_loop ? '' : ' is-muted'}`}>
            <OutputName output={output} duplicateHint="同一工作流里有重名导出，去工作流给这一步补上 name 才能稳定区分" />
            {output.in_loop ? (
              <>
                <Segmented
                  value={span ? 'own' : 'follow'}
                  options={[{ label: '跟随', value: 'follow' }, { label: '单独', value: 'own' }]}
                  onChange={(mode: string) => mode === 'own'
                    ? onChange((prev) => ({ ...prev, [key]: [...follow] as [number, number] }))
                    : remove(key)}
                />
                {span ? (
                  <div className="task-output-detail">
                    <div className="task-output-slider">
                      <DateWindowSlider
                        compact
                        value={span}
                        onChange={(next) => onChange((prev) => ({ ...prev, [key]: next }))}
                      />
                    </div>
                    <span className="task-window-range">{describeWindow(span[0], span[1])}</span>
                  </div>
                ) : (
                  <span className="task-output-follow">
                    {output.window ? '指标里为它配的' : '同指标'}：<strong>{describeWindow(follow[0], follow[1])}</strong>
                  </span>
                )}
              </>
            ) : (
              <>
                <span />
                <span className="task-output-follow">
                  {output.in_loop === undefined ? '后端没返回循环信息，重启后端后再配' : '不在日期循环里，跟指标跑一次'}
                </span>
              </>
            )}
          </div>
        )
      })}
      {stale.map((key) => (
        <div key={key} className="task-output-item is-muted">
          <div className="task-output-name">
            <span className="task-output-label">{key.slice(prefix.length)}</span>
            <Tag color="red" bordered={false}>已失效</Tag>
          </div>
          <Popconfirm
            title="确认删除此已失效导出项？"
            okText="删除"
            cancelText="取消"
            okButtonProps={{ danger: true }}
            onConfirm={() => remove(key)}
          >
            <Button type="link" danger style={{ justifySelf: 'start', paddingLeft: 0 }}>删除</Button>
          </Popconfirm>
          <span className="task-output-follow">
            工作流里找不到这个导出，运行时按指标范围：{describeWindow(...value[key])}
          </span>
        </div>
      ))}
    </OutputPanel>
  )
}

interface InfoLineProps {
  icon: React.ReactNode
  label: string
  value: React.ReactNode
  tooltip?: React.ReactNode
  disableTooltip?: boolean
}

function InfoLine({ icon, label, value, tooltip, disableTooltip }: InfoLineProps): JSX.Element {
  const tipContent = disableTooltip ? undefined : (tooltip ?? (typeof value === 'string' ? value : undefined))
  const textNode = (
    <span
      style={{
        color: 'var(--app-text, #1A1D21)',
        minWidth: 0,
        flex: 1,
        overflow: 'hidden',
        textOverflow: 'ellipsis',
        whiteSpace: 'nowrap',
        display: 'block'
      }}
    >
      {value}
    </span>
  )
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
      <span style={{ color: '#8A8F95', fontSize: 12, flexShrink: 0 }}>{icon}</span>
      <span style={{ color: '#8A8F95', minWidth: 64, flexShrink: 0 }}>{label}</span>
      {tipContent ? (
        <Tooltip title={tipContent} overlayStyle={{ maxWidth: 'min(80vw, 700px)' }}>
          {textNode}
        </Tooltip>
      ) : textNode}
    </div>
  )
}
