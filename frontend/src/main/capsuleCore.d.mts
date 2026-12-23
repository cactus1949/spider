import type { CapsuleAction, CapsuleNotice, CapsuleRun } from '../shared/capsule.d.mts'

export interface CapsuleSize {
  width: number
  height: number
}

export interface CapsuleWorkArea {
  x: number
  y: number
  width: number
  height: number
}

export interface CapsulePosition {
  x: number
  y: number
}

export interface CapsuleBounds extends CapsuleWorkArea {}

/** clampCapsuleBounds 接受的显示器输入：纯 workArea，或 Electron Display（可带主屏标记）。 */
export type CapsuleDisplayInput =
  | CapsuleWorkArea
  | { workArea: CapsuleWorkArea; primary?: boolean; isPrimary?: boolean }

export interface CapsuleStatus {
  active: boolean
  run: CapsuleRun | null
  isFuse: boolean
}

export interface CapsuleTimer {
  runId: string | null
  elapsedSec: number
}

export interface CapsuleVisibilityInput {
  enabled: boolean
  active: boolean
  mainFocused?: boolean
  mainVisible?: boolean
  mainMinimized?: boolean
}

export interface CapsuleConfig {
  enabled: boolean
  position: CapsulePosition | null
}

export interface CapsuleConfigInput {
  enabled?: boolean
  position?: CapsulePosition | null
  x?: number
  y?: number
}

export const CAPSULE_WIDTH: number
export const CAPSULE_HEIGHT: number
export const CAPSULE_DEFAULT_BOTTOM_GAP: number
export const CAPSULE_CONFIG_FILE: string

export function defaultCapsulePosition(
  workArea?: CapsuleWorkArea | null,
  size?: Partial<CapsuleSize> | null,
  bottomGap?: number
): CapsuleBounds

export function clampCapsuleBounds(
  saved: CapsulePosition | null | undefined,
  displays?: CapsuleDisplayInput | CapsuleDisplayInput[] | null,
  size?: Partial<CapsuleSize> | null
): CapsuleBounds

export function shouldShowCapsule(input: CapsuleVisibilityInput): boolean

export function extractCapsuleStatus(payload: unknown): CapsuleStatus

export function advanceCapsuleElapsed(
  previous: CapsuleTimer | null | undefined,
  status: { active?: boolean; run?: CapsuleRun | null; isFuse?: boolean },
  deltaSec?: number
): CapsuleTimer

export function isCapsuleAction(value: unknown): value is CapsuleAction
export function capsuleActionNotice(action: CapsuleAction): CapsuleNotice
export function capsuleActionNotice(action: string): CapsuleNotice | null

export function normalizeCapsuleConfig(raw: unknown): CapsuleConfig
export function readCapsuleConfig(filePath: string): CapsuleConfig
export function writeCapsuleConfig(filePath: string, config: CapsuleConfigInput): boolean
export function saveCapsulePosition(filePath: string, position: CapsulePosition | null | undefined): boolean
export function saveCapsuleEnabled(filePath: string, enabled: boolean): boolean
