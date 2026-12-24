import { useCallback, useEffect, useState } from 'react'
import { settingsStore } from './services/api'

export type RunMode = 'workstation' | 'personal'

const STORAGE_KEY = 'spider-gd:run-mode-v1'

function readCachedMode(): RunMode {
  try {
    const raw = (window.localStorage.getItem(STORAGE_KEY) || '').trim().toLowerCase()
    if (raw === 'personal') return 'personal'
  } catch {
    // ignore storage errors
  }
  return 'workstation'
}

function writeCachedMode(mode: RunMode): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, mode)
  } catch {
    // ignore storage errors
  }
}

let currentMode: RunMode = readCachedMode()
let syncedOnce = false
const listeners = new Set<(mode: RunMode) => void>()

function emit(next: RunMode): void {
  if (next === currentMode) return
  currentMode = next
  writeCachedMode(next)
  listeners.forEach((fn) => {
    try {
      fn(next)
    } catch {
      // ignore subscriber error
    }
  })
}

export function resolveRunModeFromSettings(settings: Record<string, string> | null | undefined): RunMode {
  const raw = String(settings?.runModePreset || '').trim().toLowerCase()
  return raw === 'personal' ? 'personal' : 'workstation'
}

export const runModeStore = {
  get(): RunMode {
    return currentMode
  },
  subscribe(listener: (mode: RunMode) => void): () => void {
    listeners.add(listener)
    return () => {
      listeners.delete(listener)
    }
  },
  syncFromSettings(settings: Record<string, string> | null | undefined): RunMode {
    const next = resolveRunModeFromSettings(settings)
    syncedOnce = true
    emit(next)
    return next
  },
  async loadFromBackend(force = false): Promise<RunMode> {
    if (syncedOnce && !force) return currentMode
    try {
      const settings = await (force ? settingsStore.reload() : settingsStore.load())
      return this.syncFromSettings(settings)
    } catch {
      return currentMode
    }
  },
  async switchMode(mode: RunMode): Promise<RunMode> {
    const isPersonal = mode === 'personal'
    const payload: Record<string, string> = isPersonal
      ? {
          runModePreset: 'personal',
          autoScheduleEnabled: 'false',
          dualNicEnabled: 'false',
          dataUploadEnabled: 'false'
        }
      : {
          runModePreset: 'workstation',
          autoScheduleEnabled: 'true',
          dualNicEnabled: 'true',
          dataUploadEnabled: 'true'
        }
    await settingsStore.save(payload)
    await settingsStore.reload().catch(() => {})
    syncedOnce = true
    emit(mode)
    window.dispatchEvent(new Event('settings-updated'))
    return mode
  }
}

export function useRunMode(): {
  runMode: RunMode
  isPersonal: boolean
  isWorkstation: boolean
  switching: boolean
  switchRunMode: (mode: RunMode) => Promise<void>
} {
  const [runMode, setRunMode] = useState<RunMode>(() => runModeStore.get())
  const [switching, setSwitching] = useState(false)

  useEffect(() => {
    const unsub = runModeStore.subscribe(setRunMode)
    void runModeStore.loadFromBackend()
    const onSettingsUpdated = (): void => {
      void runModeStore.loadFromBackend(true)
    }
    window.addEventListener('settings-updated', onSettingsUpdated)
    window.addEventListener('settings-imported', onSettingsUpdated)
    return () => {
      unsub()
      window.removeEventListener('settings-updated', onSettingsUpdated)
      window.removeEventListener('settings-imported', onSettingsUpdated)
    }
  }, [])

  const switchRunMode = useCallback(async (mode: RunMode): Promise<void> => {
    setSwitching(true)
    try {
      await runModeStore.switchMode(mode)
    } finally {
      setSwitching(false)
    }
  }, [])

  return {
    runMode,
    isPersonal: runMode === 'personal',
    isWorkstation: runMode === 'workstation',
    switching,
    switchRunMode
  }
}
