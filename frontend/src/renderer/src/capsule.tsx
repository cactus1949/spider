import { StrictMode, useCallback, useEffect, useState } from 'react'
import ReactDOM from 'react-dom/client'
import { ActiveRunDock } from './components/ActiveRunDock'
import type { CapsuleAction, CapsuleState } from '../../shared/capsule.d.mts'
import './capsule.css'

const INACTIVE_STATE: CapsuleState = {
  active: false,
  run: null,
  isFuse: false,
  elapsedSec: 0,
  loading: false,
  notice: null
}

/**
 * 独立置顶胶囊窗口（560x84 透明无边框）的极简渲染入口。
 *
 * 只做展示与动作转发：轮询后端、stop 确认弹窗、notice/loading 都由主进程负责，
 * 本页面不直接访问后端，也不引入 antd / global.css / HashRouter。
 */
function CapsuleApp(): JSX.Element | null {
  const [state, setState] = useState<CapsuleState | null>(null)

  useEffect(() => {
    let disposed = false
    let receivedPush = false
    // 先订阅再取初值：若两次 IPC 之间主进程已推送新状态，忽略较旧的初值
    const unsubscribe = window.api?.onCapsuleState?.((next) => {
      if (disposed) return
      receivedPush = true
      setState(next)
    })
    const initial = window.api?.getCapsuleState?.()
    if (initial) {
      void initial
        .then((next) => {
          if (disposed || receivedPush) return
          setState(next ?? INACTIVE_STATE)
        })
        .catch(() => {})
    }
    return () => {
      disposed = true
      unsubscribe?.()
    }
  }, [])

  const sendAction = useCallback((action: CapsuleAction): void => {
    // stop 的二次确认与所有网络请求都在主进程完成，这里只转发动作
    const pending = window.api?.sendCapsuleAction?.(action)
    if (pending) void pending.catch(() => {})
  }, [])

  if (!state || !state.active || !state.run) return null
  const { run } = state

  return (
    <div className="capsule-root">
      <ActiveRunDock
        floating
        run={run}
        isFuse={state.isFuse}
        elapsedSec={state.elapsedSec}
        loading={state.loading}
        notice={state.notice}
        onPause={() => sendAction('pause')}
        onResume={() => sendAction('resume')}
        onSkipStation={run.station ? () => sendAction('skip-station') : undefined}
        onStop={() => sendAction('stop')}
      />
    </div>
  )
}

ReactDOM.createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <CapsuleApp />
  </StrictMode>
)
