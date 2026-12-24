const desktop = typeof window === 'undefined' ? undefined : window.api
let currentBase: string | null = desktop?.getBackendBase ? null : ''
let backendError: Error | null = null
let resolveReady: (() => void) | null = null
let ready = desktop?.getBackendBase ? pendingReady() : Promise.resolve()
let statusRevision = 0

function pendingReady(): Promise<void> {
  return new Promise((resolve) => { resolveReady = resolve })
}

function unavailable(error: Error): void {
  currentBase = null
  backendError = error
  // Waiters wake to inspect the error; no eagerly rejected singleton promise.
  resolveReady?.()
  resolveReady = null
}

function rememberReadyBase(base: string | undefined): void {
  const matched = /^http:\/\/127\.0\.0\.1:([1-9]\d*)\/?$/.exec(base || '')
  if (!matched || Number(matched[1]) > 65535) {
    unavailable(new Error('后端就绪地址无效'))
    return
  }
  currentBase = matched[0].replace(/\/$/, '')
  backendError = null
  resolveReady?.()
  resolveReady = null
}

if (desktop?.getBackendBase) {
  desktop.onBackendStatus((info) => {
    statusRevision++
    if (info.status === 'ready') rememberReadyBase(info.base)
    else if (info.status === 'starting') {
      currentBase = null
      backendError = null
      if (!resolveReady) ready = pendingReady()
    } else if (['error', 'stopped', 'failed'].includes(info.status)) {
      unavailable(new Error('后端不可用，请检查后端服务状态'))
    }
  })
  const revision = statusRevision
  void desktop.getBackendBase().then((base) => {
    // IPC is fulfilled only after main verifies ready, but a later stop wins.
    if (revision === statusRevision) rememberReadyBase(base)
  }).catch((error: unknown) => {
    if (revision === statusRevision) unavailable(error instanceof Error ? error : new Error(String(error)))
  })
}

export function backendBase(): string {
  if (backendError) throw backendError
  if (currentBase === null) throw new Error('后端尚未核实就绪')
  return currentBase
}

export async function backendUrl(path: string): Promise<string> {
  await ready
  const suffix = path.startsWith('/') ? path : `/${path}`
  return `${backendBase()}${suffix}`
}

export interface RuishuFuseState {
  tripped: boolean
  tripped_at?: string
  task_name?: string
  station?: string
  indicator?: string
  url?: string
  reason?: string
  diag_zip_path?: string
  diag_filename?: string
}

export interface PinGuardEntry {
  station_key: string
  tripped_at?: string
  reason?: string
}

export interface SecurityGuardsResult {
  ruishu_fuse: RuishuFuseState | null
  pin_guards: PinGuardEntry[]
}

/** Stop controls are fire-and-forget; consume connection failures at the UI boundary. */
export function cancelBrowserRun(runId: string, reportError: (error: unknown) => void): void {
  void backendUrl('/api/browser/cancel').then((url) => fetch(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ run_id: runId })
  })).catch(reportError)
}

export interface HealthCheck {
  module: string
  message: string
  status?: string
}
export interface Health {
  overall: string
  checks: HealthCheck[]
}

export interface TaskItem {
  indicator: string
  status: string
  date: string
  started_at?: string
  finished_at?: string
  error?: string
}
export interface Task {
  id: string
  name: string
  status: 'pending' | 'running' | 'completed' | 'failed' | 'partial'
  created_at?: string
  finished_at?: string
  items?: TaskItem[]
  output_dir?: string
}

export interface WorkflowInfo {
  name: string
  label: string
  group_id?: string | null
  type: string
  needs_login: boolean
  start_from: string
  description: string
  steps_count: number
  date_kind?: 'day' | 'week' | 'month'
  window_start?: number
  window_end?: number
  has_repeat?: boolean
  output_mode?: 'export' | 'extract' | 'mixed' | ''
  output_name?: string
  outputs?: WorkflowOutput[]
}

export interface WorkflowOutput {
  key: string
  label: string
  save_as: string
  action: string
  step_index: number
  /** 步骤位置，如 s3 / s1.2 */
  position?: string
  /** 同一工作流里 name / save_as 文件名重复，需要在步骤上补 name 区分 */
  duplicate?: boolean
  /** 按日跑时落在日期循环里，可以单独配范围 / 补数日期 */
  in_loop?: boolean
  /** 指标 YAML 里给这个导出写的默认范围（导出步骤上的 start/end），没写为 null */
  window?: [number, number] | null
}

export interface DateProfileRead {
  kind: 'day' | 'week' | 'month'
  start: number
  end: number
  has_repeat: boolean
  outputs: WorkflowOutput[]
}

export interface DateProfileResult extends DateProfileRead {
  yaml_text: string
  steps: Record<string, unknown>[]
}

export interface WorkflowDetail {
  name: string
  label: string
  group_id?: string | null
  type: string
  needs_login: boolean
  start_from: string
  description: string
  steps: Record<string, unknown>[]
  yaml_text: string
}

export interface WorkflowSaveRequest {
  name: string
  yaml_text: string
  group_id?: string | null
}

export interface WorkflowGroup {
  id: string
  name: string
  parent_id: string | null
}

export interface UploadHeader {
  id: string
  name: string
  value: string
  secret: boolean
  saved: boolean
}

export interface UploadParam {
  id: string
  name: string
  value: string
  in: 'query' | 'form'
  secret: boolean
  saved: boolean
}

export type UploadNetworkMode = 'default' | 'wifi' | 'interface'

export interface UploadProfile {
  id: string
  name: string
  url: string
  remark?: string
  fileFieldName: string
  headers: UploadHeader[]
  params: UploadParam[]
  networkMode?: UploadNetworkMode
  wifiSsid: string
  wifiPassword: string
  wifiPasswordSaved: boolean
  wifiInterface: string
  bindInterface?: string
}

export interface UploadProfileTestResult {
  ok: boolean
  message: string
  attempts?: number
  alreadyConnected?: boolean
  restored?: boolean
  wifiMessage?: string
  restoreMessage?: string
  details?: string[]
}

