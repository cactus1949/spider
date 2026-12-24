import { useCallback, useRef, useState } from 'react'
import { Alert, App as AntApp, Button, Modal, Space, Spin, Tag } from 'antd'
import {
  CheckCircleFilled,
  CloseCircleFilled,
  ExclamationCircleFilled,
  PlayCircleOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  UsbOutlined,
  WifiOutlined
} from '@ant-design/icons'
import { api, type PersonalEnvCheckItem, type PersonalEnvPreflightResult } from '../services/api'
import { runModeStore } from '../runMode'

function itemIcon(item: PersonalEnvCheckItem): JSX.Element {
  if (item.status === 'ok') return <CheckCircleFilled style={{ color: '#10b981', fontSize: 16 }} />
  if (item.status === 'error') return <CloseCircleFilled style={{ color: '#ef4444', fontSize: 16 }} />
  return <ExclamationCircleFilled style={{ color: '#f59e0b', fontSize: 16 }} />
}

function itemTag(status: PersonalEnvCheckItem['status']): JSX.Element {
  if (status === 'ok') return <Tag color="success" bordered={false} style={{ margin: 0 }}>已就绪</Tag>
  if (status === 'error') return <Tag color="error" bordered={false} style={{ margin: 0 }}>未就绪</Tag>
  return <Tag color="warning" bordered={false} style={{ margin: 0 }}>请确认</Tag>
}

function categoryIcon(key: string): JSX.Element {
  if (key === 'network') return <WifiOutlined style={{ color: '#2563eb' }} />
  if (key === 'ukey') return <UsbOutlined style={{ color: '#059669' }} />
  return <SafetyCertificateOutlined style={{ color: '#6366f1' }} />
}

export interface PersonalEnvCheckModalProps {
  open: boolean
  actionLabel: string
  hasPendingAction?: boolean
  checking: boolean
  result: PersonalEnvPreflightResult | null
  error: string
  onRecheck: () => void
  onCancel: () => void
  onProceed: () => void
}

