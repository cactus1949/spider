import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdtempSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import {
  CAPSULE_CONFIG_FILE,
  CAPSULE_DEFAULT_BOTTOM_GAP,
  CAPSULE_HEIGHT,
  CAPSULE_WIDTH,
  advanceCapsuleElapsed,
  capsuleActionNotice,
  clampCapsuleBounds,
  defaultCapsulePosition,
  extractCapsuleStatus,
  isCapsuleAction,
  normalizeCapsuleConfig,
  readCapsuleConfig,
  saveCapsuleEnabled,
  saveCapsulePosition,
  shouldShowCapsule,
  writeCapsuleConfig
} from './capsuleCore.mjs'

const PRIMARY = { x: 0, y: 0, width: 1920, height: 1040 }
const SECONDARY = { x: 1920, y: 0, width: 2560, height: 1400 }

test('默认位置：主屏 workArea 底部居中、距底 20px，过小工作区贴左上角', () => {
  assert.equal(CAPSULE_WIDTH, 560)
  assert.equal(CAPSULE_HEIGHT, 84)
  assert.equal(CAPSULE_DEFAULT_BOTTOM_GAP, 20)
  assert.deepEqual(defaultCapsulePosition(PRIMARY), { x: 680, y: 936, width: 560, height: 84 })
  assert.deepEqual(defaultCapsulePosition(SECONDARY), { x: 2920, y: 1296, width: 560, height: 84 })
  // 居中近似半个像素时四舍五入
  assert.deepEqual(defaultCapsulePosition({ x: 0, y: 0, width: 1921, height: 1000 }), { x: 681, y: 896, width: 560, height: 84 })
  // workArea 比胶囊还小：贴工作区左上角，不返回负坐标
  assert.deepEqual(defaultCapsulePosition({ x: 100, y: 50, width: 400, height: 60 }), { x: 100, y: 50, width: 560, height: 84 })
  // 无显示器信息时使用兜底工作区，仍返回合法整数坐标
  const fallback = defaultCapsulePosition(undefined)
  assert.equal(fallback.width, 560)
  assert.equal(fallback.height, 84)
  assert.ok(fallback.x >= 0 && fallback.y >= 0)
})

test('clamp：越界夹回 workArea，缺失/非法保存位置回默认位置', () => {
  assert.deepEqual(clampCapsuleBounds({ x: 100, y: 200 }, PRIMARY), { x: 100, y: 200, width: 560, height: 84 })
  assert.deepEqual(clampCapsuleBounds({ x: 5000, y: 5000 }, PRIMARY), { x: 1360, y: 956, width: 560, height: 84 })
  assert.deepEqual(clampCapsuleBounds({ x: -500, y: -300 }, PRIMARY), { x: 0, y: 0, width: 560, height: 84 })
  assert.deepEqual(clampCapsuleBounds({ x: -500, y: 5000 }, PRIMARY), { x: 0, y: 956, width: 560, height: 84 })
  // 保存位置缺失/非法：主屏底部居中
  assert.deepEqual(clampCapsuleBounds(null, PRIMARY), { x: 680, y: 936, width: 560, height: 84 })
  assert.deepEqual(clampCapsuleBounds({ x: Number.NaN, y: 10 }, PRIMARY), { x: 680, y: 936, width: 560, height: 84 })
  // 自定义尺寸
  assert.deepEqual(clampCapsuleBounds({ x: 5000, y: 5000 }, PRIMARY, { width: 300, height: 50 }), { x: 1620, y: 990, width: 300, height: 50 })
})

test('clamp：多显示器保留所在屏，换屏/拔屏后夹回主屏', () => {
  const displays = [PRIMARY, SECONDARY]
  // 位于副屏的合法位置保持不动
  assert.deepEqual(clampCapsuleBounds({ x: 2500, y: 900 }, displays), { x: 2500, y: 900, width: 560, height: 84 })
  // 部分越过副屏边界：留在副屏并只夹到副屏边界，不会被拖回主屏
  assert.deepEqual(clampCapsuleBounds({ x: 4400, y: 1350 }, displays), { x: 3920, y: 1316, width: 560, height: 84 })
  // 完全越界（不属于任何显示器）：夹回主屏
  assert.deepEqual(clampCapsuleBounds({ x: 5000, y: 5000 }, displays), { x: 1360, y: 956, width: 560, height: 84 })
  // 副屏被拔掉：夹回主屏
  assert.deepEqual(clampCapsuleBounds({ x: 2500, y: 900 }, [PRIMARY]), { x: 1360, y: 900, width: 560, height: 84 })
  // 跨屏时留在相交面积更大的屏（胶囊 1800..2360：与主屏重叠 120px，与副屏重叠 440px）
  assert.deepEqual(clampCapsuleBounds({ x: 1800, y: 500 }, displays), { x: 1920, y: 500, width: 560, height: 84 })
  // Electron Display 形状（{ workArea }），显式主屏标记优先于数组顺序
  assert.deepEqual(
    clampCapsuleBounds({ x: 5000, y: 5000 }, [{ workArea: SECONDARY }, { workArea: PRIMARY, primary: true }]),
    { x: 1360, y: 956, width: 560, height: 84 }
  )
  assert.deepEqual(
    clampCapsuleBounds({ x: 2500, y: 900 }, [{ workArea: PRIMARY }, { workArea: SECONDARY }]),
    { x: 2500, y: 900, width: 560, height: 84 }
  )
})

