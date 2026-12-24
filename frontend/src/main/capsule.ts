/**
 * 任务悬浮控制胶囊：独立、透明无边框、始终置顶的小窗。
 *
 * 仅在「开关开启 + 有活跃 run + 主窗口被遮挡」时显示；主进程负责轮询
 * /api/browser/status、推送 CapsuleState 并执行 pause/resume/skip-station/stop。
 * 纯逻辑在 capsuleCore.mjs，便于 node:test 覆盖。
 */
import { app, BrowserWindow, dialog, ipcMain, screen } from 'electron'
import { join } from 'path'
import { appendFileSync } from 'node:fs'
import { currentBackendBase } from './backend'
import type { CapsuleAction, CapsuleActionResult, CapsuleNotice, CapsuleRun, CapsuleState } from '../shared/capsule.d.mts'
import type { CapsulePosition, CapsuleStatus, CapsuleTimer, CapsuleWorkArea } from './capsuleCore.mjs'
import {
  CAPSULE_CONFIG_FILE,
  CAPSULE_HEIGHT,
  CAPSULE_WIDTH,
  advanceCapsuleElapsed,
  capsuleActionNotice,
  clampCapsuleBounds,
  defaultCapsulePosition,
  extractCapsuleStatus,
  isCapsuleAction,
  readCapsuleConfig,
  saveCapsuleEnabled,
  saveCapsulePosition,
  shouldShowCapsule
} from './capsuleCore.mjs'

const POLL_INTERVAL_MS = 1000
const STATUS_TIMEOUT_MS = 5000
// 后端偶发被同步健康检查/浏览器收尾阻塞数秒；状态短暂超时先沿用上一次成功结果，避免胶囊闪烁或消失。
const STATUS_STALE_MS = 12000
const ACTION_TIMEOUT_MS = 15000
const NOTICE_DURATION_MS = 4000
const MOVE_SAVE_DELAY_MS = 300

export interface TaskCapsuleOptions {
  getMainWindow: () => BrowserWindow | null
  isQuitting: () => boolean
}

interface ActionEndpoint {
  path: string
  body: (run: CapsuleRun) => Record<string, unknown>
}

const ACTION_ENDPOINTS: Record<CapsuleAction, ActionEndpoint> = {
  pause: { path: '/api/browser/pause', body: (run) => ({ run_id: run.id }) },
  resume: { path: '/api/browser/resume', body: (run) => ({ run_id: run.id, pause_version: run.pause_version }) },
  'skip-station': { path: '/api/browser/skip-station', body: (run) => ({ run_id: run.id, pause_version: run.pause_version }) },
  stop: { path: '/api/browser/cancel', body: (run) => ({ run_id: run.id }) }
}

let initialized = false
let quitting = false
let enabled = true
let getMainWindow: () => BrowserWindow | null = () => null
let isAppQuitting: () => boolean = () => false

let capsuleWindow: BrowserWindow | null = null
let capsuleLoaded = false
let pendingShow = false

let pollTimer: ReturnType<typeof setInterval> | null = null
let pollToken = 0
let scheduledPollInFlight = false
let noticeTimer: ReturnType<typeof setTimeout> | null = null
let moveSaveTimer: ReturnType<typeof setTimeout> | null = null

let boundMainWindow: BrowserWindow | null = null
let screenListenersBound = false

let status: CapsuleStatus = { active: false, run: null, isFuse: false }
let timer: CapsuleTimer = { runId: null, elapsedSec: 0 }
let lastStatusAt: number | null = null
let lastStatusSuccessAt: number | null = null
let loading = false
let notice: CapsuleNotice | null = null
let savedPosition: CapsulePosition | null = null

// ── 配置与显示器 ──────────────────────────────────────────────

const CAPSULE_DEBUG = process.env['SPIDER_GD_CAPSULE_DEBUG'] === '1'

function debugLog(...parts: unknown[]): void {
  if (!CAPSULE_DEBUG) return
  try {
    const line = `${new Date().toISOString()} ${parts.map((part) => (typeof part === 'string' ? part : JSON.stringify(part))).join(' ')}\n`
    appendFileSync(join(app.getPath('userData'), 'capsule-debug.log'), line, 'utf8')
  } catch {
    // 诊断日志失败不影响功能。
  }
}

function configPath(): string {
  try {
    return join(app.getPath('userData'), CAPSULE_CONFIG_FILE)
  } catch {
    return join(app.getPath('home'), CAPSULE_CONFIG_FILE)
  }
}

