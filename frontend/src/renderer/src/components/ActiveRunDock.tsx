import { useEffect, useRef, useState } from 'react'
import type { CapsuleNotice, CapsuleRun } from '../../../shared/capsule.d.mts'
import './ActiveRunOverlay.css'

export type ActiveRunDockRun = CapsuleRun

export interface ActiveRunDockProps {
  run: ActiveRunDockRun
  loading: boolean
  isFuse?: boolean
  /** 浮窗模式：撑满独立置顶胶囊窗口，整条胶囊可拖拽，按钮与 actions 保持可点击。 */
  floating?: boolean
  /** 受控已运行秒数；不传时沿用组件内部计时（主窗口内使用）。 */
  elapsedSec?: number
  /** 操作结果提示；存在时覆盖副标题并按 tone 着色。 */
  notice?: CapsuleNotice | null
  onPause: () => void
  onResume: () => void
  onSkipStation?: () => void
  onStop: () => void
}

function formatElapsed(sec: number): string {
  const safe = Math.max(0, Math.floor(Number.isFinite(sec) ? sec : 0))
  const m = String(Math.floor(safe / 60)).padStart(2, '0')
  const s = String(safe % 60).padStart(2, '0')
  return `${m}:${s}`
}

function noticeTone(notice: CapsuleNotice | null | undefined): 'info' | 'success' | 'error' {
  if (notice?.tone === 'success' || notice?.tone === 'error' || notice?.tone === 'info') {
    return notice.tone
  }
  return 'info'
}

export function ActiveRunDock({
  run,
  loading,
  isFuse = false,
  floating = false,
  elapsedSec,
  notice = null,
  onPause,
  onResume,
  onSkipStation,
  onStop
}: ActiveRunDockProps): JSX.Element {
  const isPaused = run.state === 'paused'
  const isRunning = run.state === 'running'
  const controlledElapsed =
    typeof elapsedSec === 'number' && Number.isFinite(elapsedSec)
      ? Math.max(0, Math.floor(elapsedSec))
      : null
  const [internalElapsedSec, setInternalElapsedSec] = useState(0)
  const runIdRef = useRef(run.id)

  useEffect(() => {
    if (runIdRef.current !== run.id) {
      runIdRef.current = run.id
      setInternalElapsedSec(0)
    }
  }, [run.id])

  useEffect(() => {
    if (controlledElapsed !== null || !isRunning || isFuse) return
    const timer = window.setInterval(() => {
      setInternalElapsedSec((prev) => prev + 1)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [controlledElapsed, isRunning, isFuse])

  const shownElapsedSec = controlledElapsed ?? internalElapsedSec

  const detailParts = [run.station, run.indicator, run.step_label].filter(Boolean)
  const baseSubText = isFuse
    ? floating
      ? '已触发瑞数 400 保护，请切回主窗口查看诊断包'
      : '已触发瑞数 400 保护，请先查看上方诊断包'
    : isPaused
      ? run.reason || '已在安全点暂停，处理完专用浏览器后可继续'
      : detailParts.length > 0
        ? detailParts.join(' · ')
        : '正在执行自动采集流程…'

  const noticeText = notice && typeof notice.text === 'string' ? notice.text.trim() : ''
  const tone = noticeText ? noticeTone(notice) : null
  const subText = tone ? noticeText : baseSubText
  const subClass = tone ? `active-run-dock__sub active-run-dock__sub--${tone}` : 'active-run-dock__sub'

  const orbClass = isFuse
    ? 'active-run-dock__orb active-run-dock__orb--fuse'
    : isPaused
      ? 'active-run-dock__orb active-run-dock__orb--paused'
      : 'active-run-dock__orb'

  const badgeClass = isFuse
    ? 'active-run-dock__badge active-run-dock__badge--fuse'
    : isPaused
      ? 'active-run-dock__badge active-run-dock__badge--paused'
      : 'active-run-dock__badge'

  const badgeText = isFuse ? '瑞数 400 熔断' : isPaused ? '已暂停' : '自动运行中'
  const dockClass = floating ? 'active-run-dock active-run-dock--floating' : 'active-run-dock'

  return (
    <div className={dockClass} role="status" aria-live="polite">
      <div className={orbClass} aria-hidden="true">
        <svg className="active-run-dock__sparkle" viewBox="0 0 24 24" fill="currentColor">
          <path d="M12 2l2.1 6.4L20.5 10.5l-6.4 2.1L12 19l-2.1-6.4-6.4-2.1 6.4-2.1L12 2z" />
        </svg>
      </div>

      <div className="active-run-dock__info">
        <div className="active-run-dock__top">
          <span className={badgeClass}>{badgeText}</span>
          <span className="active-run-dock__name" title={run.name}>
            {run.name}
          </span>
          <span className="active-run-dock__timer">{formatElapsed(shownElapsedSec)}</span>
        </div>
        <div className={subClass} title={subText}>
          {subText}
        </div>
      </div>

      <div className="active-run-dock__actions">
        {isRunning && !isFuse && (
          <button
            type="button"
            className="active-run-dock__btn active-run-dock__btn--ghost"
            disabled={loading || Boolean(run.pause_requested)}
            onClick={onPause}
          >
            {run.pause_requested ? '暂停中…' : '暂停'}
          </button>
        )}
        {isPaused && !isFuse && (
          <>
            <button
              type="button"
              className="active-run-dock__btn active-run-dock__btn--primary"
              disabled={loading}
              onClick={onResume}
            >
              继续运行
            </button>
            {run.station && onSkipStation && (
              <button
                type="button"
                className="active-run-dock__btn active-run-dock__btn--ghost"
                disabled={loading}
                onClick={onSkipStation}
              >
                跳过本站
              </button>
            )}
          </>
        )}
        <button
          type="button"
          className="active-run-dock__btn active-run-dock__btn--danger"
          disabled={loading}
          onClick={onStop}
        >
          停止任务
        </button>
      </div>
    </div>
  )
}
