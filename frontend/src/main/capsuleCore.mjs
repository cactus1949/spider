/**
 * 任务悬浮控制胶囊的纯逻辑（不依赖 electron，可直接用 node:test 覆盖）。
 *
 * 窗口创建、轮询与 IPC 在 capsule.ts；共享渲染契约见 ../shared/capsule.d.mts。
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'

export const CAPSULE_WIDTH = 560
export const CAPSULE_HEIGHT = 84
export const CAPSULE_DEFAULT_BOTTOM_GAP = 20
export const CAPSULE_CONFIG_FILE = 'task-capsule.json'

/** 拿不到显示器信息时的兜底工作区，仅用于保证纯函数始终返回合法坐标。 */
const FALLBACK_WORK_AREA = Object.freeze({ x: 0, y: 0, width: 1280, height: 720 })
const DEFAULT_SIZE = Object.freeze({ width: CAPSULE_WIDTH, height: CAPSULE_HEIGHT })

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value)
}

function normalizeSize(size) {
  if (!isRecord(size) || !isFiniteNumber(size.width) || !isFiniteNumber(size.height) || size.width <= 0 || size.height <= 0) {
    return { ...DEFAULT_SIZE }
  }
  return { width: size.width, height: size.height }
}

function normalizeWorkArea(value) {
  if (!isRecord(value)) return null
  const { x, y, width, height } = value
  if (![x, y, width, height].every(isFiniteNumber) || width <= 0 || height <= 0) return null
  return { x, y, width, height }
}

/** 接受纯 workArea 或 Electron 的 Display（{ workArea }）。 */
function toWorkArea(entry) {
  if (!isRecord(entry)) return null
  if (isRecord(entry.workArea)) return normalizeWorkArea(entry.workArea)
  return normalizeWorkArea(entry)
}

function normalizeWorkAreas(displays) {
  const entries = Array.isArray(displays) ? displays : isRecord(displays) ? [displays] : []
  const areas = []
  for (const entry of entries) {
    const workArea = toWorkArea(entry)
    if (!workArea) continue
    const primary = isRecord(entry) && (entry.primary === true || entry.isPrimary === true)
    areas.push({ workArea, primary })
  }
  // 显式标记的主屏优先；否则保持调用方顺序（首项作为越界/默认位置的主屏）。
  areas.sort((a, b) => Number(b.primary) - Number(a.primary))
  return areas.map((entry) => entry.workArea)
}

function normalizePosition(value) {
  if (!isRecord(value) || !isFiniteNumber(value.x) || !isFiniteNumber(value.y)) return null
  return { x: value.x, y: value.y }
}

function clampToArea(x, y, area, size) {
  const maxX = area.x + Math.max(0, area.width - size.width)
  const maxY = area.y + Math.max(0, area.height - size.height)
  return {
    x: Math.round(Math.min(Math.max(x, area.x), maxX)),
    y: Math.round(Math.min(Math.max(y, area.y), maxY)),
    width: size.width,
    height: size.height
  }
}

function intersectionArea(a, b) {
  const width = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x)
  const height = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y)
  return width > 0 && height > 0 ? width * height : 0
}

/**
 * 主屏 workArea 底部居中、距底 20px 的默认位置；workArea 过小时夹回左上角。
 */
export function defaultCapsulePosition(workArea, size, bottomGap = CAPSULE_DEFAULT_BOTTOM_GAP) {
  const dimensions = normalizeSize(size)
  const area = normalizeWorkArea(workArea) ?? FALLBACK_WORK_AREA
  const gap = isFiniteNumber(bottomGap) && bottomGap >= 0 ? bottomGap : CAPSULE_DEFAULT_BOTTOM_GAP
  const x = area.x + (area.width - dimensions.width) / 2
  const y = area.y + area.height - dimensions.height - gap
  return clampToArea(x, y, area, dimensions)
}

/**
 * 把保存的位置夹回可见显示器 workArea。
 *
 * displays 可以是单个 workArea、workArea 数组，或带 { workArea, primary? } 的显示器数组。
 * 保存位置与某块屏相交时优先留在相交面积最大的屏；完全越界或没有保存位置时落回主屏
 * （主屏 = 显式 primary 标记项，否则数组首项）。窗口比 workArea 还大时贴左上角。
 */
export function clampCapsuleBounds(saved, displays, size) {
  const dimensions = normalizeSize(size)
  const areas = normalizeWorkAreas(displays)
  const primary = areas[0] ?? FALLBACK_WORK_AREA
  const position = normalizePosition(saved)
  if (!position) return defaultCapsulePosition(primary, dimensions)
  const rect = { x: position.x, y: position.y, width: dimensions.width, height: dimensions.height }
  let target = primary
  let targetOverlap = 0
  for (const area of areas) {
    const overlap = intersectionArea(rect, area)
    if (overlap > targetOverlap) {
      targetOverlap = overlap
      target = area
    }
  }
  return clampToArea(position.x, position.y, target, dimensions)
}

/**
 * 开关开启 + 有活跃 run + 主窗口被遮挡（不可见/最小化/未聚焦）才显示胶囊。
 * mainVisible 缺省视为可见，mainFocused 缺省视为未聚焦。
 */
export function shouldShowCapsule(input) {
  if (!isRecord(input) || input.enabled !== true || input.active !== true) return false
  const focused = input.mainFocused === true
  const visible = input.mainVisible !== false
  const minimized = input.mainMinimized === true
  return minimized || !visible || !focused
}