function toArea(area: CapsuleWorkArea | null | undefined): CapsuleWorkArea | null {
  if (!area || !Number.isFinite(area.x) || !Number.isFinite(area.y) || !(area.width > 0) || !(area.height > 0)) return null
  return { x: area.x, y: area.y, width: area.width, height: area.height }
}

/** 主屏 workArea 放首位，其余显示器随后；clampCapsuleBounds 以此为准。 */
function workAreas(): CapsuleWorkArea[] {
  try {
    const primary = screen.getPrimaryDisplay()
    const areas: CapsuleWorkArea[] = []
    const primaryArea = toArea(primary.workArea)
    if (primaryArea) areas.push(primaryArea)
    for (const display of screen.getAllDisplays()) {
      if (display.id === primary.id) continue
      const area = toArea(display.workArea)
      if (area) areas.push(area)
    }
    return areas
  } catch {
    return []
  }
}

function primaryWorkArea(): CapsuleWorkArea | undefined {
  try {
    return toArea(screen.getPrimaryDisplay().workArea) ?? undefined
  } catch {
    return undefined
  }
}

function currentPosition(): CapsulePosition | null {
  const win = capsuleWindow
  if (win && !win.isDestroyed()) {
    const [x, y] = win.getPosition()
    if (Number.isFinite(x) && Number.isFinite(y)) return { x, y }
  }
  return savedPosition
}

// ── 状态快照与推送 ────────────────────────────────────────────

function snapshot(): CapsuleState {
  return {
    active: status.active,
    run: status.run ? { ...status.run } : null,
    isFuse: status.isFuse,
    elapsedSec: timer.elapsedSec,
    loading,
    notice: notice ? { ...notice } : null
  }
}

function pushState(): void {
  const win = capsuleWindow
  if (!win || win.isDestroyed() || !capsuleLoaded) return
  win.webContents.send('capsule:state', snapshot())
}

function clearNoticeTimer(): void {
  if (noticeTimer) {
    clearTimeout(noticeTimer)
    noticeTimer = null
  }
}

function setNotice(next: CapsuleNotice | null): void {
  clearNoticeTimer()
  notice = next
  pushState()
  if (!next) return
  noticeTimer = setTimeout(() => {
    noticeTimer = null
    if (notice === next) {
      notice = null
      pushState()
    }
  }, NOTICE_DURATION_MS)
}

// ── 窗口生命周期 ──────────────────────────────────────────────

function schedulePositionSave(): void {
  if (quitting) return
  if (moveSaveTimer) clearTimeout(moveSaveTimer)
  moveSaveTimer = setTimeout(() => {
    moveSaveTimer = null
    persistCurrentPosition()
  }, MOVE_SAVE_DELAY_MS)
}

function persistCurrentPosition(): void {
  const win = capsuleWindow
  if (!win || win.isDestroyed()) return
  const [x, y] = win.getPosition()
  savedPosition = { x, y }
  if (!saveCapsulePosition(configPath(), savedPosition)) console.warn('[capsule] 保存悬浮胶囊位置失败')
}

function loadCapsulePage(win: BrowserWindow): void {
  const rendererUrl = process.env['ELECTRON_RENDERER_URL']
  if (rendererUrl) {
    void win.loadURL(`${rendererUrl.replace(/\/$/, '')}/capsule.html`).catch((error: unknown) => {
      console.error('[capsule:load-url]', String(error))
    })
  } else {
    void win.loadFile(join(__dirname, '../renderer/capsule.html')).catch((error: unknown) => {
      console.error('[capsule:load-file]', String(error))
    })
  }
}