test('clamp：窗口大于 workArea 时贴工作区左上角', () => {
  const tiny = { x: 100, y: 50, width: 400, height: 60 }
  assert.deepEqual(clampCapsuleBounds({ x: 150, y: 60 }, tiny), { x: 100, y: 50, width: 560, height: 84 })
  assert.deepEqual(clampCapsuleBounds({ x: 5000, y: 5000 }, tiny), { x: 100, y: 50, width: 560, height: 84 })
  assert.deepEqual(defaultCapsulePosition(tiny), { x: 100, y: 50, width: 560, height: 84 })
})

test('shouldShowCapsule：仅开关开启 + 活跃 + 主窗口被遮挡时显示', () => {
  const base = { enabled: true, active: true, mainFocused: false, mainVisible: true, mainMinimized: false }
  assert.equal(shouldShowCapsule(base), true, '主窗口未聚焦（被 Chrome 遮挡）时显示')
  assert.equal(shouldShowCapsule({ ...base, mainFocused: true }), false, '主窗口聚焦时隐藏')
  assert.equal(shouldShowCapsule({ ...base, mainVisible: false }), true, '主窗口隐藏到托盘时显示')
  assert.equal(shouldShowCapsule({ ...base, mainMinimized: true }), true, '主窗口最小化时显示')
  assert.equal(shouldShowCapsule({ ...base, enabled: false }), false, '开关关闭不显示')
  assert.equal(shouldShowCapsule({ ...base, active: false }), false, '无活跃 run 不显示')
  assert.equal(shouldShowCapsule({ enabled: false, active: true, mainFocused: true, mainVisible: true, mainMinimized: true }), false)
  assert.equal(shouldShowCapsule({ enabled: true, active: false, mainFocused: false, mainVisible: false, mainMinimized: true }), false)
  // 主窗口不存在（不可见、未聚焦）时按被遮挡处理
  assert.equal(shouldShowCapsule({ enabled: true, active: true, mainFocused: false, mainVisible: false, mainMinimized: false }), true)
  // 未提供遮挡字段时：视为可见且未聚焦
  assert.equal(shouldShowCapsule({ enabled: true, active: true }), true)
})

test('extractCapsuleStatus：busy && run 才算活跃，只保留契约字段并识别熔断', () => {
  const run = {
    id: 'run-1',
    name: '采集任务',
    state: 'running',
    reason: '',
    pause_version: 2,
    station: '220kV 甲站',
    indicator: '线损',
    step_label: '正在登录',
    pause_requested: false,
    step: 3,
    ruishu_fuse: null
  }
  const active = extractCapsuleStatus({ running: true, busy: true, run, ruishu_fuse: { tripped: false }, next_run: null })
  assert.equal(active.active, true)
  assert.equal(active.isFuse, false)
  assert.deepEqual(active.run, {
    id: 'run-1',
    name: '采集任务',
    state: 'running',
    reason: '',
    pause_version: 2,
    station: '220kV 甲站',
    indicator: '线损',
    step_label: '正在登录',
    pause_requested: false
  })
  assert.equal('step' in active.run, false, '后端内部字段不进入胶囊契约')
  assert.equal('ruishu_fuse' in active.run, false)
  // 熔断只看 ruishu_fuse.tripped
  assert.equal(extractCapsuleStatus({ busy: true, run, ruishu_fuse: { tripped: true, reason: '400' } }).isFuse, true)
  assert.equal(extractCapsuleStatus({ busy: true, run, ruishu_fuse: null }).isFuse, false)
  assert.equal(extractCapsuleStatus({ busy: true, run, ruishu_fuse: { tripped: 'false' } }).isFuse, true, '仅按真值判断 tripped')
  // busy 但无 run / run 缺 id：不活跃
  assert.deepEqual(extractCapsuleStatus({ busy: true, run: null }), { active: false, run: null, isFuse: false })
  assert.deepEqual(extractCapsuleStatus({ busy: true, run: { name: '无 id' } }), { active: false, run: null, isFuse: false })
  // 非活跃但仍带历史 run：active=false，run 仍按契约提取
  const idle = extractCapsuleStatus({ busy: false, run: { id: 'run-1', name: '采集任务', state: 'succeeded', reason: '', pause_version: 0 } })
  assert.equal(idle.active, false)
  assert.equal(idle.run.id, 'run-1')
  assert.equal(idle.run.state, 'succeeded')
  // 非法载荷
  for (const payload of [null, undefined, 'oops', 42, [], { busy: 'yes', run: 'no' }]) {
    assert.deepEqual(extractCapsuleStatus(payload), { active: false, run: null, isFuse: false })
  }
})