export interface DirectoryTemplate {
  id: string
  name: string
  description?: string
  builtin?: boolean
  layout: OverviewPackLayout
  customStructure?: string
}

export interface DirectoryTemplatesResponse {
  templates: DirectoryTemplate[]
  defaultId: string
}

export interface PersonalEnvCheckItem {
  key: string
  label: string
  status: 'ok' | 'warn' | 'error'
  detail: string
  hint?: string
}

export interface PersonalEnvPreflightResult {
  ok: boolean
  canAutoRun: boolean
  hasError: boolean
  hasWarn: boolean
  siteUrl: string
  siteHost: string
  loginMode: string
  currentSsid: string
  ukeyCount: number
  certCount: number
  checks: PersonalEnvCheckItem[]
}

export interface OverviewInspectItem {
  sheet: string
  status: 'ok' | 'partial' | 'empty' | 'miss'
  detail: string
}

export interface OverviewCellCooldown {
  scope_id: string
  indicator_id: string
  period: string
  kind: string
  attempts: number
  confirmed: boolean
  cooldown_until: string
  active: boolean
  reason: string
}

export interface TaskScheduleInfo {
  task_id: string
  task_name: string
  enabled: boolean
  scheduler_armed: boolean
  channel: string
  primary_time: string
  retry_times: string[]
  maintenance_window: string
  next_run_at: string
  next_run_hhmm: string
  next_run_day_label: string
  next_run_kind: string
  next_run_label: string
  countdown_text: string
  skipped_retry_slots: string[]
}

export interface BuiltinTaskScopeSummary {
  scope_id: string
  scope_name: string
  total: number
  ok: number
  miss: number
  incomplete: number
  gaps: number
  has_t0?: boolean
  indicator_dates?: Record<string, string[]>
  indicator_months?: Record<string, string[]>
  t0_indicator_dates?: Record<string, string[]>
  t1_indicator_dates?: Record<string, string[]>
  t0_indicator_months?: Record<string, string[]>
  t1_indicator_months?: Record<string, string[]>
}

export interface BuiltinTaskStatusItem {
  task_id: string
  role: string
  retention_days: number
  start_date: string
  end_date: string
  total_cells: number
  ok_cells: number
  missing_cells: number
  incomplete_cells: number
  no_data_cells?: number
  cooldown_skipped?: number
  total_gaps: number
  t0_gaps?: number
  t1_gaps?: number
  t1_selected?: number
  t1_deferred?: number
  hot_days?: number
  max_historical_days?: number
  max_run_minutes?: number
  date_order?: string
  fill_rate_pct: number
  indicators_with_gaps: string[]
  indicator_dates?: Record<string, string[]>
  indicator_months?: Record<string, string[]>
  t0_indicator_dates?: Record<string, string[]>
  t1_indicator_dates?: Record<string, string[]>
  t0_indicator_months?: Record<string, string[]>
  t1_indicator_months?: Record<string, string[]>
  needed_station_ids: string[]
  scopes?: BuiltinTaskScopeSummary[]
  schedule?: TaskScheduleInfo
}

export interface BuiltinTaskStatusResponse {
  items: Record<string, BuiltinTaskStatusItem>
  schedules?: Record<string, TaskScheduleInfo>
  scheduler_armed?: boolean
  channel?: string
  next_overall?: TaskScheduleInfo | null
}

export interface OverviewCell {
  status: 'ok' | 'partial' | 'empty' | 'miss' | 'future' | 'no_data'
  size?: number
  mtime?: string
  hash?: string
  prev_hash?: string
  updated_today?: boolean
  file_name?: string
  file_path?: string
  files?: string[]
  output_count?: number
  matched_output_count?: number
  summary?: string
  inspect?: OverviewInspectItem[]
  cooldown?: OverviewCellCooldown
}

export type OverviewPackLayout =
  | 'original'
  | 'station_indicator'
  | 'station_indicator_month'
  | 'station_date'
  | 'date_station'
  | 'indicator_station'
  | 'flat'
  | 'custom_structure'

export interface OverviewPackItemPayload {
  owner: string
  indicator: string
  indicator_id?: string
  date: string
  file_path: string
  files?: string[]
}

export interface OverviewPackPreviewNode {
  name: string
  path: string
  kind: 'dir' | 'file'
  file_count?: number
  size?: number
  children?: OverviewPackPreviewNode[]
}

export interface OverviewPackPreviewResult {
  ok: boolean
  error: string
  layout: string
  total_files: number
  total_size: number
  missing_count: number
  tree: OverviewPackPreviewNode[]
  sample_paths: string[]
}

export interface RuntimeOpsConfig {
  gapHotDays: number
  gapMaxHistoricalDays: number
  gapMaxRunMinutes: number
  gapDateOrder: 'desc' | 'asc'
  autoUploadSkipHistorical: boolean
  autoUploadRecentDays: number
  maintenanceWindowEnabled: boolean
  maintenanceWindowStart: string
  maintenanceWindowEnd: string
  maintenanceLeadMinutes: number
  gapNoDataRecentCooldownHours: number
  gapNoDataConfirmAgeDays: number
  gapNoDataConfirmAttempts: number
  gapEmptyFileConfirmAttempts: number
  hardwareMode: 'auto' | 'real' | 'virtual'
  browserAuthPolicy: 'reuse_only' | 'manual' | 'auto_login'
  scheduledLeaseTimeoutMinutes: number
  auth401MaxRelogin: number
  indicatorFileAliases: string
}

export interface MaintenanceWindowStatus {
  enabled: boolean
  in_window: boolean
  near_window: boolean
  blocked: boolean
  window: string
  minutes_until_start: number | null
  reason: string
}

export interface OpsConfigResponse {
  config: RuntimeOpsConfig
  defaults: RuntimeOpsConfig
  maintenance_status: MaintenanceWindowStatus
  cache_count: number
  cooldown_count: number
  confirmed_no_data_count: number
  hot_reload: boolean
}

