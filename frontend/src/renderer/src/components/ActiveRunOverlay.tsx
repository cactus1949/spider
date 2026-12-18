import { useEffect, useRef, useState } from 'react'
import {
  appearanceStore,
  resolveThemeMode,
  RUN_GLOW_PREVIEW_EVENT,
  type AppearanceConfig,
  type RunGlowStyle
} from '../theme'
import './ActiveRunOverlay.css'

export type OverlayMode = 'idle' | 'running' | 'paused' | 'fuse'

type Rgb = readonly [number, number, number]

const STYLE_PALETTES: Record<RunGlowStyle, readonly Rgb[]> = {
  codex: [
    [14, 165, 233],
    [79, 70, 229],
    [147, 51, 234],
    [236, 72, 153],
    [56, 189, 248],
    [124, 58, 237]
  ],
  dingtalk: [
    [6, 182, 212],
    [37, 99, 235],
    [14, 165, 233],
    [16, 185, 129],
    [79, 70, 229],
    [56, 189, 248]
  ],
  twilight: [
    [168, 85, 247],
    [236, 72, 153],
    [99, 102, 241],
    [192, 132, 252],
    [59, 130, 246],
    [244, 114, 182]
  ],
  minimal: [
    [14, 165, 233],
    [99, 102, 241],
    [139, 92, 246],
    [56, 189, 248],
    [79, 70, 229],
    [34, 211, 238]
  ]
}

const FUSE_PALETTE: readonly Rgb[] = [
  [239, 68, 68],
  [225, 29, 72],
  [249, 115, 22],
  [220, 38, 38],
  [244, 63, 94],
  [239, 68, 68]
]

function mixRgb(a: Rgb, b: Rgb, f: number): Rgb {
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f)
  ]
}

function rgbaStr(rgb: Rgb, a: number): string {
  return `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${a})`
}

function smoothstep(x: number): number {
  const c = Math.max(0, Math.min(1, x))
  return c * c * (3 - 2 * c)
}

function perimPointWithAngle(t: number, w: number, h: number): [number, number, number] {
  const total = 2 * (w + h)
  const d = (((t % 1) + 1) % 1) * total
  const span = Math.min(84, w * 0.25, h * 0.25)
  let x = 0
  let y = 0
  let ang = 0
  if (d < w) {
    x = d
    y = 0
    ang = 0
    if (d < span) ang = -Math.PI * 0.25 * (1 - smoothstep(d / span))
    else if (w - d < span) ang = Math.PI * 0.25 * (1 - smoothstep((w - d) / span))
  } else if (d < w + h) {
    const s = d - w
    x = w
    y = s
    ang = Math.PI * 0.5
    if (s < span) ang = Math.PI * 0.5 - Math.PI * 0.25 * (1 - smoothstep(s / span))
    else if (h - s < span) ang = Math.PI * 0.5 + Math.PI * 0.25 * (1 - smoothstep((h - s) / span))
  } else if (d < 2 * w + h) {
    const s = d - w - h
    x = w - s
    y = h
    ang = Math.PI
    if (s < span) ang = Math.PI - Math.PI * 0.25 * (1 - smoothstep(s / span))
    else if (w - s < span) ang = Math.PI + Math.PI * 0.25 * (1 - smoothstep((w - s) / span))
  } else {
    const s = d - 2 * w - h
    x = 0
    y = h - s
    ang = Math.PI * 1.5
    if (s < span) ang = Math.PI * 1.5 - Math.PI * 0.25 * (1 - smoothstep(s / span))
    else if (h - s < span) ang = Math.PI * 1.5 + Math.PI * 0.25 * (1 - smoothstep((h - s) / span))
  }
  return [x, y, ang]
}

function roundedRectPath(
  c: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number
): void {
  const rad = Math.min(r, w / 2, h / 2)
  c.beginPath()
  c.moveTo(x + rad, y)
  c.arcTo(x + w, y, x + w, y + h, rad)
  c.arcTo(x + w, y + h, x, y + h, rad)
  c.arcTo(x, y + h, x, y, rad)
  c.arcTo(x, y, x + w, y, rad)
  c.closePath()
}