test('advanceCapsuleElapsed：按 run.id 重置，仅 running 且非熔断时累加', () => {
  const running = { id: 'run-1', name: '采集任务', state: 'running', reason: '', pause_version: 0 }
  const paused = { ...running, state: 'paused', reason: '等待人工处理' }
  const base = { active: true, isFuse: false }

  let timer = advanceCapsuleElapsed(null, { ...base, run: running }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 0 }, '新 run 首帧从 0 开始')
  timer = advanceCapsuleElapsed(timer, { ...base, run: running }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 1 })
  timer = advanceCapsuleElapsed(timer, { ...base, run: running }, 3)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 4 })

  // 暂停冻结，恢复后从冻结值继续
  timer = advanceCapsuleElapsed(timer, { ...base, run: paused }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 4 })
  timer = advanceCapsuleElapsed(timer, { ...base, run: paused }, 5)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 4 })
  timer = advanceCapsuleElapsed(timer, { ...base, run: running }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 5 })

  // 熔断冻结（即使 state 仍为 running）
  timer = advanceCapsuleElapsed(timer, { active: true, isFuse: true, run: running }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 5 })

  // 切换 run：清零并从下一帧重新累加
  const nextRun = { ...running, id: 'run-2' }
  timer = advanceCapsuleElapsed(timer, { ...base, run: nextRun }, 1)
  assert.deepEqual(timer, { runId: 'run-2', elapsedSec: 0 })
  timer = advanceCapsuleElapsed(timer, { ...base, run: nextRun }, 1)
  assert.deepEqual(timer, { runId: 'run-2', elapsedSec: 1 })

  // 非活跃 / 无 run：清零
  assert.deepEqual(advanceCapsuleElapsed(timer, { active: false, run: nextRun, isFuse: false }, 1), { runId: null, elapsedSec: 0 })
  assert.deepEqual(advanceCapsuleElapsed(timer, { active: false, run: null, isFuse: false }, 1), { runId: null, elapsedSec: 0 })

  // 其他终态冻结
  timer = advanceCapsuleElapsed({ runId: 'run-1', elapsedSec: 10 }, { ...base, run: { ...running, state: 'failed' } }, 1)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 10 })

  // 未显式传 active 时按 run 是否存在推断
  assert.deepEqual(advanceCapsuleElapsed(null, { run: running }, 1), { runId: 'run-1', elapsedSec: 0 })
  assert.equal(advanceCapsuleElapsed({ runId: 'run-1', elapsedSec: 2 }, { run: running }, 1).elapsedSec, 3)
})

test('advanceCapsuleElapsed：deltaSec 表示上次成功状态以来的实际秒数（含小数/0）', () => {
  // 主进程按真实时间差传入 deltaSec：轮询耗时与动作后的即时刷新不会固定 +1 导致漂移；
  // 主进程侧把 deltaSec 夹在 0..5 秒（休眠/长时间失败后不猛跳），这里覆盖小数与不推进的情况。
  const running = { id: 'run-1', name: '采集任务', state: 'running', reason: '', pause_version: 0 }
  const base = { active: true, isFuse: false, run: running }
  let timer = advanceCapsuleElapsed(null, base, 0)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 0 })
  timer = advanceCapsuleElapsed(timer, base, 1.25)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 1.25 })
  // 动作后立即刷新：只累加真实间隔
  timer = advanceCapsuleElapsed(timer, base, 0.5)
  assert.deepEqual(timer, { runId: 'run-1', elapsedSec: 1.75 })
  // 0 / 负数 / 非数值 delta 不推进
  assert.deepEqual(advanceCapsuleElapsed(timer, base, 0), { runId: 'run-1', elapsedSec: 1.75 })
  assert.deepEqual(advanceCapsuleElapsed(timer, base, -2), { runId: 'run-1', elapsedSec: 1.75 })
  assert.deepEqual(advanceCapsuleElapsed(timer, base, Number.NaN), { runId: 'run-1', elapsedSec: 1.75 })
  // 主进程的 0..5 秒上限：单次最多推进 5 秒
  assert.deepEqual(advanceCapsuleElapsed(timer, base, 5), { runId: 'run-1', elapsedSec: 6.75 })
})