export interface GapCooldownItem {
  scope_id: string
  indicator_id: string
  period: string
  kind: string
  attempts: number
  last_seen_at: string
  cooldown_until: string
  confirmed: boolean
  reason: string
}

export interface StockScanResult {
  download_dir: string
  scan_days: number
  total_files: number
  matched_ok_count: number
  matched_bad_count: number
  unmatched_count: number
  matched_bad_sample: Array<{
    scope: string
    indicator: string
    period: string
    status: string
    summary: string
    file_name: string
    file_path: string
  }>
  unmatched_sample: Array<{
    file_name: string
    rel_path: string
    date: string
    size: number
    reason: string
  }>
}

export interface OverviewRow {
  id: string
  name: string
  lag: number
  date_kind?: string
  has_completeness_rule?: boolean
  cells: Record<string, OverviewCell>
}

export type SheetCheckMode = 'required' | 'optional' | 'ignore'
export type ExcelSheetLayout = 'auto' | 'table_cols' | 'time_matrix_rows' | 'kv_blocks' | 'single_col'
export type SheetMetricMode = 'exclude' | 'require_only'

export interface CompletenessSheetRule {
  pattern: string
  mode: SheetCheckMode
  layout: ExcelSheetLayout
  metric_mode: SheetMetricMode
  required_metrics: string[]
  ignore_metrics: string[]
  allow_zero_metrics: string[]
  allow_zero_default: boolean | null
}

export interface CompletenessRule {
  version: number
  default_sheet_mode: SheetCheckMode
  sheets: CompletenessSheetRule[]
}

export interface CompletenessMetricInspect {
  key: string
  group: string
  non_empty: number
  non_zero: number
  sample: string
  raw_state: 'ok' | 'zero' | 'empty' | 'missing'
  policy: 'check' | 'allow_zero' | 'ignore'
  passed: boolean
}

export interface CompletenessSheetInspect {
  name: string
  normalized_name: string
  matched_pattern: string
  mode: SheetCheckMode
  auto_layout: ExcelSheetLayout
  layout: ExcelSheetLayout
  configured_layout: ExcelSheetLayout
  allow_zero_default: boolean
  metric_mode: SheetMetricMode
  data_rows: number
  truncated: boolean
  status: 'ok' | 'partial' | 'empty' | 'ignored'
  detail: string
  metrics: CompletenessMetricInspect[]
  meta?: Record<string, unknown>
}

export interface CompletenessInspectResponse {
  ok: boolean
  status: 'ok' | 'partial' | 'empty'
  summary: string
  file_name: string
  file_path: string
  total_sheets: number
  active_sheets: number
  ignored_sheets: number
  optional_empty_sheets: number
  empty_sheets: number
  partial_sheets: number
  rule: CompletenessRule
  sheets_detail: CompletenessSheetInspect[]
}

export interface OverviewScope {
  id: string
  name: string
  kind: 'public' | 'private'
  ssid?: string
  slot?: number
  retention_days?: number
}

export interface OverviewMatrixResult {
  today: string
  start: string
  end: string
  dates: string[]
  months?: string[]
  has_real_config: boolean
  download_dir: string
  scopes: OverviewScope[]
  data: Record<string, { rows: OverviewRow[] }>
}

export interface OverviewPreviewSheet {
  name: string
  status: 'ok' | 'partial' | 'empty'
  rows: number
  empty_cols: string[]
}

export interface OverviewPreviewResult {
  ok: boolean
  kind: 'table' | 'binary' | 'missing' | 'unsupported'
  file_name?: string
  active_sheet?: string
  sheets: OverviewPreviewSheet[]
  headers: string[]
  rows: string[][]
  empty_col_indices?: number[]
  total_rows?: number
  truncated?: boolean
  note?: string
  error?: string
}

export interface ExecutionLogItem {
  exec_id: string
  name: string
  type: 'workflow' | 'scheduled_auto' | 'scheduled_manual' | 'catchup' | 'data_upload'
  target_id: string
  status: 'running' | 'success' | 'failed'
  reason: string
  created_at: string
  updated_at: string
}

export interface ExecutionLogDetail extends ExecutionLogItem {
  detail_log: string
}

export interface ExecutionLogListResponse {
  items: ExecutionLogItem[]
  total: number
  page: number
  page_size: number
}

export interface WorkshopExport {
  export_id: string
  name: string
  filename: string
  path: string
  size: number
  modified_at: string
  status: 'pending' | 'submitted' | 'changed' | 'failed'
  submitted_at?: string
  file_hash?: string
}

export interface RouteRule {
  id?: number
  domain_pattern: string
  interface_name: string
  expected_ssid?: string
  enabled: boolean
}

export interface RouteApplyResult {
  status: string
  applied: number
  details: string[]
  message?: string
  results?: {
    domain: string
    interface_name: string
    status: string
    expected_ssid?: string
    current_ssid?: string
    resolved_ips: string[]
    stale_ips: string[]
    gateway?: string
    private_ok: boolean
    public_ok: boolean
    routes_ok: boolean
    error?: string
  }[]
}

export interface WifiTestResult {
  ok: boolean
  message: string
  details?: string[]
}

export interface WifiNetwork {
  ssid: string
  signal?: string
  security?: string
  current?: boolean
}

export interface WifiNetworksResult {
  networks: WifiNetwork[]
  current_ssid?: string
  error?: string
}

export interface CurrentWifiResult {
  ssid: string
  public_ssid?: string
  connected?: boolean
  privacy_redacted?: boolean
  ip?: string
  interface?: string
  error?: string
}

export interface UsbDeviceOption {
  id: string
  name: string
  label: string
  vid?: string
  pid?: string
  ukeyCandidate?: boolean
  serial?: string
}

export interface SerialPortOption {
  device: string
  description?: string
  hwid?: string
}

export interface UkeyCertificate {
  subject: string
  issuer: string
  notAfter: string
  thumbprint: string
  organization: string
}