export function PersonalEnvCheckModal({
  open,
  actionLabel,
  hasPendingAction = true,
  checking,
  result,
  error,
  onRecheck,
  onCancel,
  onProceed
}: PersonalEnvCheckModalProps): JSX.Element {
  const ready = Boolean(result && result.canAutoRun && !error)

  return (
    <Modal
      open={open}
      title={
        <Space size={8}>
          <SafetyCertificateOutlined style={{ color: ready ? '#10b981' : '#f59e0b' }} />
          <span>{hasPendingAction ? '执行前自检' : '环境自检'}</span>
        </Space>
      }
      onCancel={onCancel}
      width={440}
      centered
      maskClosable={false}
      destroyOnClose
      footer={
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
          <Button icon={<ReloadOutlined spin={checking} />} onClick={onRecheck} disabled={checking}>
            重检
          </Button>
          {hasPendingAction ? (
            <Space size={8}>
              <Button onClick={onCancel}>取消</Button>
              {ready ? (
                <Button type="primary" icon={<PlayCircleOutlined />} onClick={onProceed}>
                  {actionLabel}
                </Button>
              ) : (
                <Button
                  type="default"
                  danger={Boolean(result?.hasError)}
                  disabled={checking}
                  onClick={onProceed}
                >
                  忽略并继续
                </Button>
              )}
            </Space>
          ) : (
            <Button type="primary" onClick={onCancel}>完成</Button>
          )}
        </div>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 8 }}>
        {checking && !result ? (
          <div style={{ padding: '20px 0', textAlign: 'center', color: 'var(--app-text-muted, #6b7280)' }}>
            <Spin size="small" style={{ marginRight: 8 }} />
            检测网络与 U-Key…
          </div>
        ) : (
          <>
            {error && (
              <Alert type="error" showIcon message="检测失败" description={error} />
            )}
            {result && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {result.checks.map((item) => (
                  <div
                    key={item.key}
                    style={{
                      border: '1px solid var(--app-border, #e5e7eb)',
                      borderRadius: 10,
                      padding: '10px 12px',
                      background: 'var(--app-surface-subtle, #f8fafc)',
                      display: 'flex',
                      alignItems: 'flex-start',
                      gap: 10
                    }}
                  >
                    <span style={{ marginTop: 2, flexShrink: 0 }}>{itemIcon(item)}</span>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                        <Space size={6}>
                          {categoryIcon(item.key)}
                          <span style={{ fontWeight: 600, fontSize: 13 }}>{item.label}</span>
                        </Space>
                        {itemTag(item.status)}
                      </div>
                      <div style={{ fontSize: 12.5, color: 'var(--app-text-secondary, #4b5563)', marginTop: 4 }}>
                        {item.detail}
                      </div>
                      {item.hint && (
                        <div style={{ fontSize: 12, color: item.status === 'error' ? '#dc2626' : '#b45309', marginTop: 4 }}>
                          {item.hint}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </div>
    </Modal>
  )
}

/**
 * 个人单机执行前环境门禁 Hook：
 * - 公共值守模式：零延迟直接放行；
 * - 个人单机模式：自动快检网络与 U-Key，全绿直接放行不添堵，发现异常则弹检查弹窗供排查重检或强制放行。
 */
export function usePersonalPreflightGate(): {
  checking: boolean
  lastResult: PersonalEnvPreflightResult | null
  gateRun: (actionLabel: string, onProceed: () => void) => void
  openManualCheck: () => void
  silentProbe: () => Promise<void>
  preflightModal: JSX.Element
} {
  const { message } = AntApp.useApp()
  const [open, setOpen] = useState(false)
  const [actionLabel, setActionLabel] = useState('开始执行')
  const [hasPendingAction, setHasPendingAction] = useState(false)
  const [checking, setChecking] = useState(false)
  const [result, setResult] = useState<PersonalEnvPreflightResult | null>(null)
  const [error, setError] = useState('')
  const pendingActionRef = useRef<(() => void) | null>(null)

  const runProbe = useCallback(async (autoProceedIfReady: boolean): Promise<void> => {
    setChecking(true)
    setError('')
    try {
      const res = await api.checkPersonalEnv()
      setResult(res)
      if (autoProceedIfReady && res.canAutoRun) {
        const fn = pendingActionRef.current
        pendingActionRef.current = null
        setHasPendingAction(false)
        setOpen(false)
        message.success('本机环境检测通过（网络与 U-Key 就绪）')
        fn?.()
        return
      }
      setOpen(true)
    } catch (err: unknown) {
      setResult(null)
      setError(err instanceof Error ? err.message : '无法完成本机环境检测')
      setOpen(true)
    } finally {
      setChecking(false)
    }
  }, [message])

  const silentProbe = useCallback(async (): Promise<void> => {
    setChecking(true)
    setError('')
    try {
      const res = await api.checkPersonalEnv()
      setResult(res)
    } catch {
      // 静默探测失败不弹阻塞提示
    } finally {
      setChecking(false)
    }
  }, [])

  const gateRun = useCallback((label: string, onProceed: () => void): void => {
    if (runModeStore.get() !== 'personal') {
      onProceed()
      return
    }
    pendingActionRef.current = onProceed
    setHasPendingAction(true)
    setActionLabel(label || '开始执行')
    void runProbe(true)
  }, [runProbe])

  const openManualCheck = useCallback((): void => {
    pendingActionRef.current = null
    setHasPendingAction(false)
    setActionLabel('开始执行')
    setOpen(true)
    void runProbe(false)
  }, [runProbe])

  const handleProceed = useCallback((): void => {
    const fn = pendingActionRef.current
    pendingActionRef.current = null
    setHasPendingAction(false)
    setOpen(false)
    fn?.()
  }, [])

  const handleCancel = useCallback((): void => {
    pendingActionRef.current = null
    setHasPendingAction(false)
    setOpen(false)
  }, [])

  const preflightModal = (
    <PersonalEnvCheckModal
      open={open}
      actionLabel={actionLabel}
      hasPendingAction={hasPendingAction}
      checking={checking}
      result={result}
      error={error}
      onRecheck={() => { void runProbe(false) }}
      onCancel={handleCancel}
      onProceed={handleProceed}
    />
  )

  return { checking, lastResult: result, gateRun, openManualCheck, silentProbe, preflightModal }
}