test('isCapsuleAction / capsuleActionNotice：动作白名单与提示文案对齐', () => {
  for (const action of ['pause', 'resume', 'skip-station', 'stop']) assert.equal(isCapsuleAction(action), true)
  for (const value of [null, undefined, '', 'cancel', 'PAUSE', 1, {}, ['pause']]) assert.equal(isCapsuleAction(value), false)
  assert.deepEqual(capsuleActionNotice('pause'), { tone: 'info', text: '已发出暂停指令，将在当前安全点暂停' })
  assert.deepEqual(capsuleActionNotice('stop'), { tone: 'info', text: '已发出停止指令，正在中止任务并释放资源' })
  assert.match(capsuleActionNotice('resume').text, /继续运行/)
  assert.match(capsuleActionNotice('skip-station').text, /跳过本站/)
  assert.equal(capsuleActionNotice('cancel'), null)
  // 每次返回副本，调用方修改不会污染下一次
  const first = capsuleActionNotice('pause')
  first.text = 'changed'
  assert.equal(capsuleActionNotice('pause').text, '已发出暂停指令，将在当前安全点暂停')
})

test('配置读取：缺失/损坏/非法字段容错，enabled 默认 true', () => {
  const dir = mkdtempSync(join(tmpdir(), 'spider-capsule-'))
  try {
    const file = join(dir, CAPSULE_CONFIG_FILE)
    assert.equal(CAPSULE_CONFIG_FILE, 'task-capsule.json')
    assert.deepEqual(readCapsuleConfig(file), { enabled: true, position: null })
    writeFileSync(file, '{bad json', 'utf8')
    assert.deepEqual(readCapsuleConfig(file), { enabled: true, position: null })
    writeFileSync(file, JSON.stringify({ enabled: 'no', x: '1', y: 2 }), 'utf8')
    assert.deepEqual(readCapsuleConfig(file), { enabled: true, position: null })
    writeFileSync(file, JSON.stringify({ enabled: false, x: 120, y: 340 }), 'utf8')
    assert.deepEqual(readCapsuleConfig(file), { enabled: false, position: { x: 120, y: 340 } })
    writeFileSync(file, JSON.stringify({ position: { x: 10, y: 20 } }), 'utf8')
    assert.deepEqual(readCapsuleConfig(file), { enabled: true, position: { x: 10, y: 20 } })
    writeFileSync(file, JSON.stringify({ enabled: true, x: 10, y: null }), 'utf8')
    assert.deepEqual(readCapsuleConfig(file), { enabled: true, position: null })
    assert.deepEqual(normalizeCapsuleConfig([1, 2, 3]), { enabled: true, position: null })
    assert.deepEqual(normalizeCapsuleConfig({ enabled: true, position: { x: 5, y: 6 } }), { enabled: true, position: { x: 5, y: 6 } })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})

test('配置写入：落盘扁平 x/y，开关与位置独立保存且互不覆盖，失败不抛错', () => {
  const dir = mkdtempSync(join(tmpdir(), 'spider-capsule-'))
  try {
    const file = join(dir, 'nested', CAPSULE_CONFIG_FILE)
    assert.equal(saveCapsulePosition(file, { x: 300, y: 400 }), true)
    assert.deepEqual(JSON.parse(readFileSync(file, 'utf8')), { enabled: true, x: 300, y: 400 })
    assert.equal(saveCapsuleEnabled(file, false), true)
    assert.deepEqual(JSON.parse(readFileSync(file, 'utf8')), { enabled: false, x: 300, y: 400 })
    assert.equal(saveCapsulePosition(file, { x: 310, y: 410 }), true)
    assert.deepEqual(readCapsuleConfig(file), { enabled: false, position: { x: 310, y: 410 } })
    // 无效位置不写盘
    assert.equal(saveCapsulePosition(file, { x: Number.NaN, y: 1 }), false)
    assert.equal(saveCapsulePosition(file, null), false)
    assert.deepEqual(readCapsuleConfig(file), { enabled: false, position: { x: 310, y: 410 } })
    // 直接写配置：无位置时只落 enabled
    assert.equal(writeCapsuleConfig(file, { enabled: true, position: null }), true)
    assert.deepEqual(JSON.parse(readFileSync(file, 'utf8')), { enabled: true })
    // 写盘失败（目标为目录/空路径）返回 false 而不抛错
    const dirTarget = join(dir, 'as-dir')
    mkdirSync(dirTarget)
    assert.equal(writeCapsuleConfig(dirTarget, { enabled: true, position: { x: 1, y: 2 } }), false)
    assert.equal(writeCapsuleConfig('', { enabled: true }), false)
    assert.deepEqual(readCapsuleConfig(dirTarget), { enabled: true, position: null })
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