export interface UkeyReport {
  summary: string
  distinguishable: boolean
  error?: string
  devices: UsbDeviceOption[]
  ukeys: UsbDeviceOption[]
  certificates: UkeyCertificate[]
}

export interface StationPickResult {
  ok: boolean
  cancelled?: boolean
  demo?: boolean
  message?: string
  station?: { id: string; name: string; wifiSsid: string }
}

export interface WorkbenchStatusResult {
  ok: boolean
  enabled: boolean
  data: {
    version?: string
    time?: string
    busVolts?: number
    busy?: boolean
    transport?: string
    slots?: Array<{
      id: number
      name: string
      ssid: string
      ssidVerified?: boolean
      present: boolean
      wifiOnline: boolean
      rssi?: number
      batteryPct?: number
      charging?: boolean
      chargeMa?: number
      lastEvent?: string
    }>
  } | null
  error?: string
}

export interface WorkbenchWakeResult {
  ok: boolean
  status: string
  ssid: string
  slot_id: number
  rssi: number
  job_id: number
  message: string
  transport?: string
}

export interface DeliveryTestResult {
  ok: boolean
  dry_run?: boolean
  sent?: boolean
  task_id?: string
  errors?: string[]
  warnings?: string[]
  actions?: string[]
  file_delivery?: string
  file?: string
  requires_remote_upload?: boolean
  remote_fallback_available?: boolean
  remote_upload_verify_url?: boolean
  force_remote_link?: boolean
  require_remote_url?: boolean
  download_remote?: boolean
  temporary_overrides?: Record<string, string>
  verification?: DeliveryVerifyResult
  outbox?: {
    task_id?: string
    status?: string
    attempts?: number
    zip_path?: string
    zip_size?: number
    zip_sha256?: string
    remote_url?: string
    file_sent?: boolean
    delivery_note?: string
    last_error?: string
    delivered_at?: string
    updated_at?: string
    forwarding?: DeliveryForwardingSummary
  }
}

export interface DeliveryForwardingSummary {
  ready?: boolean
  method?: string
  can_forward_link?: boolean
  remote_url?: string
  file_sent?: boolean
  zip_size?: number
  zip_sha256?: string
  instruction?: string
}

export interface DeliveryOutboxItem {
  id: number
  task_id: string
  task_dir: string
  zip_path: string
  status: string
  attempts: number
  zip_size?: number
  zip_sha256?: string
  remote_url?: string
  file_sent?: number
  delivery_note?: string
  last_error: string
  created_at: string
  updated_at: string
  delivered_at: string
  summary?: Record<string, unknown>
  forwarding?: DeliveryForwardingSummary
}

export interface DeliveryOutboxSummary {
  pending: number
  sending: number
  sent: number
  failed: number
  total: number
}

export interface DeliveryRetryResult {
  ok: boolean
  retried: number
  sent: number
  failed: number
  skipped: number
  blocked: number
  requeued_failed?: number
  errors?: string[]
}

