import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Button, Popover, Space } from 'antd'
import {
  ApiOutlined,
  CheckCircleFilled,
  CloseCircleFilled,
  ExclamationCircleFilled,
  GlobalOutlined,
  HddOutlined,
  ReloadOutlined,
  SettingOutlined,
  UsbOutlined,
  WifiOutlined
} from '@ant-design/icons'
import { api, type Health, type HealthCheck } from '../services/api'

type Status = 'ok' | 'warn' | 'err' | 'unknown'

function findCheck(health: Health | null, exactModule: string, fallbacks: string[] = []): HealthCheck | undefined {
  if (!health?.checks?.length) return undefined
  const exact = health.checks.find((x) => (x.module || '').toLowerCase() === exactModule)
  if (exact) return exact
  if (!fallbacks.length) return undefined
  return health.checks.find((x) => {
    const mod = (x.module || '').toLowerCase()
    return fallbacks.some((k) => mod === k)
  })
}

function checkStatus(health: Health | null, exactModule: string, fallbacks: string[] = []): Status {
  if (!health) return 'unknown'
  const c = findCheck(health, exactModule, fallbacks)
  if (!c) return 'unknown'
  const s = (c.status || '').toLowerCase()
  if (s === 'ok' || s === 'healthy' || s === 'up') return 'ok'
  if (s === 'warn' || s === 'warning' || s === 'degraded') return 'warn'
  return 'err'
}

function checkMessage(health: Health | null, exactModule: string, label: string, fallbacks: string[] = []): string {
  if (!health) return `${label}等待检测…`
  const c = findCheck(health, exactModule, fallbacks)
  if (!c) return `${label}未上报`
  return c.message || (checkStatus(health, exactModule, fallbacks) === 'ok' ? `${label}正常` : `${label}异常`)
}

const DOT_COLOR: Record<Status, string> = {
  ok: '#10b981',
  warn: '#f59e0b',
  err: '#ef4444',
  unknown: '#94a3b8'
}

function StatusIcon({ status }: { status: Status }): JSX.Element {
  if (status === 'ok') return <CheckCircleFilled style={{ color: DOT_COLOR.ok, fontSize: 13 }} />
  if (status === 'warn') return <ExclamationCircleFilled style={{ color: DOT_COLOR.warn, fontSize: 13 }} />
  if (status === 'err') return <CloseCircleFilled style={{ color: DOT_COLOR.err, fontSize: 13 }} />
  return <span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: DOT_COLOR.unknown }} />
}

