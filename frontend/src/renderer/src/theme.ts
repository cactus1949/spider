import { theme as antdTheme, type ThemeConfig } from 'antd'

export type ThemeMode = 'light' | 'dark' | 'system'
export type GlobalComponentSize = 'small' | 'middle' | 'large'
export type RunGlowStyle = 'codex' | 'dingtalk' | 'twilight' | 'minimal'

export interface AppearanceConfig {
  mode: ThemeMode
  primaryColor: string
  componentSize: GlobalComponentSize
  fontSize: number
  runGlowEnabled: boolean
  runGlowStyle: RunGlowStyle
  /** 任务运行时是否在桌面顶层显示独立置顶胶囊（主窗口被浏览器遮挡时仍可见）。 */
  floatingCapsuleEnabled: boolean
}

export const APPEARANCE_STORAGE_KEY = 'spider-gd:appearance-v1'
export const RUN_GLOW_PREVIEW_EVENT = 'spider-gd:run-glow-preview'

export const DEFAULT_APPEARANCE: AppearanceConfig = {
  mode: 'light',
  primaryColor: '#1F5FFF',
  componentSize: 'middle',
  fontSize: 14,
  runGlowEnabled: true,
  runGlowStyle: 'codex',
  floatingCapsuleEnabled: true
}

export const RUN_GLOW_STYLE_OPTIONS: ReadonlyArray<{
  value: RunGlowStyle
  label: string
  swatches: readonly [string, string, string]
}> = [
  { value: 'codex', label: '极光幻彩', swatches: ['#0EA5E9', '#9333EA', '#EC4899'] },
  { value: 'dingtalk', label: '星云青蓝', swatches: ['#06B6D4', '#2563EB', '#10B981'] },
  { value: 'twilight', label: '暮光粉紫', swatches: ['#A855F7', '#EC4899', '#6366F1'] },
  { value: 'minimal', label: '极简细边', swatches: ['#0EA5E9', '#6366F1', '#22D3EE'] }
]

export function triggerRunGlowPreview(durationMs = 3500): void {
  if (typeof window === 'undefined') return
  window.dispatchEvent(new CustomEvent(RUN_GLOW_PREVIEW_EVENT, { detail: { durationMs } }))
}

export const PRIMARY_COLOR_PRESETS = [
  { name: '电光蓝', value: '#1F5FFF' },
  { name: '翡翠绿', value: '#10B981' },
  { name: '晴空青', value: '#0EA5E9' },
  { name: '星云紫', value: '#7C3AED' },
  { name: '琥珀橙', value: '#F59E0B' },
  { name: '朱砂红', value: '#E11D48' }
] as const

export const FONT_SIZE_OPTIONS = [12, 13, 14, 15, 16] as const

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}$/

function clampFontSize(val: unknown): number {
  const num = Number(val)
  if (!Number.isFinite(num)) return DEFAULT_APPEARANCE.fontSize
  return Math.max(12, Math.min(16, Math.round(num)))
}

function sanitizeAppearance(raw: Partial<AppearanceConfig> | null | undefined): AppearanceConfig {
  if (!raw || typeof raw !== 'object') return { ...DEFAULT_APPEARANCE }
  const mode: ThemeMode =
    raw.mode === 'light' || raw.mode === 'dark' || raw.mode === 'system'
      ? raw.mode
      : DEFAULT_APPEARANCE.mode
  const primaryColor =
    typeof raw.primaryColor === 'string' && HEX_COLOR_RE.test(raw.primaryColor.trim())
      ? raw.primaryColor.trim().toUpperCase()
      : DEFAULT_APPEARANCE.primaryColor
  const componentSize: GlobalComponentSize =
    raw.componentSize === 'small' || raw.componentSize === 'middle' || raw.componentSize === 'large'
      ? raw.componentSize
      : DEFAULT_APPEARANCE.componentSize
  const fontSize = clampFontSize(raw.fontSize)
  const runGlowEnabled =
    typeof raw.runGlowEnabled === 'boolean'
      ? raw.runGlowEnabled
      : DEFAULT_APPEARANCE.runGlowEnabled
  const runGlowStyle: RunGlowStyle =
    raw.runGlowStyle === 'codex' ||
    raw.runGlowStyle === 'dingtalk' ||
    raw.runGlowStyle === 'twilight' ||
    raw.runGlowStyle === 'minimal'
      ? raw.runGlowStyle
      : DEFAULT_APPEARANCE.runGlowStyle
  // 旧版本 localStorage 没有该字段：缺失/非法时回落到默认 true（不更换 storage key）
  const floatingCapsuleEnabled =
    typeof raw.floatingCapsuleEnabled === 'boolean'
      ? raw.floatingCapsuleEnabled
      : DEFAULT_APPEARANCE.floatingCapsuleEnabled
  return {
    mode,
    primaryColor,
    componentSize,
    fontSize,
    runGlowEnabled,
    runGlowStyle,
    floatingCapsuleEnabled
  }
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = HEX_COLOR_RE.test(hex) ? hex : DEFAULT_APPEARANCE.primaryColor
  const r = parseInt(clean.slice(1, 3), 16)
  const g = parseInt(clean.slice(3, 5), 16)
  const b = parseInt(clean.slice(5, 7), 16)
  return `rgba(${r}, ${g}, ${b}, ${alpha})`
}

