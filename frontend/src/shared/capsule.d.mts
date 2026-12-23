/**
 * 任务悬浮控制胶囊（置顶小窗）的共享类型契约。
 *
 * 主进程负责轮询后端 `/api/browser/status`、维护窗口显隐与动作，
 * 胶囊渲染进程只负责展示并通过 IPC 接收状态；两侧都从这里取类型。
 */

/** 与 `/api/browser/status` 里的 run 字段对齐。 */
export interface CapsuleRun {
  id: string
  name: string
  state: string
  reason: string
  pause_version: number
  station?: string
  indicator?: string
  step_label?: string
  pause_requested?: boolean
}

export type CapsuleAction = 'pause' | 'resume' | 'skip-station' | 'stop'

export interface CapsuleNotice {
  tone: 'info' | 'success' | 'error'
  text: string
}

/** 主进程推送给胶囊窗口的完整视图状态。 */
export interface CapsuleState {
  /** 是否有正在占用浏览器的运行（busy && run）。 */
  active: boolean
  run: CapsuleRun | null
  /** 是否处于瑞数 400 全局熔断。 */
  isFuse: boolean
  /** 已运行秒数；暂停/熔断时冻结，切换运行实例清零。 */
  elapsedSec: number
  /** 是否有胶囊操作正在等待后端响应。 */
  loading: boolean
  /** 最近一次操作的提示（错误/成功），由主进程定时清除。 */
  notice: CapsuleNotice | null
}

export interface CapsuleActionResult {
  ok: boolean
  message?: string
}