export default function ActiveRunOverlay({ mode }: { mode: OverlayMode }): JSX.Element | null {
  const [appearance, setAppearance] = useState<AppearanceConfig>(() => appearanceStore.get())
  const [resolvedTheme, setResolvedTheme] = useState<'light' | 'dark'>(() =>
    resolveThemeMode(appearanceStore.get().mode)
  )
  const [previewing, setPreviewing] = useState(false)
  const previewTimerRef = useRef<number | null>(null)
  const canvasRef = useRef<HTMLCanvasElement | null>(null)

  const stateRef = useRef({
    mode: mode as OverlayMode,
    enabled: appearance.runGlowEnabled,
    style: appearance.runGlowStyle as RunGlowStyle,
    isLight: resolvedTheme === 'light',
    animTime: 0,
    curSpeed: 1,
    curFuse: 0,
    curAlpha: 0,
    curIntensity: 1
  })

  useEffect(() => {
    const unsub = appearanceStore.subscribe((next) => {
      setAppearance(next)
      setResolvedTheme(resolveThemeMode(next.mode))
    })
    return unsub
  }, [])

  useEffect(() => {
    if (appearance.mode !== 'system' || typeof window === 'undefined' || !window.matchMedia) {
      setResolvedTheme(resolveThemeMode(appearance.mode))
      return
    }
    const mq = window.matchMedia('(prefers-color-scheme: dark)')
    const onChange = (): void => setResolvedTheme(mq.matches ? 'dark' : 'light')
    onChange()
    mq.addEventListener?.('change', onChange)
    return () => mq.removeEventListener?.('change', onChange)
  }, [appearance.mode])

  useEffect(() => {
    const onPreview = (ev: Event): void => {
      const detail = (ev as CustomEvent<{ durationMs?: number }>).detail
      const durationMs = Math.max(1200, Math.min(8000, Number(detail?.durationMs) || 3500))
      setPreviewing(true)
      if (previewTimerRef.current !== null) window.clearTimeout(previewTimerRef.current)
      previewTimerRef.current = window.setTimeout(() => {
        setPreviewing(false)
        previewTimerRef.current = null
      }, durationMs)
    }
    window.addEventListener(RUN_GLOW_PREVIEW_EVENT, onPreview)
    return () => {
      window.removeEventListener(RUN_GLOW_PREVIEW_EVENT, onPreview)
      if (previewTimerRef.current !== null) window.clearTimeout(previewTimerRef.current)
    }
  }, [])

  const effectiveMode: OverlayMode = mode !== 'idle' ? mode : previewing ? 'running' : 'idle'
  const shouldRender = appearance.runGlowEnabled && effectiveMode !== 'idle'

  stateRef.current.mode = effectiveMode
  stateRef.current.enabled = appearance.runGlowEnabled
  stateRef.current.style = appearance.runGlowStyle
  stateRef.current.isLight = resolvedTheme === 'light'

  useEffect(() => {
    if (!shouldRender) {
      stateRef.current.curAlpha = 0
      return
    }
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return
    const off = document.createElement('canvas')
    const octx = off.getContext('2d')
    if (!octx) return

    const reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let rafId = 0
    let lastTs = performance.now()

    const renderFrame = (now: number): void => {
      const dt = Math.min((now - lastTs) * 0.001, 0.05)
      lastTs = now

      const st = stateRef.current
      const w = window.innerWidth
      const h = window.innerHeight
      if (w < 10 || h < 10) {
        rafId = window.requestAnimationFrame(renderFrame)
        return
      }

      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const pw = Math.floor(w * dpr)
      const ph = Math.floor(h * dpr)
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw
        canvas.height = ph
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      }
      if (off.width !== pw || off.height !== ph) {
        off.width = pw
        off.height = ph
        octx.setTransform(dpr, 0, 0, dpr, 0, 0)
      }

      // 暂停时保持当前色系、平滑减速定格；400 熔断平滑过渡为赤红警示光
      const targetSpeed =
        reducedMotion || !st.enabled || st.mode === 'idle' || st.mode === 'paused'
          ? 0.0
          : st.mode === 'fuse'
            ? 1.35
            : 1.0
      const targetFuse = st.mode === 'fuse' ? 1.0 : 0.0
      const targetInt = st.mode === 'paused' ? 0.8 : st.mode === 'fuse' ? 1.12 : 1.0
      const targetAlpha = st.enabled && st.mode !== 'idle' ? 1.0 : 0.0

      const k = Math.min(1, dt * 6.0)
      st.curSpeed += (targetSpeed - st.curSpeed) * k
      st.curFuse += (targetFuse - st.curFuse) * k
      st.curIntensity += (targetInt - st.curIntensity) * k
      st.curAlpha += (targetAlpha - st.curAlpha) * k
      st.animTime += dt * st.curSpeed

      ctx.clearRect(0, 0, w, h)
      if (st.curAlpha <= 0.004 && targetAlpha === 0) {
        return
      }

      const t = st.animTime
      const isMinimal = st.style === 'minimal' && st.curFuse < 0.2
      const baseColors = STYLE_PALETTES[st.style] || STYLE_PALETTES.codex
      const count = baseColors.length
      const colors = baseColors.map((c, i) => mixRgb(c, FUSE_PALETTE[i], st.curFuse))
      const breathe = 0.9 + (0.14 + st.curFuse * 0.14) * Math.sin(t * (1.8 + st.curFuse * 1.8))
      const cx = w / 2
      const cy = h / 2

      if (!isMinimal) {
        octx.clearRect(0, 0, w, h)
        octx.save()
        roundedRectPath(octx, 0, 0, w, h, 0)
        octx.clip()

        // 底层连续柔色幕布，保证四边无暗断层
        const baseConic = octx.createConicGradient(t * 0.42, cx, cy)
        colors.forEach((c, idx) =>
          baseConic.addColorStop(idx / count, rgbaStr(c, st.isLight ? 0.42 : 0.48))
        )
        baseConic.addColorStop(1, rgbaStr(colors[0], st.isLight ? 0.42 : 0.48))
        octx.fillStyle = baseConic
        octx.fillRect(0, 0, w, h)

        // 6 条拉长柔雾椭圆丝带沿四边舒展流淌（平滑弯折过四角，无颗粒无白点）
        octx.globalCompositeOperation = st.isLight ? 'source-over' : 'screen'
        for (let i = 0; i < count; i++) {
          const dir = i % 2 === 0 ? 1 : -0.62
          const phase = (((t * 0.052 * dir + i / count) % 1) + 1) % 1
          const [px, py, ang] = perimPointWithAngle(phase, w, h)
          const minorR = (72 + 18 * Math.sin(t * 1.3 + i * 1.6)) * breathe
          const stretch = 3.0

          octx.save()
          octx.translate(px, py)
          octx.rotate(ang)
          octx.scale(stretch, 1.0)
          const col = colors[i]
          const grad = octx.createRadialGradient(0, 0, 0, 0, 0, minorR)
          grad.addColorStop(0.0, rgbaStr(col, st.isLight ? 0.56 : 0.66))
          grad.addColorStop(0.42, rgbaStr(col, st.isLight ? 0.36 : 0.42))
          grad.addColorStop(0.76, rgbaStr(col, st.isLight ? 0.14 : 0.16))
          grad.addColorStop(1.0, rgbaStr(col, 0))
          octx.fillStyle = grad
          octx.beginPath()
          octx.arc(0, 0, minorR, 0, Math.PI * 2)
          octx.fill()
          octx.restore()
        }

        // 中央高斯柔羽化挖空，内容区完全通透
        octx.globalCompositeOperation = 'destination-out'
        const inset = (st.isLight ? 18 : 22) + 4 * Math.sin(t * 1.2)
        octx.filter = 'blur(26px)'
        octx.fillStyle = '#000'
        roundedRectPath(octx, inset, inset, w - inset * 2, h - inset * 2, 12)
        octx.fill()
        octx.filter = 'none'
        octx.restore()

        ctx.save()
        ctx.globalAlpha = (st.isLight ? 0.9 : 0.94) * st.curIntensity * st.curAlpha
        ctx.drawImage(off, 0, 0, w, h)
        ctx.restore()
      }

      // 柔和外晕 + 清晰玻璃边缘线
      ctx.save()
      const rimConic = ctx.createConicGradient(t * 0.72, cx, cy)
      colors.forEach((c, idx) => rimConic.addColorStop(idx / count, rgbaStr(c, 1)))
      rimConic.addColorStop(1, rgbaStr(colors[0], 1))

      if (!isMinimal) {
        ctx.save()
        ctx.globalAlpha = (st.isLight ? 0.68 : 0.78) * st.curIntensity * st.curAlpha
        ctx.filter = 'blur(7px)'
        ctx.strokeStyle = rimConic
        ctx.lineWidth = 7
        ctx.strokeRect(2, 2, w - 4, h - 4)
        ctx.restore()
      }

      ctx.globalAlpha = (st.isLight ? 0.9 : 0.95) * st.curIntensity * st.curAlpha
      ctx.strokeStyle = rimConic
      ctx.lineWidth = isMinimal ? 2.4 : 2.8
      ctx.strokeRect(1.4, 1.4, w - 2.8, h - 2.8)
      ctx.restore()

      rafId = window.requestAnimationFrame(renderFrame)
    }

    rafId = window.requestAnimationFrame(renderFrame)
    return () => {
      window.cancelAnimationFrame(rafId)
    }
  }, [shouldRender])

  if (!shouldRender) return null

  return (
    <div className="active-run-overlay" aria-hidden="true">
      <canvas ref={canvasRef} className="active-run-overlay__canvas" />
    </div>
  )
}