function ensureCapsuleWindow(): BrowserWindow | null {
  if (quitting) return null
  if (capsuleWindow && !capsuleWindow.isDestroyed()) return capsuleWindow
  const bounds = clampCapsuleBounds(savedPosition, workAreas())
  const win = new BrowserWindow({
    width: CAPSULE_WIDTH,
    height: CAPSULE_HEIGHT,
    x: bounds.x,
    y: bounds.y,
    frame: false,
    transparent: true,
    resizable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    show: false,
    hasShadow: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    backgroundColor: '#00000000',
    title: '任务悬浮控制条',
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false,
      backgroundThrottling: false
    }
  })
  capsuleWindow = win
  capsuleLoaded = false
  pendingShow = false
  win.setAlwaysOnTop(true, 'screen-saver')

  win.webContents.on('did-finish-load', () => {
    if (capsuleWindow !== win || win.isDestroyed()) return
    capsuleLoaded = true
    pushState()
    if (pendingShow) {
      pendingShow = false
      updateVisibility()
    }
  })
  win.webContents.on('did-fail-load', (_event, code, description, url) => {
    console.error('[capsule:did-fail-load]', { code, description, url })
  })
  win.webContents.on('render-process-gone', (_event, details) => {
    console.error('[capsule:renderer-gone]', details)
    if (capsuleWindow === win) {
      capsuleWindow = null
      capsuleLoaded = false
      pendingShow = false
      try {
        if (!win.isDestroyed()) win.destroy()
      } catch {
        // 忽略销毁已崩溃窗口时的异常
      }
      if (enabled && !quitting) updateVisibility()
    }
  })

  // 关闭按钮（或系统关闭）拦截为隐藏；退出流程放行。
  win.on('close', (event) => {
    if (quitting || isAppQuitting()) return
    event.preventDefault()
    win.hide()
  })
  win.on('closed', () => {
    if (capsuleWindow === win) {
      capsuleWindow = null
      capsuleLoaded = false
      pendingShow = false
    }
  })
  win.on('move', schedulePositionSave)
  win.on('moved', schedulePositionSave)

  loadCapsulePage(win)
  return win
}

function showCapsuleWindow(): void {
  if (quitting || !enabled) return
  const win = ensureCapsuleWindow()
  if (!win) return
  if (!capsuleLoaded) {
    // 页面尚未加载完成：先记 pending，did-finish-load 后再决定是否显示。
    pendingShow = true
    return
  }
  pendingShow = false
  // 显示/恢复时夹回当前显示器 workArea（覆盖换屏、分辨率变化等情况）。
  const bounds = clampCapsuleBounds(currentPosition(), workAreas())
  const [x, y] = win.getPosition()
  if (x !== bounds.x || y !== bounds.y) win.setPosition(bounds.x, bounds.y, false)
  win.setAlwaysOnTop(true, 'screen-saver')
  if (!win.isVisible()) {
    // 不抢 Chrome 焦点：不调用 show()/focus()。
    debugLog('showCapsule', { x: bounds.x, y: bounds.y })
    win.showInactive()
    win.moveTop()
  }
}

function hideCapsule(): void {
  pendingShow = false
  const win = capsuleWindow
  if (win && !win.isDestroyed() && win.isVisible()) {
    debugLog('hideCapsule', { active: status.active, enabled })
    win.hide()
  }
}

// ── 主窗口事件与显隐 ──────────────────────────────────────────

function bindMainWindowEvents(win: BrowserWindow): void {
  win.on('focus', onMainWindowStateChange)
  win.on('blur', onMainWindowStateChange)
  win.on('show', onMainWindowStateChange)
  win.on('hide', onMainWindowStateChange)
  win.on('minimize', onMainWindowStateChange)
  win.on('restore', onMainWindowStateChange)
}

function unbindMainWindowEvents(win: BrowserWindow): void {
  win.removeListener('focus', onMainWindowStateChange)
  win.removeListener('blur', onMainWindowStateChange)
  win.removeListener('show', onMainWindowStateChange)
  win.removeListener('hide', onMainWindowStateChange)
  win.removeListener('minimize', onMainWindowStateChange)
  win.removeListener('restore', onMainWindowStateChange)
}

function onMainWindowStateChange(): void {
  updateVisibility()
}

/** 主窗口被重建（如 macOS activate 分支）时重新绑定焦点/显隐事件。 */
function ensureMainWindowBound(): void {
  const current = getMainWindow()
  const next = current && !current.isDestroyed() ? current : null
  if (next === boundMainWindow) return
  if (boundMainWindow && !boundMainWindow.isDestroyed()) unbindMainWindowEvents(boundMainWindow)
  boundMainWindow = next
  if (boundMainWindow) bindMainWindowEvents(boundMainWindow)
}

function unbindMainWindow(): void {
  if (boundMainWindow && !boundMainWindow.isDestroyed()) unbindMainWindowEvents(boundMainWindow)
  boundMainWindow = null
}