function normalizeRun(value) {
  if (!isRecord(value)) return null
  const id = typeof value.id === 'string' ? value.id : ''
  if (!id) return null
  const run = {
    id,
    name: typeof value.name === 'string' ? value.name : '',
    state: typeof value.state === 'string' ? value.state : '',
    reason: typeof value.reason === 'string' ? value.reason : '',
    pause_version: isFiniteNumber(value.pause_version) ? value.pause_version : 0
  }
  if (typeof value.station === 'string') run.station = value.station
  if (typeof value.indicator === 'string') run.indicator = value.indicator
  if (typeof value.step_label === 'string') run.step_label = value.step_label
  if (typeof value.pause_requested === 'boolean') run.pause_requested = value.pause_requested
  return run
}

/**
 * 从 /api/browser/status 响应提取胶囊关心的字段。
 * active = busy && run；run 只保留 CapsuleRun 契约内的字段。
 */
export function extractCapsuleStatus(payload) {
  const source = isRecord(payload) ? payload : {}
  const run = normalizeRun(source.run)
  const active = Boolean(source.busy && run)
  const fuse = source.ruishu_fuse
  const isFuse = isRecord(fuse) && Boolean(fuse.tripped)
  return { active, run, isFuse }
}

/**
 * 运行计时推进：按 run.id 重置（新 run 首帧从 0 开始），仅 running 且非熔断时累加，
 * paused / 熔断 / 其他状态冻结；无活跃 run 时清零。
 */
export function advanceCapsuleElapsed(previous, status, deltaSec = 1) {
  const run = isRecord(status) && isRecord(status.run) ? normalizeRun(status.run) : null
  const active = isRecord(status) && (status.active === undefined ? Boolean(run) : status.active === true)
  if (!active || !run) return { runId: null, elapsedSec: 0 }
  const previousRunId = isRecord(previous) && typeof previous.runId === 'string' ? previous.runId : null
  const previousElapsed = isRecord(previous) && isFiniteNumber(previous.elapsedSec) && previous.elapsedSec >= 0 ? previous.elapsedSec : 0
  if (previousRunId !== run.id) return { runId: run.id, elapsedSec: 0 }
  const step = isFiniteNumber(deltaSec) && deltaSec > 0 ? deltaSec : 0
  if (run.state !== 'running' || (isRecord(status) && status.isFuse === true)) {
    return { runId: run.id, elapsedSec: previousElapsed }
  }
  return { runId: run.id, elapsedSec: previousElapsed + step }
}

const CAPSULE_ACTIONS = new Set(['pause', 'resume', 'skip-station', 'stop'])

export function isCapsuleAction(value) {
  return typeof value === 'string' && CAPSULE_ACTIONS.has(value)
}

const ACTION_NOTICES = Object.freeze({
  pause: Object.freeze({ tone: 'info', text: '已发出暂停指令，将在当前安全点暂停' }),
  resume: Object.freeze({ tone: 'success', text: '已发出继续运行指令，任务将继续执行' }),
  'skip-station': Object.freeze({ tone: 'success', text: '已发出跳过本站指令，将跳过当前场站继续执行' }),
  stop: Object.freeze({ tone: 'info', text: '已发出停止指令，正在中止任务并释放资源' })
})

/** 动作成功后展示的提示；文案与 BrowserSessionPanel 对齐。 */
export function capsuleActionNotice(action) {
  if (!isCapsuleAction(action)) return null
  return { ...ACTION_NOTICES[action] }
}

/**
 * 容错归一化配置：enabled 仅接受布尔值（否则默认 true）；
 * 位置同时兼容落盘的扁平 { x, y } 与嵌套 { position: { x, y } }。
 */
export function normalizeCapsuleConfig(raw) {
  if (!isRecord(raw)) return { enabled: true, position: null }
  const position = normalizePosition(raw.position) ?? normalizePosition(raw)
  return {
    enabled: typeof raw.enabled === 'boolean' ? raw.enabled : true,
    position
  }
}

/** 读取 task-capsule.json；缺失/损坏/字段非法时退回默认值，不抛错。 */
export function readCapsuleConfig(filePath) {
  if (typeof filePath !== 'string' || !filePath) return { enabled: true, position: null }
  try {
    return normalizeCapsuleConfig(JSON.parse(readFileSync(filePath, 'utf8')))
  } catch {
    return { enabled: true, position: null }
  }
}

/** 写入 task-capsule.json（落盘为扁平的 { enabled, x, y }）；失败返回 false 而非抛错。 */
export function writeCapsuleConfig(filePath, config) {
  if (typeof filePath !== 'string' || !filePath) return false
  const normalized = normalizeCapsuleConfig(config)
  const payload = normalized.position
    ? { enabled: normalized.enabled, x: Math.round(normalized.position.x), y: Math.round(normalized.position.y) }
    : { enabled: normalized.enabled }
  try {
    mkdirSync(dirname(filePath), { recursive: true })
    writeFileSync(filePath, `${JSON.stringify(payload, null, 2)}\n`, 'utf8')
    return true
  } catch {
    return false
  }
}

/** 仅更新位置，保留已保存的 enabled。 */
export function saveCapsulePosition(filePath, position) {
  const normalized = normalizePosition(position)
  if (!normalized) return false
  const config = readCapsuleConfig(filePath)
  return writeCapsuleConfig(filePath, { enabled: config.enabled, position: normalized })
}

/** 仅更新开关，保留已保存的位置。 */
export function saveCapsuleEnabled(filePath, enabled) {
  const config = readCapsuleConfig(filePath)
  return writeCapsuleConfig(filePath, { enabled: enabled === true, position: config.position })
}