export interface DeliveryVerifyResult {
  ok: boolean
  source?: string
  receipt?: {
    task_id?: string
    status?: string
    zip_path?: string
    zip_size?: number
    zip_sha256?: string
    remote_url?: string
    file_sent?: boolean
    delivery_note?: string
    last_error?: string
    forwarding?: DeliveryForwardingSummary
  }
  checks?: {
    name: string
    ok: boolean
    value?: string
    expected?: string | number
    actual?: string | number
    message?: string
    skipped?: boolean
  }[]
  errors?: string[]
}

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  await ready
  const res = await fetch(`${backendBase()}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init
  })
  if (!res.ok) {
    const error = await res.json().catch(() => ({})) as { detail?: string }
    throw new Error(error.detail || `HTTP ${res.status}`)
  }
  return (await res.json()) as T
}

export const api = {
  health: () => req<Health>('/api/health'),
  listTaskRuns: (limit = 20) => req<{ tasks: Task[] }>(`/api/tasks?limit=${limit}`),
  getTask: (id: string) => req<Task>(`/api/tasks/${id}`),
  startCrawl: (body: { target_date?: string; task_name?: string; indicators?: string[]; data_dir?: string }) =>
    req<{ status?: string; task_id?: string; id?: string }>('/api/crawl/start', {
      method: 'POST',
      body: JSON.stringify(body)
    }),

  // ---- 工作流（指标配置） ----
  listWorkflows: () => req<WorkflowInfo[]>('/api/workflows'),
  listWorkflowGroups: () => req<WorkflowGroup[]>('/api/workflow-groups'),
  createWorkflowGroup: (body: { name: string; parent_id: string | null }) => req<WorkflowGroup>('/api/workflow-groups', { method: 'POST', body: JSON.stringify(body) }),
  updateWorkflowGroup: (id: string, body: { name: string; parent_id: string | null }) => req<{ status: string }>(`/api/workflow-groups/${encodeURIComponent(id)}`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteWorkflowGroup: (id: string) => req<{ status: string }>(`/api/workflow-groups/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  updateWorkflowMeta: (id: string, body: { label: string; group_id: string | null }) => req<{ status: string }>(`/api/workflows/${encodeURIComponent(id)}/meta`, { method: 'PATCH', body: JSON.stringify(body) }),
  getWorkflow: (name: string) => req<WorkflowDetail>(`/api/workflows/${encodeURIComponent(name)}`),
  applyDateProfile: (body: {
    yaml_text: string
    date_kind: 'day' | 'week' | 'month'
    start: number
    end: number
    /** 导出 key → [start, end]；null = 跟随指标。不传不动导出上的范围 */
    output_windows?: Record<string, [number, number] | null>
  }) =>
    req<DateProfileResult>('/api/workflows/date-profile', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  readDateProfile: (yamlText: string) =>
    req<DateProfileRead>('/api/workflows/date-profile/read', {
      method: 'POST',
      body: JSON.stringify({ yaml_text: yamlText })
    }),
  saveWorkflow: (name: string, body: WorkflowSaveRequest) =>
    req<{ status: string }>(`/api/workflows/${encodeURIComponent(name)}`, {
      method: 'PUT',
      body: JSON.stringify(body)
    }),
  deleteWorkflow: (name: string) =>
    req<{ status: string }>(`/api/workflows/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  runWorkflow: (name: string) =>
    req<{ status: string; error?: string }>(`/api/workflows/${encodeURIComponent(name)}/run`, { method: 'POST' }),
  recordWorkflow: (name: string, siteUrl?: string) => {
    const params = new URLSearchParams()
    if (siteUrl) params.set('site_url', siteUrl)
    const qs = params.toString()
    return req<{ status: string; steps_count?: number; yaml_text?: string; message?: string; hint?: string; stderr?: string }>(
      `/api/workflows/${encodeURIComponent(name)}/record${qs ? '?' + qs : ''}`, { method: 'POST' }
    )
  },
  exportAllWorkflows: () => backendUrl('/api/workflows/export-all'),
  importWorkflows: (files: { name: string; yaml_text: string }[]) =>
    req<{ status: string; imported: string[]; errors: string[] }>('/api/workflows/import', {
      method: 'POST',
      body: JSON.stringify({ files })
    }),
  importWorkflowArchive: (data: string) => req<{ status: string; imported: string[]; errors: string[] }>('/api/workflows/import-archive', { method: 'POST', body: JSON.stringify({ data }) }),

  // ---- 任务 ----
  listTaskFiles: () => req<{ name: string; label: string; indicators: string[] }[]>('/api/tasks/list'),
  saveTask: (name: string, body: Record<string, unknown>) =>
    req<{ status: string }>(`/api/tasks/${encodeURIComponent(name)}`, {
      method: 'PUT',
      body: JSON.stringify(body)
    }),
  deleteTask: (name: string) =>
    req<{ status: string }>(`/api/tasks/${encodeURIComponent(name)}`, { method: 'DELETE' }),
  runTaskStream: async (name: string, params: Record<string, string>) => {
    const url = await backendUrl(`/api/tasks/${encodeURIComponent(name)}/run/stream`)
    return fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(params)
    })
  },

  // ---- 任务配置（SQLite 存储，替代 localStorage） ----
  listTaskConfigs: () => req<Record<string, unknown>[]>('/api/task-configs'),
  getBuiltinTaskStatus: () =>
    req<BuiltinTaskStatusResponse>('/api/task-configs/builtin-status'),
  saveTaskConfig: (id: string, body: Record<string, unknown>) =>
    req<{ status: string }>(`/api/task-configs/${encodeURIComponent(id)}`, {
      method: 'PUT',
      body: JSON.stringify(body)
    }),
  deleteTaskConfig: (id: string) =>
    req<{ status: string }>(`/api/task-configs/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  previewTaskPath: (body: { template: string; root?: string; exec_date?: string; ssid?: string }) =>
    req<{ path: string; relative: string; segments: string[]; error: string }>(
      '/api/task-configs/preview-path',
      {
        method: 'POST',
        body: JSON.stringify(body)
      }
    ),
  previewTaskStructure: (body: {
    structure: string
    indicators: string[]
    root?: string
    exec_date?: string
    ssid?: string
  }) =>
    req<{
      error: string
      base: string
      assignments: {
        indicator: string
        output_key: string
        output_label: string
        folder: string
        path: string
      }[]
      unassigned: { indicator: string; output_key: string; label: string }[]
      invalid?: string[]
      /** 同名 save_as 落到同一目录的 指标::输出key；放在不同文件夹不算 */
      conflicts?: string[]
    }>('/api/task-configs/preview-structure', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  exportAllTaskConfigs: () => backendUrl('/api/task-configs/export-all'),
  importTaskConfigs: (files: Record<string, unknown>[]) =>
    req<{ status: string; imported: string[]; errors: string[] }>('/api/task-configs/import', {
      method: 'POST',
      body: JSON.stringify({ files })
    }),

  // ---- 告警 ----
  testAlert: (channel?: string, recipient?: string) => {
    const payload: Record<string, string> = {}
    if (channel) payload.channel = channel
    if (recipient) payload.recipient = recipient
    return req<{ sent: boolean; error?: string }>('/api/alert/test', {
      method: 'POST',
      body: JSON.stringify(payload)
    })
  },

  // ---- 日志 ----
  recentLogs: (lines = 100) => req<{ lines: string[]; total: number; error?: string }>(`/api/logs/recent?lines=${lines}`),
  logPath: () => req<{ path: string }>('/api/logs/path'),

  // ---- 执行日志 ----
  listExecutionLogs: (page = 1, pageSize = 20, type?: string, status?: string, startTime?: string, endTime?: string) => {
    const params = new URLSearchParams({ page: String(page), page_size: String(pageSize) })
    if (type) params.set('type', type)
    if (status) params.set('status', status)
    if (startTime) params.set('start_time', startTime)
    if (endTime) params.set('end_time', endTime)
    return req<ExecutionLogListResponse>(`/api/execution-logs?${params.toString()}`)
  },
  getExecutionLog: (execId: string) => req<ExecutionLogDetail>(`/api/execution-logs/${encodeURIComponent(execId)}`),
  deleteExecutionLog: (execId: string) =>
    req<{ status: string }>(`/api/execution-logs/${encodeURIComponent(execId)}`, { method: 'DELETE' }),
  deleteExecutionLogs: (execIds: string[]) =>
    req<{ status: string; deleted: number }>('/api/execution-logs/batch-delete', {
      method: 'POST',
      body: JSON.stringify({ exec_ids: execIds })
    }),
  downloadExecutionLog: (execId: string, downloadDir: string) =>
    req<{ status: string; path: string; filename: string; message?: string }>(`/api/execution-logs/${encodeURIComponent(execId)}/download`, {
      method: 'POST',
      body: JSON.stringify({ download_dir: downloadDir })
    }),

  // ---- 应用设置 ----
  getSettings: () => req<{ settings: Record<string, string> }>('/api/settings'),
  saveSettings: (settings: Record<string, string>) =>
    req<{ status: string; settings?: Record<string, string> }>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify({ settings })
    }),
  testDelivery: (body: {
    filePath?: string
    send?: boolean
    sampleZip?: boolean
    verify?: boolean
    noRemote?: boolean
    forceRemoteLink?: boolean
    requireRemoteUrl?: boolean
    downloadRemote?: boolean
    maxRemoteMb?: number
  }) =>
    req<DeliveryTestResult>('/api/delivery/test', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  listDeliveryOutbox: (status = 'pending', limit = 5) => {
    const params = new URLSearchParams({ status, limit: String(limit) })
    return req<{ items: DeliveryOutboxItem[]; summary: DeliveryOutboxSummary }>(`/api/delivery/outbox?${params.toString()}`)
  },
  retryDelivery: (limit = 20, includeFailed = false) =>
    req<DeliveryRetryResult>('/api/delivery/retry', {
      method: 'POST',
      body: JSON.stringify({ limit, includeFailed })
    }),
  verifyDelivery: (body: {
    taskId?: string
    receiptPath?: string
    noRemote?: boolean
    downloadRemote?: boolean
    maxRemoteMb?: number
  }) =>
    req<DeliveryVerifyResult>('/api/delivery/verify', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  cleanupDeliveryOutbox: (status = 'sent', limit = 200) =>
    req<{ deleted: number }>('/api/delivery/outbox/cleanup', {
      method: 'POST',
      body: JSON.stringify({ status, limit })
    }),
  requeueDeliveryOutbox: (status = 'failed', limit = 200) =>
    req<{ requeued: number }>('/api/delivery/outbox/requeue', {
      method: 'POST',
      body: JSON.stringify({ status, limit })
    }),

  // ---- 录制工坊 ----
  listWorkshopExports: (downloadDir?: string) => {
    const params = new URLSearchParams()
    if (downloadDir) params.set('download_dir', downloadDir)
    const qs = params.toString()
    return req<WorkshopExport[]>(`/api/record-workshop/exports${qs ? '?' + qs : ''}`)
  },
  buildWorkshop: (body: { name: string; url?: string; description?: string; download_dir: string }) =>
    req<{ status: string; export_dir: string; exported: string[]; message: string }>(
      '/api/record-workshop/build',
      { method: 'POST', body: JSON.stringify(body) }
    ),
  submitWorkshopExport: (body: { path: string; download_dir: string }) =>
    req<{ status: string; export_id: string; uploaded?: boolean; local_only?: boolean; message: string; already?: boolean }>(
      '/api/record-workshop/submit',
      { method: 'POST', body: JSON.stringify(body) }
    ),
  deleteWorkshopExport: (body: { path: string; download_dir: string }) =>
    req<{ status: string; export_id: string; message: string }>(
      '/api/record-workshop/delete',
      { method: 'POST', body: JSON.stringify(body) }
    ),

  // ---- 网络路由与硬件适配 ----
  getHardwareMode: () =>
    req<{ mode: 'real' | 'virtual'; reason: string; configured_mode: 'auto' | 'real' | 'virtual'; site_url: string }>(
      '/api/hardware/mode'
    ),
  hardwareSelfTest: () =>
    req<{ mode: 'real' | 'virtual'; ok: boolean; checks: Array<{ component: string; ok: boolean; summary: string; detail?: string }> }>(
      '/api/hardware/self-test',
      { method: 'POST' }
    ),
  listInterfaces: () => req<{ interfaces: { name: string; desc: string; status: string; index: number }[]; error?: string }>('/api/network/interfaces'),
  checkPreflight: (taskId = '') => {
    const qs = taskId ? `?task_id=${encodeURIComponent(taskId)}` : ''
    return req<{
      ok: boolean
      standalone_mode: boolean
      hardware_mode?: 'real' | 'virtual'
      hardware_mode_reason?: string
      current_wifi: string
      ukey_count: number
      available_cert_count: number
      issues: Array<{ kind: 'wifi' | 'ukey'; level: string; title: string; detail: string }>
    }>(`/api/preflight/check${qs}`)
  },
  listRouteRules: () => req<{ rules: RouteRule[] }>('/api/network/route-rules'),
  saveRouteRules: (rules: RouteRule[]) =>
    req<{ status: string }>('/api/network/route-rules', {
      method: 'PUT',
      body: JSON.stringify({ rules })
    }),
  testWifiConnection: () =>
    req<WifiTestResult>('/api/network/wifi/test', { method: 'POST' }),
  testWifiSwitch: (stationIds?: string[]) =>
    req<{
      ok: boolean
      mode: string
      passed: number
      total: number
      message: string
      results: Array<{
        id: string
        name: string
        ssid: string
        ok: boolean
        woke_by_workbench: boolean
        ip_info: string
        elapsed_ms: number
        message: string
      }>
      public_wifi?: { ok: boolean; message: string }
    }>('/api/network/wifi/switch-test', {
      method: 'POST',
      body: JSON.stringify(stationIds?.length ? { station_ids: stationIds } : {})
    }),
  listUsbDevices: () =>
    req<{ devices: UsbDeviceOption[]; error?: string }>('/api/stations/usb-devices'),
  ukeyReport: () => req<UkeyReport>('/api/stations/ukey-report'),
  downloadUkeyReport: (downloadDir: string) =>
    req<{ status: string; path: string; filename: string; warning?: string; message?: string }>('/api/stations/ukey-report/download', {
      method: 'POST',
      body: JSON.stringify({ download_dir: downloadDir })
    }),
  downloadDiagnostics: (downloadDir = '', appVersion = '') =>
    req<{ status: string; path: string; filename: string }>('/api/diagnostics/bundle', {
      method: 'POST',
      body: JSON.stringify({ download_dir: downloadDir, app_version: appVersion })
    }),
  getSecurityGuards: () => req<SecurityGuardsResult>('/api/security/guards'),
  clearRuishuGuard: (resetCookies = false) =>
    req<{ status: string; reset?: Record<string, unknown> | null }>('/api/security/ruishu-guard/clear', {
      method: 'POST',
      body: JSON.stringify({ reset_cookies: resetCookies })
    }),
  clearPinGuard: (stationKey = '') =>
    req<{ status: string; station_key: string }>('/api/security/pin-guard/clear', {
      method: 'POST',
      body: JSON.stringify({ station_key: stationKey })
    }),
  pickStation: (body: {
    choice?: string
    forceWindow?: boolean
    useSupplied?: boolean
    stations?: { id: string; name: string; wifiSsid: string }[]
  } = {}) =>
    req<StationPickResult>('/api/stations/pick', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  currentWifi: () => req<CurrentWifiResult>('/api/network/wifi/current'),
  listWifiNetworks: (interfaceName = '', options?: { realOnly?: boolean; forceScan?: boolean }) => {
    const params = new URLSearchParams()
    if (interfaceName.trim()) params.set('interface_name', interfaceName.trim())
    if (options?.realOnly) params.set('real_only', 'true')
    if (options?.forceScan) params.set('force_scan', 'true')
    const qs = params.toString()
    return req<WifiNetworksResult>(`/api/network/wifi/networks${qs ? `?${qs}` : ''}`)
  },
  listSerialPorts: () => req<{ ports: SerialPortOption[]; error?: string }>('/api/network/serial-ports'),
  applyRouteRules: () =>
    req<RouteApplyResult>('/api/network/route-rules/apply', { method: 'POST' }),

  // ---- WifiRack 移动工作台联动 ----
  getWorkbenchStatus: () => req<WorkbenchStatusResult>('/api/workbench/status'),
  wakeWorkbench: (body: {
    ssid?: string
    station_id?: string
    name?: string
    slot?: number
    allow_cold_boot?: boolean
    wait?: boolean
  }) =>
    req<WorkbenchWakeResult>('/api/workbench/wake', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  wakeAllWorkbench: () =>
    req<{ ok: boolean; data: unknown; error?: string }>('/api/workbench/wake-all', { method: 'POST' }),
  discoverWorkbenchSlots: (wait = false) =>
    req<{ ok: boolean; data: unknown; error?: string }>(`/api/workbench/discover?wait=${wait ? 'true' : 'false'}`, {
      method: 'POST'
    }),
  syncWorkbenchProfiles: () =>
    req<{ ok: boolean; count: number; data: unknown; error?: string }>('/api/workbench/sync-profiles', {
      method: 'POST'
    }),

  // ---- 数据总览热力矩阵与框选打包 ----
  getOverviewMatrix: (start?: string, end?: string, monthStart?: string, monthEnd?: string) => {
    const params = new URLSearchParams()
    if (start) params.set('start', start)
    if (end) params.set('end', end)
    if (monthStart) params.set('month_start', monthStart)
    if (monthEnd) params.set('month_end', monthEnd)
    const qs = params.toString()
    return req<OverviewMatrixResult>(`/api/overview/matrix${qs ? `?${qs}` : ''}`)
  },
  previewOverviewFile: (path: string, sheet?: string, limit = 80) => {
    const params = new URLSearchParams({ path, limit: String(limit) })
    if (sheet) params.set('sheet', sheet)
    return req<OverviewPreviewResult>(`/api/overview/preview?${params.toString()}`)
  },
  previewOverviewPack: (body: {
    items: OverviewPackItemPayload[]
    layout: OverviewPackLayout
    custom_structure?: string
  }) =>
    req<OverviewPackPreviewResult>('/api/overview/pack/preview', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  packOverviewFiles: (body: {
    items: OverviewPackItemPayload[]
    target_path: string
    mode?: 'zip' | 'folder'
    layout?: OverviewPackLayout
    filename?: string
    custom_structure?: string
  }) =>
    req<{ ok: boolean; count: number; missing: string[]; output: string; error?: string }>('/api/overview/pack', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  uploadOverviewSelected: (body: { paths: string[]; profile_id?: string }) =>
    req<{ ok: boolean; message: string; profile_name: string; uploaded_count: number }>('/api/overview/upload-selected', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  runOverviewStockScan: (days = 90) =>
    req<StockScanResult>('/api/overview/stock-scan', {
      method: 'POST',
      body: JSON.stringify({ days })
    }),
  listOverviewCooldowns: () =>
    req<{ items: GapCooldownItem[]; total: number }>('/api/overview/cooldowns'),
  clearOverviewCooldowns: (item?: { scope_id: string; indicator_id: string; period: string }) => {
    const params = new URLSearchParams()
    if (item) {
      params.set('scope_id', item.scope_id)
      params.set('indicator_id', item.indicator_id)
      params.set('period', item.period)
    }
    const qs = params.toString()
    return req<{ status: string; removed: number }>(`/api/overview/cooldowns${qs ? `?${qs}` : ''}`, {
      method: 'DELETE'
    })
  },
  clearOverviewCache: () =>
    req<{ status: string; removed: number }>('/api/overview/cache/clear', { method: 'POST' }),

  // ---- Excel 完整度体检规则（仅针对 .xlsx） ----
  listCompletenessRules: () =>
    req<{ rules: Record<string, CompletenessRule> }>('/api/completeness-rules'),
  getCompletenessRule: (indicator: string, label?: string) => {
    const qs = label ? `?label=${encodeURIComponent(label)}` : ''
    return req<{
      indicator: string
      rule: CompletenessRule
      is_default: boolean
      latest_sample: string
    }>(`/api/completeness-rules/${encodeURIComponent(indicator)}${qs}`)
  },
  saveCompletenessRule: (indicator: string, rule: CompletenessRule) =>
    req<{
      status: string
      indicator: string
      rule: CompletenessRule
      is_default: boolean
    }>(`/api/completeness-rules/${encodeURIComponent(indicator)}`, {
      method: 'PUT',
      body: JSON.stringify({ rule })
    }),
  inspectCompletenessSample: (body: {
    file_path?: string
    indicator?: string
    label?: string
    rule?: CompletenessRule
  }) =>
    req<CompletenessInspectResponse>('/api/completeness-rules/inspect', {
      method: 'POST',
      body: JSON.stringify(body)
    }),

  // ---- 高级与运维热配置 ----
  getOpsConfig: () => req<OpsConfigResponse>('/api/ops/config'),
  updateOpsConfig: (config: Partial<RuntimeOpsConfig>) =>
    req<{
      status: string
      config: RuntimeOpsConfig
      maintenance_status: MaintenanceWindowStatus
      restart_required: boolean
      updated_keys: string[]
    }>('/api/ops/config', {
      method: 'PUT',
      body: JSON.stringify({ config })
    }).then((res) => {
      settingsStore.reset()
      return res
    }),
  resetOpsConfig: () =>
    req<{
      status: string
      config: RuntimeOpsConfig
      maintenance_status: MaintenanceWindowStatus
      restart_required: boolean
    }>('/api/ops/config/reset', { method: 'POST' }).then((res) => {
      settingsStore.reset()
      return res
    }),

  // ---- 数据管理 ----
  exportAllData: () => req<Record<string, unknown>>('/api/data/export'),
  importAllData: (data: Record<string, unknown>) =>
    req<{ status: string; imported: string[]; errors: string[]; warnings: string[] }>('/api/data/import', {
      method: 'POST',
      body: JSON.stringify(data)
    }).then((result) => {
      settingsStore.reset()
      return result
    }),
  factoryReset: () =>
    req<{ status: string; cleared: string[]; message: string }>('/api/data/reset', { method: 'POST' }),

  // ---- 文件上传 ----
  uploadFile: (body: { localPath: string; relativePath?: string }) =>
    req<{ status: string; message: string; remote?: unknown }>('/api/files/upload', {
      method: 'POST',
      body: JSON.stringify(body)
    }),

  listUploadProfiles: () => req<{ profiles: UploadProfile[] }>('/api/upload-profiles'),
  saveUploadProfiles: (profiles: UploadProfile[]) =>
    req<{ status: string; profiles: UploadProfile[] }>('/api/upload-profiles', {
      method: 'PUT',
      body: JSON.stringify({ profiles })
    }),
  testUploadProfile: (body: { profileId?: string; profile?: Partial<UploadProfile> }) =>
    req<UploadProfileTestResult>('/api/upload-profiles/test-upload', {
      method: 'POST',
      body: JSON.stringify(body)
    }),
  testUploadWifi: (body: { profileId?: string; profile?: Partial<UploadProfile> }) =>
    req<UploadProfileTestResult>('/api/upload-profiles/test-wifi', {
      method: 'POST',
      body: JSON.stringify(body)
    }),

  // ---- 全局目录结构模板库 & 个人单机环境快检 ----
  listDirectoryTemplates: () => req<DirectoryTemplatesResponse>('/api/directory-templates'),
  saveDirectoryTemplates: (templates: DirectoryTemplate[], defaultId?: string) =>
    req<{ status: string } & DirectoryTemplatesResponse>('/api/directory-templates', {
      method: 'PUT',
      body: JSON.stringify({ templates, defaultId })
    }),
  checkPersonalEnv: () => req<PersonalEnvPreflightResult>('/api/preflight/personal-env')
}

// ── 设置缓存（内存，启动时从 SQLite 加载一次） ──

let _settingsCache: Record<string, string> | null = null
let _settingsPromise: Promise<Record<string, string>> | null = null
let _settingsGeneration = 0

function maskStationProfiles(raw: string): string {
  try {
    const rows = JSON.parse(raw) as Array<Record<string, unknown>>
    if (!Array.isArray(rows)) return raw
    for (const row of rows) {
      if (row.wifiPassword) row.wifiPassword = '******'
      if (row.certPassword) row.certPassword = '******'
    }
    return JSON.stringify(rows)
  } catch {
    return raw
  }
}

export const settingsStore = {
  /** 是否已经从服务端成功加载过。失败时为 false，不能拿默认值冒充。 */
  ready(): boolean {
    return _settingsCache !== null
  },

  /** 加载设置（幂等，首次调 API，后续走缓存）。失败会抛出，不把空对象当成成功。 */
  async load(): Promise<Record<string, string>> {
    if (_settingsCache) return _settingsCache
    if (!_settingsPromise) {
      const generation = _settingsGeneration
      _settingsPromise = api.getSettings().then(r => {
        if (generation !== _settingsGeneration) return settingsStore.load()
        _settingsCache = r.settings || {}
        return _settingsCache
      }, (error: unknown) => {
        if (generation !== _settingsGeneration) return settingsStore.load()
        _settingsPromise = null
        _settingsCache = null
        throw error
      })
    }
    return _settingsPromise
  },

  /** 丢掉缓存后重新读取，用来核对刚刚保存的值。 */
  async reload(): Promise<Record<string, string>> {
    this.reset()
    return this.load()
  },

  /** 同步获取单个值（需先 load） */
  get(key: string, fallback = ''): string {
    return _settingsCache?.[key] ?? fallback
  },

  /** 获取所有设置（同步，需先 load） */
  getAll(): Record<string, string> {
    return _settingsCache ?? {}
  },

  /** 保存并更新缓存 */
  async save(settings: Record<string, string>): Promise<Record<string, string>> {
    const generation = _settingsGeneration
    const saved = await api.saveSettings(settings)
    if (generation === _settingsGeneration) {
      if (!_settingsCache) _settingsCache = {}
      const cached = { ...settings }
      if (cached.wifiPassword) cached.wifiPassword = '******'
      if (cached.workbenchToken) cached.workbenchToken = '******'
      if (cached.stationProfiles) cached.stationProfiles = maskStationProfiles(cached.stationProfiles)
      Object.assign(_settingsCache, cached)
    }
    return saved.settings || {}
  },

  /** 重置缓存（下次 load 重新拉） */
  reset(): void {
    _settingsGeneration += 1
    _settingsCache = null
    _settingsPromise = null
  }
}