function updateVisibility(): void {
  if (!initialized || quitting) return
  ensureMainWindowBound()
  if (!enabled) {
    hideCapsule()
    return
  }
  const main = getMainWindow()
  const liveMain = main && !main.isDestroyed() ? main : null
  const show = shouldShowCapsule({
    enabled,
    active: status.active,
    mainFocused: liveMain ? liveMain.isFocused() : false,
    mainVisible: liveMain ? liveMain.isVisible() : false,
    mainMinimized: liveMain ? liveMain.isMinimized() : false
  })
  debugLog('visibility', { enabled, active: status.active, focused: liveMain ? liveMain.isFocused() : false, visible: liveMain ? liveMain.isVisible() : false, minimized: liveMain ? liveMain.isMinimized() : false, show })
  if (show) showCapsuleWindow()
  else hideCapsule()
}

// ── 轮询 ──────────────────────────────────────────────────────

function applyStatus(payload: unknown): void {
  const next = extractCapsuleStatus(payload)
  // 按上次成功状态到本次的真实间隔推进计时：轮询耗时和动作后的即时刷新都不会多算/漏算。
  // 首次/切 run 由 advanceCapsuleElapsed 归零；clamp 到 0..5 秒避免休眠后猛跳。
  const now = Date.now()
  const deltaSec = lastStatusAt === null ? 0 : Math.min(Math.max((now - lastStatusAt) / 1000, 0), 5)
  lastStatusAt = now
  lastStatusSuccessAt = now
  timer = advanceCapsuleElapsed(timer, { active: next.active, run: next.run, isFuse: next.isFuse }, deltaSec)
  debugLog('applyStatus', { active: next.active, state: next.run?.state, name: next.run?.name, isFuse: next.isFuse })
  status = next
  pushState()
  updateVisibility()
}

/** 轮询失败（后端起不来/超时）：不保留陈旧活跃状态，直接标 inactive 并隐藏。 */
function applyStatusFailure(): void {
  debugLog('applyStatusFailure')
  status = { active: false, run: null, isFuse: false }
  timer = { runId: null, elapsedSec: 0 }
  lastStatusAt = null
  lastStatusSuccessAt = null
  pushState()
  hideCapsule()
}

async function refreshStatus(): Promise<void> {
  if (!enabled || quitting) return
  ensureMainWindowBound()
  const token = ++pollToken
  try {
    const base = currentBackendBase()
    const result = await fetchJson(`${base}/api/browser/status`, {}, STATUS_TIMEOUT_MS)
    if (!result.ok) throw new Error(`HTTP ${result.status}`)
    if (token !== pollToken || !enabled || quitting) return
    applyStatus(result.payload)
  } catch (error) {
    if (token !== pollToken || !enabled || quitting) return
    debugLog('pollError', error instanceof Error ? error.message : String(error), { sinceSuccessMs: lastStatusSuccessAt === null ? null : Date.now() - lastStatusSuccessAt })
    // 后端短暂无响应（如被同步健康检查阻塞）时保留上一状态，避免置顶胶囊在任务运行中闪烁消失；
    // 超过 STATUS_STALE_MS 仍无成功响应才判定后端不可用并隐藏。
    if (lastStatusSuccessAt !== null && Date.now() - lastStatusSuccessAt < STATUS_STALE_MS) return
    applyStatusFailure()
  }
}

function scheduledPoll(): void {
  if (scheduledPollInFlight || !enabled || quitting) return
  scheduledPollInFlight = true
  void refreshStatus().finally(() => {
    scheduledPollInFlight = false
  })
}

function stopPolling(): void {
  if (pollTimer) {
    clearInterval(pollTimer)
    pollTimer = null
  }
  // 使仍在途的旧响应失效。
  pollToken += 1
  scheduledPollInFlight = false
}

function startPolling(): void {
  stopPolling()
  if (!enabled || quitting) return
  pollTimer = setInterval(scheduledPoll, POLL_INTERVAL_MS)
  // 开启时立即轮询一次，并复用同一防重入入口。
  scheduledPoll()
}

// ── 动作 ──────────────────────────────────────────────────────

interface JsonResponse {
  ok: boolean
  status: number
  payload: unknown
}

/**
 * 本机后端可能被同步健康检查/浏览器收尾阻塞数秒，甚至单个请求迟迟不返回。
 * 这里同时用 AbortController 和 Promise.race 硬超时，保证轮询/动作一定能在超时内返回，
 * 不会让 scheduledPollInFlight / loading 卡死。
 */