export function resolveThemeMode(mode: ThemeMode): 'light' | 'dark' {
  if (mode === 'light' || mode === 'dark') return mode
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
  }
  return 'light'
}

export function applyAppearanceToDom(cfg: AppearanceConfig, resolvedMode: 'light' | 'dark'): void {
  if (typeof document === 'undefined') return
  const root = document.documentElement
  root.dataset.theme = resolvedMode
  root.dataset.uiSize = cfg.componentSize
  root.style.setProperty('--app-primary', cfg.primaryColor)
  root.style.setProperty('--app-primary-soft', hexToRgba(cfg.primaryColor, resolvedMode === 'dark' ? 0.22 : 0.1))
  root.style.setProperty('--app-primary-border', hexToRgba(cfg.primaryColor, resolvedMode === 'dark' ? 0.48 : 0.28))
  root.style.setProperty('--app-font-size', `${cfg.fontSize}px`)
}

export function buildAntdTheme(cfg: AppearanceConfig, resolvedMode: 'light' | 'dark'): ThemeConfig {
  const isDark = resolvedMode === 'dark'
  return {
    algorithm: isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      colorPrimary: cfg.primaryColor,
      colorSuccess: '#10B981',
      colorWarning: '#F59E0B',
      colorError: '#EF4444',
      colorBgLayout: isDark ? '#111418' : '#F5F6F4',
      colorBgContainer: isDark ? '#191D24' : '#FFFFFF',
      colorBgElevated: isDark ? '#202630' : '#FFFFFF',
      borderRadius: 10,
      fontSize: cfg.fontSize,
      fontFamily:
        "'Noto Sans SC', system-ui, -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif"
    },
    components: {
      Layout: {
        siderBg: isDark ? '#0E1116' : '#FFFFFF',
        lightSiderBg: '#FFFFFF',
        headerBg: isDark ? '#161A20' : '#FFFFFF',
        headerHeight: 48,
        headerPadding: '0 20px'
      },
      Menu: {
        itemBg: '#FFFFFF',
        itemSelectedBg: hexToRgba(cfg.primaryColor, 0.11),
        itemSelectedColor: cfg.primaryColor,
        darkItemBg: '#0E1116',
        darkItemSelectedBg: cfg.primaryColor
      }
    }
  }
}

type Listener = (cfg: AppearanceConfig) => void

let currentConfig: AppearanceConfig = loadStoredAppearance()
const listeners = new Set<Listener>()

function loadStoredAppearance(): AppearanceConfig {
  try {
    if (typeof window === 'undefined' || !window.localStorage) {
      return { ...DEFAULT_APPEARANCE }
    }
    const raw = window.localStorage.getItem(APPEARANCE_STORAGE_KEY)
    if (!raw) return { ...DEFAULT_APPEARANCE }
    return sanitizeAppearance(JSON.parse(raw) as Partial<AppearanceConfig>)
  } catch {
    return { ...DEFAULT_APPEARANCE }
  }
}

function saveStoredAppearance(cfg: AppearanceConfig): void {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      window.localStorage.setItem(APPEARANCE_STORAGE_KEY, JSON.stringify(cfg))
    }
  } catch {
    // ignore storage quota errors
  }
}

export const appearanceStore = {
  get(): AppearanceConfig {
    return currentConfig
  },
  set(partial: Partial<AppearanceConfig>): AppearanceConfig {
    currentConfig = sanitizeAppearance({ ...currentConfig, ...partial })
    saveStoredAppearance(currentConfig)
    applyAppearanceToDom(currentConfig, resolveThemeMode(currentConfig.mode))
    for (const fn of listeners) fn(currentConfig)
    return currentConfig
  },
  reset(): AppearanceConfig {
    return this.set(DEFAULT_APPEARANCE)
  },
  subscribe(listener: Listener): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  }
}

export const theme: ThemeConfig = buildAntdTheme(DEFAULT_APPEARANCE, 'light')