export interface ActiveRunDockRun {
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

export interface ActiveRunDockProps {
  run: ActiveRunDockRun
  loading: boolean
  isFuse?: boolean
  onPause: () => void
  onResume: () => void
  onSkipStation?: () => void
  onStop: () => void
}

function formatElapsed(sec: number): string {
  const m = String(Math.floor(sec / 60)).padStart(2, '0')
  const s = String(sec % 60).padStart(2, '0')
  return `${m}:${s}`
}

export function ActiveRunDock({
  run,
  loading,
  isFuse = false,
  onPause,
  onResume,
  onSkipStation,
  onStop
}: ActiveRunDockProps): JSX.Element {
  const isPaused = run.state === 'paused'
  const isRunning = run.state === 'running'
  const [elapsedSec, setElapsedSec] = useState(0)
  const runIdRef = useRef(run.id)

  useEffect(() => {
    if (runIdRef.current !== run.id) {
      runIdRef.current = run.id
      setElapsedSec(0)
    }
  }, [run.id])

  useEffect(() => {
    if (!isRunning || isFuse) return
    const timer = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1)
    }, 1000)
    return () => window.clearInterval(timer)
  }, [isRunning, isFuse])

  const detailParts = [run.station, run.indicator, run.step_label].filter(Boolean)
  const subText = isFuse
    ? '已触发瑞数 400 保护，请先查看上方诊断包'
    : isPaused
      ? run.reason || '已在安全点暂停，处理完专用浏览器后可继续'
      : detailParts.length > 0
        ? detailParts.join(' · ')
        : '正在执行自动采集流程…'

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

  return (
    <div className="active-run-dock" role="status" aria-live="polite">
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
          <span className="active-run-dock__timer">{formatElapsed(elapsedSec)}</span>
        </div>
        <div className="active-run-dock__sub" title={subText}>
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