export default function HealthIndicators(): JSX.Element {
  const navigate = useNavigate()
  const [health, setHealth] = useState<Health | null>(null)
  const [online, setOnline] = useState(false)
  const [checkedOnce, setCheckedOnce] = useState(false)
  const [currentWifi, setCurrentWifi] = useState('')
  const [wifiConnected, setWifiConnected] = useState(false)
  const [wifiMeta, setWifiMeta] = useState('')
  const [wifiError, setWifiError] = useState('')
  const [refreshing, setRefreshing] = useState(false)
  const [popoverOpen, setPopoverOpen] = useState(false)

  const applyWifiRes = (val: { ssid?: string; connected?: boolean; privacy_redacted?: boolean; ip?: string; interface?: string; error?: string }): void => {
    const ssid = val.ssid || ''
    setCurrentWifi(ssid)
    setWifiConnected(Boolean(ssid || val.connected))
    if (!ssid && val.connected) {
      const parts = [val.interface, val.ip].filter(Boolean).join(' · ')
      setWifiMeta(
        val.privacy_redacted
          ? `已连接${parts ? `（${parts}）` : ''}，macOS 隐私已隐藏名称`
          : `已连接${parts ? `（${parts}）` : ''}`
      )
    } else {
      setWifiMeta('')
    }
    setWifiError(val.error || '')
  }

  const refresh = useCallback(async () => {
    setRefreshing(true)
    try {
      const [hRes, wRes] = await Promise.allSettled([api.health(), api.currentWifi()])
      if (hRes.status === 'fulfilled') {
        setHealth(hRes.value)
        setOnline(true)
      } else {
        setHealth(null)
        setOnline(false)
      }
      if (wRes.status === 'fulfilled') {
        applyWifiRes(wRes.value)
      } else {
        setCurrentWifi('')
        setWifiConnected(false)
        setWifiMeta('')
        setWifiError('无法读取当前 Wi-Fi')
      }
    } finally {
      setCheckedOnce(true)
      setRefreshing(false)
    }
  }, [])

  useEffect(() => {
    let alive = true
    const tick = async (): Promise<void> => {
      const [hRes, wRes] = await Promise.allSettled([api.health(), api.currentWifi()])
      if (!alive) return
      if (hRes.status === 'fulfilled') {
        setHealth(hRes.value)
        setOnline(true)
      } else {
        setHealth(null)
        setOnline(false)
      }
      if (wRes.status === 'fulfilled') {
        applyWifiRes(wRes.value)
      } else {
        setCurrentWifi('')
        setWifiConnected(false)
        setWifiMeta('')
        setWifiError('无法读取当前 Wi-Fi')
      }
      setCheckedOnce(true)
    }
    void tick()
    const timer = window.setInterval(() => { void tick() }, 15000)
    const onSettingsUpdated = (): void => { void tick() }
    window.addEventListener('settings-updated', onSettingsUpdated)
    return () => {
      alive = false
      window.clearInterval(timer)
      window.removeEventListener('settings-updated', onSettingsUpdated)
    }
  }, [])

  const svc: Status = !checkedOnce ? 'unknown' : online ? 'ok' : 'err'
  const ukey: Status = online ? checkStatus(health, 'ukey') : 'unknown'
  const net: Status = online ? checkStatus(health, 'network') : 'unknown'
  const wan: Status = online ? checkStatus(health, 'wan', ['internet']) : 'unknown'
  const disk: Status = online ? checkStatus(health, 'disk') : 'unknown'
  const wifiStatus: Status = !checkedOnce ? 'unknown' : wifiConnected ? 'ok' : (wifiError ? 'warn' : 'unknown')

  const rows: Array<{ key: string; label: string; icon: JSX.Element; status: Status; detail: string }> = [
    {
      key: 'svc',
      label: '采集服务',
      icon: <ApiOutlined />,
      status: svc,
      detail: !checkedOnce ? '正在连接…' : online ? '本地服务运行正常' : '采集服务离线或正在启动'
    },
    {
      key: 'wifi',
      label: '当前 Wi-Fi',
      icon: <WifiOutlined />,
      status: wifiStatus,
      detail: currentWifi || wifiMeta || (wifiError || (checkedOnce ? '未连接无线热点（纯有线或待切换）' : '检测中…'))
    },
    {
      key: 'network',
      label: '电力专网',
      icon: <WifiOutlined />,
      status: net,
      detail: checkMessage(health, 'network', '电力专网')
    },
    {
      key: 'wan',
      label: '办公外网',
      icon: <GlobalOutlined />,
      status: wan,
      detail: checkMessage(health, 'wan', '办公外网', ['internet'])
    },
    {
      key: 'ukey',
      label: 'U-Key',
      icon: <UsbOutlined />,
      status: ukey,
      detail: checkMessage(health, 'ukey', 'U-Key')
    },
    ...(findCheck(health, 'disk')
      ? [{
          key: 'disk',
          label: '磁盘空间',
          icon: <HddOutlined />,
          status: disk,
          detail: checkMessage(health, 'disk', '磁盘空间')
        }]
      : [])
  ]

  let pillStatus: Status = 'unknown'
  let pillLabel = '正在检测环境…'
  if (checkedOnce) {
    if (!online) {
      pillStatus = 'err'
      pillLabel = '采集服务离线'
    } else {
      const hardErrors = [ukey, net, disk].filter((s) => s === 'err').length
      const softWarns = [ukey, net, wan, disk].filter((s) => s === 'warn').length + (wan === 'err' ? 1 : 0)
      if (hardErrors > 0) {
        pillStatus = 'err'
        pillLabel = `环境异常 (${hardErrors} 项)`
      } else if (softWarns > 0) {
        pillStatus = 'warn'
        pillLabel = currentWifi ? `${currentWifi} · 有提示` : `环境提示 (${softWarns} 项)`
      } else {
        pillStatus = 'ok'
        pillLabel = currentWifi ? `就绪 · ${currentWifi}` : '环境就绪'
      }
    }
  }

  const popoverContent = (
    <div style={{ width: 320 }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {rows.map((row) => (
          <div
            key={row.key}
            style={{
              display: 'flex',
              alignItems: 'flex-start',
              justifyContent: 'space-between',
              gap: 10,
              fontSize: 12.5
            }}
          >
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--app-text, #334155)', fontWeight: 500, flexShrink: 0 }}>
              {row.icon}
              <span>{row.label}</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, textAlign: 'right' }}>
              <span style={{ color: '#64748b', wordBreak: 'break-word' }}>{row.detail}</span>
              <StatusIcon status={row.status} />
            </div>
          </div>
        ))}
      </div>
      <div
        style={{
          marginTop: 12,
          paddingTop: 10,
          borderTop: '1px solid var(--app-border-subtle, #f1f5f9)',
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center'
        }}
      >
        <Button
          type="link"
          style={{ paddingInline: 0 }}
          icon={<SettingOutlined />}
          onClick={() => {
            setPopoverOpen(false)
            navigate('/site-settings')
          }}
        >
          网络与硬件配置
        </Button>
        <Button
          icon={<ReloadOutlined spin={refreshing} />}
          onClick={() => { void refresh() }}
        >
          刷新检测
        </Button>
      </div>
    </div>
  )

  return (
    <Space size={6} className="health-indicators">
      <Popover
        trigger="click"
        placement="bottomRight"
        open={popoverOpen}
        onOpenChange={setPopoverOpen}
        title="系统与网络状态"
        content={popoverContent}
      >
        <button
          type="button"
          className={`health-status-pill is-${pillStatus}`}
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: 6,
            maxWidth: 240,
            border: '1px solid',
            fontWeight: 500,
            cursor: 'pointer',
            userSelect: 'none',
            transition: 'opacity 0.15s'
          }}
          title="点击查看专网、外网、Wi-Fi、U-Key 与服务详情"
        >
          <span
            style={{
              width: 7,
              height: 7,
              borderRadius: '50%',
              background: DOT_COLOR[pillStatus],
              flexShrink: 0
            }}
          />
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {pillLabel}
          </span>
        </button>
      </Popover>
    </Space>
  )
}