async function fetchJson(url: string, init: RequestInit, timeoutMs: number): Promise<JsonResponse> {
  const controller = new AbortController()
  const abortTimer = setTimeout(() => controller.abort(), timeoutMs)
  let hardTimer: ReturnType<typeof setTimeout> | null = null
  try {
    const request = (async (): Promise<JsonResponse> => {
      const response = await fetch(url, { ...init, signal: controller.signal })
      let payload: unknown = null
      try {
        payload = await response.json()
      } catch {
        payload = null
      }
      return { ok: response.ok, status: response.status, payload }
    })()
    const hardTimeout = new Promise<never>((_, reject) => {
      hardTimer = setTimeout(() => reject(new Error(`请求超时（${timeoutMs}ms）`)), timeoutMs + 1000)
    })
    return await Promise.race([request, hardTimeout])
  } finally {
    clearTimeout(abortTimer)
    if (hardTimer) clearTimeout(hardTimer)
  }
}

function isErrorPayload(payload: unknown): boolean {
  return typeof payload === 'object' && payload !== null && (payload as { status?: unknown }).status === 'error'
}

function backendMessage(payload: unknown): string {
  if (typeof payload === 'object' && payload !== null) {
    const record = payload as Record<string, unknown>
    for (const key of ['message', 'detail'] as const) {
      const value = record[key]
      if (typeof value === 'string' && value.trim()) return value.trim()
    }
  }
  return '操作失败'
}

