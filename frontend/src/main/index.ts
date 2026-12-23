import { app, shell, BrowserWindow, ipcMain } from 'electron'
import { join } from 'path'
import { createTray, destroyTray } from './tray'
import { registerFileIpc } from './files'
import { startUpdater, manualCheck } from './updater'
import { startBackend, stopBackend, currentBackendBase, currentBackendDataDir, whenBackendPort } from './backend'
import { configureAppIdentity } from '../../release-channel.mjs'
import { getReleaseInfo, releaseIdentity } from './release'
import { registerVersionCenter } from './versionCenter'
import { initTaskCapsule, markTaskCapsuleQuitting } from './capsule'

let mainWindow: BrowserWindow | null = null
let isQuitting = false

function createWindow(): BrowserWindow {
  const win = new BrowserWindow({
    width: 1180,
    height: 760,
    minWidth: 1024,
    minHeight: 640,
    show: false,
    autoHideMenuBar: true,
    title: `${releaseIdentity.productName} · ${releaseIdentity.channelLabel}`,
    webPreferences: {
      preload: join(__dirname, '../preload/index.js'),
      sandbox: false,
      contextIsolation: true,
      nodeIntegration: false
    }
  })

  win.on('ready-to-show', () => win.show())
  win.on('page-title-updated', (event) => event.preventDefault())
  win.webContents.on('did-fail-load', (_e, code, desc, url) => {
    console.error('[renderer:did-fail-load]', { code, desc, url })
  })
  win.webContents.on('preload-error', (_e, preloadPath, err) => {
    console.error('[renderer:preload-error]', preloadPath, err)
  })
  win.webContents.on('render-process-gone', (_e, details) => {
    console.error('[renderer:gone]', details)
  })
  win.webContents.on('console-message', (_e, level, message, line, sourceId) => {
    if (level >= 2) console.error('[renderer:console]', { level, message, sourceId, line })
  })

  // 关闭按钮 → 隐藏到托盘，不退出
  win.on('close', (e) => {
    if (!isQuitting) {
      e.preventDefault()
      win.hide()
    }
  })

  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url)
    return { action: 'deny' }
  })

  if (process.env['ELECTRON_RENDERER_URL']) {
    win.loadURL(process.env['ELECTRON_RENDERER_URL'])
  } else {
    win.loadFile(join(__dirname, '../renderer/index.html'))
  }

  return win
}

function showMainWindow(): void {
  if (!mainWindow || mainWindow.isDestroyed()) return
  if (mainWindow.isMinimized()) mainWindow.restore()
  // 采集时 Playwright 会把 Chrome 带到前台。直接 show/focus 在 macOS 和 Windows 上
  // 经常只闪一下任务栏，窗口仍留在 Chrome 后面。先短暂置顶再取消，把前台抢回来。
  mainWindow.setAlwaysOnTop(true)
  mainWindow.show()
  mainWindow.moveTop()
  if (process.platform === 'darwin') app.focus({ steal: true })
  mainWindow.focus()
  setTimeout(() => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.setAlwaysOnTop(false)
  }, 200)
}

// 单实例锁：二次启动聚焦已有窗口
configureAppIdentity(app, releaseIdentity)
const gotLock = app.requestSingleInstanceLock()
if (!gotLock) {
  app.quit()
} else {
  app.on('second-instance', () => showMainWindow())

  app.whenReady().then(() => {
    if (process.platform === 'win32') {
      // Windows 桌面通知需要稳定的 AppUserModelId 才能正常归属到本应用。
      app.setAppUserModelId(releaseIdentity.aumid)
    }
    mainWindow = createWindow()
    registerFileIpc()
    registerVersionCenter()
    // 置顶悬浮胶囊：getter 保证 activate 重建主窗口后仍指向当前窗口。
    initTaskCapsule({ getMainWindow: () => mainWindow, isQuitting: () => isQuitting })

    // 启动采集后端服务
    startBackend(mainWindow)

    createTray({
      onShow: showMainWindow,
      onCheckUpdate: () => {
        showMainWindow()
        manualCheck(() => mainWindow)
      },
      onQuit: () => {
        isQuitting = true
        app.quit()
      }
    })

    ipcMain.handle('app:get-version', () => getReleaseInfo().version)
    ipcMain.handle('app:get-release-info', getReleaseInfo)
    ipcMain.handle('backend:get-base', async () => {
      await whenBackendPort()
      return currentBackendBase()
    })
    ipcMain.handle('app:get-data-dir', currentBackendDataDir)
    ipcMain.handle('window:raise', () => {
      showMainWindow()
      return true
    })
    ipcMain.on('window:minimize', () => mainWindow?.minimize())
    ipcMain.on('window:hide', () => mainWindow?.hide())

    startUpdater(() => mainWindow)

    app.on('activate', () => {
      // 悬浮胶囊也是独立 BrowserWindow，不能再用「所有窗口数为 0」判断主窗口是否被销毁。
      if (!mainWindow || mainWindow.isDestroyed()) {
        mainWindow = createWindow()
      } else {
        showMainWindow()
      }
    })
  })

  let backendStopped = false
  app.on('before-quit', (event) => {
    isQuitting = true
    if (backendStopped) {
      destroyTray()
      return
    }
    event.preventDefault()
    void stopBackend().finally(() => {
      backendStopped = true
      destroyTray()
      // 最终退出前清理胶囊的轮询/定时器并放行窗口关闭。
      markTaskCapsuleQuitting()
      app.quit()
    })
  })

  // 托盘常驻：所有窗口关闭也不退出（macOS 默认如此，Windows 需显式保留）
  app.on('window-all-closed', () => {
    // no-op：保持后台运行，由托盘菜单退出
  })
}