async function postCapsuleAction(action: CapsuleAction, run: CapsuleRun): Promise<CapsuleActionResult> {
  let base: string
  try {
    base = currentBackendBase()
  } catch {
    return { ok: false, message: '操作失败' }
  }
  const endpoint = ACTION_ENDPOINTS[action]
  try {
    const result = await fetchJson(
      `${base}${endpoint.path}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(endpoint.body(run))
      },
      ACTION_TIMEOUT_MS
    )
    if (!result.ok || isErrorPayload(result.payload)) return { ok: false, message: backendMessage(result.payload) }
    return { ok: true }
  } catch {
    return { ok: false, message: '操作失败' }
  }
}

async function confirmStopRun(run: CapsuleRun): Promise<boolean> {
  const detail = [
    `即将中止任务「${run.name}」${run.station ? `（当前场站：${run.station}）` : ''}。`,
    '停止后会立即释放浏览器与工作站硬件锁；本次已完成下载的数据文件会保留。'
  ].join('\n')
  const options = {
    type: 'warning' as const,
    title: '确认停止任务',
    message: '确认立即停止当前采集任务？',
    detail,
    buttons: ['继续运行', '确认停止'],
    defaultId: 0,
    cancelId: 0,
    noLink: true
  }
  const parent = capsuleWindow && !capsuleWindow.isDestroyed() ? capsuleWindow : null
  const result = parent ? await dialog.showMessageBox(parent, options) : await dialog.showMessageBox(options)
  return result.response === 1
}

async function handleCapsuleAction(rawAction: unknown): Promise<CapsuleActionResult> {
  if (!isCapsuleAction(rawAction)) return { ok: false, message: '无效的操作' }
  if (loading) return { ok: false, message: '操作正在处理中' }
  const run = status.active && status.run && status.run.id ? status.run : null
  if (!run) {
    const message = '当前没有运行中的任务'
    setNotice({ tone: 'error', text: message })
    return { ok: false, message }
  }
  loading = true
  pushState()
  try {
    if (rawAction === 'stop') {
      let confirmed: boolean | null
      try {
        confirmed = await confirmStopRun(run)
      } catch {
        confirmed = null
      }
      if (confirmed === null) {
        setNotice({ tone: 'error', text: '操作失败' })
        return { ok: false, message: '操作失败' }
      }
      if (!confirmed) return { ok: false, message: '已取消停止' }
    }
    const result = await postCapsuleAction(rawAction, run)
    if (!result.ok) {
      const message = result.message || '操作失败'
      setNotice({ tone: 'error', text: message })
      return { ok: false, message }
    }
    const actionNotice = capsuleActionNotice(rawAction)
    setNotice(actionNotice)
    return { ok: true, message: actionNotice.text }
  } finally {
    loading = false
    if (enabled && !quitting) await refreshStatus()
    pushState()
  }
}

// ── 开关与位置 ────────────────────────────────────────────────

function resetCapsulePosition(): boolean {
  const bounds = defaultCapsulePosition(primaryWorkArea())
  savedPosition = { x: bounds.x, y: bounds.y }
  const saved = saveCapsulePosition(configPath(), savedPosition)
  if (!saved) console.warn('[capsule] 保存悬浮胶囊位置失败')
  const win = capsuleWindow
  if (win && !win.isDestroyed()) {
    const [x, y] = win.getPosition()
    if (x !== bounds.x || y !== bounds.y) win.setPosition(bounds.x, bounds.y, false)
  }
  return saved
}

function setEnabled(next: boolean): void {
  debugLog('setEnabled', next)
  enabled = next
  if (!saveCapsuleEnabled(configPath(), next)) console.warn('[capsule] 保存悬浮胶囊开关失败')
  if (next) {
    if (quitting) return
    ensureCapsuleWindow()
    startPolling()
    updateVisibility()
    return
  }
  stopPolling()
  clearNoticeTimer()
  notice = null
  status = { active: false, run: null, isFuse: false }
  timer = { runId: null, elapsedSec: 0 }
  lastStatusAt = null
  lastStatusSuccessAt = null
  pendingShow = false
  pushState()
  hideCapsule()
}

function registerIpc(): void {
  ipcMain.handle('capsule:get-state', () => snapshot())
  ipcMain.handle('capsule:set-enabled', (_event, value: unknown) => {
    if (typeof value !== 'boolean') return false
    setEnabled(value)
    return true
  })
  ipcMain.handle('capsule:reset-position', () => resetCapsulePosition())
  ipcMain.handle('capsule:action', (_event, action: unknown) => handleCapsuleAction(action))
}

// ── 显示器变化 ────────────────────────────────────────────────

function handleDisplayChange(): void {
  if (!initialized || quitting) return
  const win = capsuleWindow
  if (!win || win.isDestroyed()) return
  const [x, y] = win.getPosition()
  const bounds = clampCapsuleBounds({ x, y }, workAreas())
  if (bounds.x === x && bounds.y === y) return
  win.setPosition(bounds.x, bounds.y, false)
  savedPosition = { x: bounds.x, y: bounds.y }
  if (!saveCapsulePosition(configPath(), savedPosition)) console.warn('[capsule] 保存悬浮胶囊位置失败')
}

function onDisplayChange(): void {
  handleDisplayChange()
}

function bindScreenEvents(): void {
  if (screenListenersBound || quitting) return
  try {
    screen.on('display-metrics-changed', onDisplayChange)
    screen.on('display-removed', onDisplayChange)
    screenListenersBound = true
  } catch {
    // 应用尚未 ready 时拿不到 screen；init 在 ready 之后调用，这里只做兜底。
  }
}

function unbindScreenEvents(): void {
  if (!screenListenersBound) return
  screen.removeListener('display-metrics-changed', onDisplayChange)
  screen.removeListener('display-removed', onDisplayChange)
  screenListenersBound = false
}

// ── 对外接口 ──────────────────────────────────────────────────

/**
 * 初始化悬浮胶囊：读取开关/位置、注册 IPC、监听主窗口与显示器事件。
 * 主窗口被重建时通过 getMainWindow getter 自动重新绑定事件。
 */
export function initTaskCapsule(options: TaskCapsuleOptions): void {
  if (initialized) return
  initialized = true
  getMainWindow = options.getMainWindow
  isAppQuitting = options.isQuitting
  quitting = isAppQuitting()
  const config = readCapsuleConfig(configPath())
  debugLog('init', { enabled: config.enabled, position: config.position })
  enabled = config.enabled
  savedPosition = config.position
  registerIpc()
  ensureMainWindowBound()
  bindScreenEvents()
  if (quitting) return
  if (enabled) {
    ensureCapsuleWindow()
    startPolling()
    updateVisibility()
  }
}

/** 退出前清理轮询/提示/位置保存定时器、事件监听与胶囊窗口（放行关闭）。 */
export function markTaskCapsuleQuitting(): void {
  quitting = true
  stopPolling()
  clearNoticeTimer()
  unbindScreenEvents()
  unbindMainWindow()
  pendingShow = false
  if (moveSaveTimer) {
    clearTimeout(moveSaveTimer)
    moveSaveTimer = null
    persistCurrentPosition()
  }
  const win = capsuleWindow
  capsuleWindow = null
  capsuleLoaded = false
  if (win && !win.isDestroyed()) {
    try {
      win.destroy()
    } catch {
      // 退出阶段忽略销毁异常。
    }
  }
}
