import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Alert, App as AntApp, AutoComplete, Button, Drawer, Form, Input, Modal, Popconfirm, Segmented, Select, Space, Switch, Tag, Tooltip } from 'antd'
import {
  ApiOutlined,
  CheckCircleOutlined,
  CloseCircleOutlined,
  CloudSyncOutlined,
  DeleteOutlined,
  DownloadOutlined,
  DownOutlined,
  EditOutlined,
  EyeOutlined,
  GlobalOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
  RadarChartOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  SaveOutlined,
  SyncOutlined,
  ThunderboltOutlined,
  UsbOutlined,
  WifiOutlined
} from '@ant-design/icons'
import {
  api,
  settingsStore,
  type RouteApplyResult,
  type RouteRule,
  type SerialPortOption,
  type UsbDeviceOption,
  type WifiNetwork
} from '../services/api'
import { RefreshIconButton, buildWifiAutoCompleteOptions } from '../components/RefreshIconButton'
import { useRunMode } from '../runMode'
import './SiteSettings.css'

export type SiteTab = 'site' | 'dual_nic' | 'workbench'

const EMBEDDED_TITLES: Record<SiteTab, string> = {
  site: '站点与场站',
  dual_nic: '双网卡分流',
  workbench: '硬件与工作站'
}

interface SiteSettingsForm {
  siteUrl: string
  hardwareMode: 'auto' | 'real' | 'virtual'
  loginMode: 'cert' | 'password'
  certPassword: string
  account: string
  accountPassword: string
  multiStationEnabled: boolean
  wifiAutoConnectEnabled: boolean
  wifiInterfaceName: string
  publicNetworkType: 'ethernet' | 'wifi'
  publicInterfaceName: string
  publicWifiSsid: string
  publicWifiPassword: string
  privateDomains: string
  wifiSsid: string
  wifiPassword: string
  wifiConnectTimeoutSec: string
  wifiFailTaskOnError: boolean
  workbenchEnabled: boolean
  workbenchTransport: string
  workbenchUrl: string
  workbenchToken: string
  workbenchSerialPort: string
  workbenchWakeTimeoutSec: string
}

export interface StationDraft {
  id: string
  name: string
  deviceId: string
  orgName: string
  wifiSsid: string
  wifiPassword: string
  certPassword: string
  wifiPasswordSaved: boolean
  certPasswordSaved: boolean
}

interface NetInterfaceOption {
  name: string
  desc: string
  status: string
  index: number
}

const DEFAULTS: SiteSettingsForm = {
  siteUrl: 'https://pm.gd.csg.cn',
  hardwareMode: 'auto',
  loginMode: 'cert',
  certPassword: '',
  account: '',
  accountPassword: '',
  multiStationEnabled: false,
  wifiAutoConnectEnabled: false,
  wifiInterfaceName: '',
  publicNetworkType: 'ethernet',
  publicInterfaceName: '',
  publicWifiSsid: '',
  publicWifiPassword: '',
  privateDomains: 'pm.gd.csg.cn',
  wifiSsid: '',
  wifiPassword: '',
  wifiConnectTimeoutSec: '30',
  wifiFailTaskOnError: true,
  workbenchEnabled: false,
  workbenchTransport: 'auto',
  workbenchUrl: 'http://wifirack.local',
  workbenchToken: '',
  workbenchSerialPort: '',
  workbenchWakeTimeoutSec: '45'
}

function extractHost(urlText: string): string {
  const raw = urlText.trim()
  if (!raw) return 'pm.gd.csg.cn'
  try {
    const u = new URL(raw.includes('://') ? raw : `https://${raw}`)
    return u.hostname || 'pm.gd.csg.cn'
  } catch {
    return raw.replace(/^https?:\/\//i, '').split('/')[0] || 'pm.gd.csg.cn'
  }
}

function parseDomainList(raw: string): string[] {
  const parts = raw
    .split(/[,，;\s\n]+/)
    .map((item) => item.trim())
    .filter(Boolean)
  return Array.from(new Set(parts))
}

export function parseStationDrafts(raw: string): StationDraft[] {
  if (!raw.trim()) return []
  try {
    const data = JSON.parse(raw) as Array<Record<string, unknown>>
    if (!Array.isArray(data)) return []
    return data.flatMap((item, index) => {
      const name = String(item.name || '').trim()
      if (!name) return []
      return [{
        id: String(item.id || `st-${index + 1}`),
        name,
        deviceId: String(item.deviceId || ''),
        orgName: String(item.orgName || ''),
        wifiSsid: String(item.wifiSsid || ''),
        wifiPassword: '',
        certPassword: '',
        wifiPasswordSaved: Boolean(item.wifiPassword),
        certPasswordSaved: Boolean(item.certPassword)
      }]
    })
  } catch {
    return []
  }
}

export function serializeStationDrafts(rows: StationDraft[]): string {
  const kept = rows.filter((row) => (
    row.name.trim() || row.deviceId.trim() || row.wifiSsid.trim() || row.orgName.trim()
  ))
  return JSON.stringify(
    kept.map((row, index) => ({
      id: row.id,
      name: row.name.trim() || `场站 ${index + 1}`,
      deviceId: row.deviceId,
      orgName: row.orgName.trim(),
      wifiSsid: row.wifiSsid.trim(),
      wifiPassword: row.wifiPassword || (row.wifiPasswordSaved ? '******' : ''),
      certPassword: row.certPassword || (row.certPasswordSaved ? '******' : '')
    }))
  )
}

function Tip({ title }: { title: string }): JSX.Element {
  return (
    <Tooltip title={title}>
      <QuestionCircleOutlined className="site-tip-icon" />
    </Tooltip>
  )
}

export default function SiteSettings({
  embeddedTab,
  opsEmbedded = false,
  onGoToSite
}: {
  embeddedTab?: SiteTab
  opsEmbedded?: boolean
  onGoToSite?: () => void
} = {}): JSX.Element {
  const { message, modal } = AntApp.useApp()
  const { isPersonal } = useRunMode()
  const [form] = Form.useForm<SiteSettingsForm>()

  const [activeTab, setActiveTab] = useState<SiteTab>(embeddedTab ?? 'site')
  const currentTab: SiteTab = embeddedTab ?? activeTab
  const [loginMode, setLoginMode] = useState<'cert' | 'password'>('cert')
  const [privateNicState, setPrivateNicState] = useState('')
  const [publicNetworkTypeState, setPublicNetworkTypeState] = useState<'ethernet' | 'wifi'>('ethernet')
  const [publicNicState, setPublicNicState] = useState('')
  const [publicWifiSsidState, setPublicWifiSsidState] = useState('')
  const [wifiPasswordSaved, setWifiPasswordSaved] = useState(false)
  const [publicWifiPasswordSaved, setPublicWifiPasswordSaved] = useState(false)
  const [privateDomainsState, setPrivateDomainsState] = useState('pm.gd.csg.cn')
  const [workbenchEnabledState, setWorkbenchEnabledState] = useState(false)
  const [downloadDir, setDownloadDir] = useState('')
  const [stations, setStations] = useState<StationDraft[]>([])
  const [stationsReady, setStationsReady] = useState(false)
  const stationsDirty = useRef(false)
  const [dirtyHint, setDirtyHint] = useState(false)
  const [stationDrawerOpen, setStationDrawerOpen] = useState(false)
  const [stationDrawerMode, setStationDrawerMode] = useState<'create' | 'edit'>('edit')
  const [stationDraft, setStationDraft] = useState<StationDraft | null>(null)

  const [settingsLoaded, setSettingsLoaded] = useState(false)
  const [settingsError, setSettingsError] = useState('')
  const [saving, setSaving] = useState(false)
  const settingsLoadGeneration = useRef(0)
  const mountedRef = useRef(true)
  const baselineRef = useRef<Record<string, string>>({})

  // 设备与网络探测
  const [usbDevices, setUsbDevices] = useState<UsbDeviceOption[]>([])
  const [usbError, setUsbError] = useState('')
  const [usbLoading, setUsbLoading] = useState(false)
  const [wifiNetworks, setWifiNetworks] = useState<WifiNetwork[]>([])
  const [wifiScanning, setWifiScanning] = useState(false)
  const [wifiError, setWifiError] = useState('')
  const [publicWifiNetworks, setPublicWifiNetworks] = useState<WifiNetwork[]>([])
  const [publicWifiScanning, setPublicWifiScanning] = useState(false)
  const [publicWifiError, setPublicWifiError] = useState('')
  const publicWifiScanGenRef = useRef(0)
  const [currentWifi, setCurrentWifi] = useState('')
  const [interfaces, setInterfaces] = useState<NetInterfaceOption[]>([])
  const [interfaceError, setInterfaceError] = useState('')
  const [interfacesLoading, setInterfacesLoading] = useState(false)
  const [serialPorts, setSerialPorts] = useState<SerialPortOption[]>([])
  const [serialPortsLoading, setSerialPortsLoading] = useState(false)
  const [serialPortsError, setSerialPortsError] = useState('')

  // 双网卡路由规则与验证
  const [routeRules, setRouteRules] = useState<RouteRule[]>([])
  const [routeRulesDirty, setRouteRulesDirty] = useState(false)
  const [showAdvancedRoutes, setShowAdvancedRoutes] = useState(false)
  const [routeApplying, setRouteApplying] = useState(false)
  const [routeApplyReport, setRouteApplyReport] = useState<RouteApplyResult | null>(null)
  const [showRawDetails, setShowRawDetails] = useState(false)
  const [wifiTesting, setWifiTesting] = useState(false)
  const [wifiSwitchTesting, setWifiSwitchTesting] = useState(false)

  // 硬件操作态
  const [ukeyChecking, setUkeyChecking] = useState(false)
  const [ukeyChecked, setUkeyChecked] = useState(false)
  const [ukeyDownloading, setUkeyDownloading] = useState(false)
  const [stationPicking, setStationPicking] = useState(false)
  const [workbenchBusy, setWorkbenchBusy] = useState(false)
  const [workbenchWakingId, setWorkbenchWakingId] = useState('')
  const [hardwareTesting, setHardwareTesting] = useState(false)

  const watchedLoginMode = Form.useWatch('loginMode', form)
  const watchedPrivateNic = Form.useWatch('wifiInterfaceName', form)
  const watchedPublicType = Form.useWatch('publicNetworkType', form)
  const watchedPublicNic = Form.useWatch('publicInterfaceName', form)
  const watchedPublicWifiSsid = Form.useWatch('publicWifiSsid', form)
  const watchedPrivateDomains = Form.useWatch('privateDomains', form)
  const watchedWorkbenchEnabled = Form.useWatch('workbenchEnabled', form)

  useEffect(() => {
    if (watchedLoginMode === 'cert' || watchedLoginMode === 'password') setLoginMode(watchedLoginMode)
  }, [watchedLoginMode])
  useEffect(() => {
    if (typeof watchedPrivateNic === 'string') setPrivateNicState(watchedPrivateNic)
  }, [watchedPrivateNic])
  useEffect(() => {
    if (watchedPublicType === 'ethernet' || watchedPublicType === 'wifi') setPublicNetworkTypeState(watchedPublicType)
  }, [watchedPublicType])
  useEffect(() => {
    if (typeof watchedPublicNic === 'string') setPublicNicState(watchedPublicNic)
  }, [watchedPublicNic])
  useEffect(() => {
    if (typeof watchedPublicWifiSsid === 'string') setPublicWifiSsidState(watchedPublicWifiSsid)
  }, [watchedPublicWifiSsid])
  useEffect(() => {
    if (typeof watchedPrivateDomains === 'string') setPrivateDomainsState(watchedPrivateDomains)
  }, [watchedPrivateDomains])
  useEffect(() => {
    if (typeof watchedWorkbenchEnabled === 'boolean') setWorkbenchEnabledState(watchedWorkbenchEnabled)
  }, [watchedWorkbenchEnabled])

  const stationWifiList = useMemo(
    () => stations.filter((row) => row.wifiSsid.trim()),
    [stations]
  )

  const nicConflict = Boolean(
    privateNicState.trim() && publicNicState.trim() && privateNicState.trim() === publicNicState.trim()
  )

  const usbOptions = useMemo(() => (
    [
      { name: 'UKey', candidate: true },
      { name: '其他 USB', candidate: false }
    ].map((group) => {
      const devices = usbDevices.filter((device) => Boolean(device.ukeyCandidate) === group.candidate)
      return {
        label: `${group.name}（${devices.length} 个）`,
        options: devices.map((device) => ({
          value: device.id,
          searchText: [device.name, device.label, device.id, device.serial].join(' ').toLowerCase(),
          label: (
            <div style={{ whiteSpace: 'normal', lineHeight: 1.5, padding: '4px 0' }}>
              <div>{device.name}</div>
              <div style={{ color: '#667085', fontSize: 12, overflowWrap: 'anywhere' }}>
                {device.serial ? '序列号' : '本次插口特征'}：
                <span>{device.serial || device.id.replace(/\//g, '\\').split('\\').pop()}</span>
              </div>
            </div>
          )
        }))
      }
    }).filter((group) => group.options.length > 0)
  ), [usbDevices])

  const wifiOptions = useMemo(
    () => buildWifiAutoCompleteOptions(wifiNetworks, currentWifi),
    [wifiNetworks, currentWifi]
  )

  const publicWifiOptions = useMemo(
    () => buildWifiAutoCompleteOptions(publicWifiNetworks),
    [publicWifiNetworks]
  )

  const serialPortOptions = useMemo(() => {
    const out: { value: string; label: string }[] = [
      { value: 'auto', label: 'auto · 自动探测工作站串口' }
    ]
    const seen = new Set<string>(['auto'])
    for (const port of serialPorts) {
      const dev = (port.device || '').trim()
      if (!dev || seen.has(dev)) continue
      seen.add(dev)
      const desc = port.description && port.description !== dev ? ` · ${port.description}` : ''
      out.push({ value: dev, label: `${dev}${desc}` })
    }
    return out
  }, [serialPorts])

  const interfaceSelectOptions = useMemo(() => (
    interfaces.map((iface) => ({
      value: iface.name,
      label: (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
          <span style={{ fontWeight: 500 }}>{iface.name}</span>
          <span style={{ fontSize: 11.5, color: '#7c8490' }}>
            {iface.desc && iface.desc !== iface.name ? `${iface.desc.slice(0, 28)} · ` : ''}
            <span style={{ color: iface.status === 'Up' ? '#10b981' : '#98a2b3' }}>
              {iface.status === 'Up' ? '已连接' : iface.status || '未知'}
            </span>
          </span>
        </div>
      )
    }))
  ), [interfaces])

  const applyLoadedSettings = useCallback((s: Record<string, string>, replaceStations = false): void => {
    const merged = { ...DEFAULTS }
    for (const [k, v] of Object.entries(s)) {
      if (v === 'true') (merged as Record<string, unknown>)[k] = true
      else if (v === 'false') (merged as Record<string, unknown>)[k] = false
      else (merged as Record<string, unknown>)[k] = v
    }
    const mode: 'cert' | 'password' = merged.loginMode === 'password' ? 'password' : 'cert'
    const hwMode: 'auto' | 'real' | 'virtual' =
      merged.hardwareMode === 'real' || merged.hardwareMode === 'virtual' ? merged.hardwareMode : 'auto'
    const pubNetType: 'ethernet' | 'wifi' = merged.publicNetworkType === 'wifi' ? 'wifi' : 'ethernet'
    const fallbackDomains = merged.privateDomains?.trim() || extractHost(merged.siteUrl)
    setLoginMode(mode)
    setPrivateNicState(merged.wifiInterfaceName || '')
    setPublicNetworkTypeState(pubNetType)
    setPublicNicState(merged.publicInterfaceName || '')
    setPublicWifiSsidState(merged.publicWifiSsid || '')
    setWifiPasswordSaved(Boolean(s.wifiPassword))
    setPublicWifiPasswordSaved(Boolean(s.publicWifiPassword))
    setPrivateDomainsState(fallbackDomains)
    setWorkbenchEnabledState(Boolean(merged.workbenchEnabled))
    setDownloadDir(String(s.downloadDir || ''))
    const formValues: SiteSettingsForm = {
      siteUrl: merged.siteUrl,
      hardwareMode: hwMode,
      loginMode: mode,
      certPassword: merged.certPassword,
      account: merged.account,
      accountPassword: merged.accountPassword,
      multiStationEnabled: merged.multiStationEnabled,
      wifiAutoConnectEnabled: merged.wifiAutoConnectEnabled,
      wifiInterfaceName: merged.wifiInterfaceName,
      publicNetworkType: pubNetType,
      publicInterfaceName: merged.publicInterfaceName,
      publicWifiSsid: merged.publicWifiSsid || '',
      publicWifiPassword: '',
      privateDomains: fallbackDomains,
      wifiSsid: merged.wifiSsid,
      wifiPassword: '',
      wifiConnectTimeoutSec: merged.wifiConnectTimeoutSec || '30',
      wifiFailTaskOnError: merged.wifiFailTaskOnError,
      workbenchEnabled: merged.workbenchEnabled,
      workbenchTransport: merged.workbenchTransport || 'auto',
      workbenchUrl: merged.workbenchUrl || 'http://wifirack.local',
      workbenchToken: '',
      workbenchSerialPort: merged.workbenchSerialPort || '',
      workbenchWakeTimeoutSec: merged.workbenchWakeTimeoutSec || '45'
    }
    form.setFieldsValue(formValues)
    const savedStations = String(s.stationProfiles || '')
    if (replaceStations || !stationsDirty.current) {
      setStations(parseStationDrafts(savedStations))
      if (replaceStations) {
        stationsDirty.current = false
        setStationDrawerOpen(false)
        setStationDraft(null)
      }
    }
    setDirtyHint(false)
    setStationsReady(true)
    const snapshot: Record<string, string> = {}
    for (const [key, val] of Object.entries(formValues)) {
      snapshot[key] = String(val ?? '')
    }
    snapshot.stationProfiles = savedStations
    snapshot.wifiPassword = ''
    snapshot.publicWifiPassword = ''
    snapshot.workbenchToken = ''
    baselineRef.current = snapshot
  }, [form])

  const loadSettings = useCallback(async (replaceStations = false): Promise<boolean> => {
    if (!mountedRef.current) return false
    const generation = ++settingsLoadGeneration.current
    setSettingsError('')
    setSettingsLoaded(false)
    settingsStore.reset()
    try {
      const loaded = await settingsStore.load()
      if (generation !== settingsLoadGeneration.current || !mountedRef.current) return false
      applyLoadedSettings(loaded, replaceStations)
      setSettingsLoaded(true)
      return true
    } catch (error: unknown) {
      if (generation !== settingsLoadGeneration.current || !mountedRef.current) return false
      setSettingsLoaded(false)
      setSettingsError(error instanceof Error ? error.message : '设置加载失败，未使用默认值，避免覆盖已保存的数据')
      return false
    }
  }, [applyLoadedSettings])

  const refreshWifiNetworks = useCallback(async (
    ifaceOverride?: string,
    options?: { forceScan?: boolean; toast?: boolean }
  ): Promise<void> => {
    setWifiScanning(true)
    setWifiError('')
    try {
      const iface = ifaceOverride !== undefined
        ? ifaceOverride
        : String(form.getFieldValue('wifiInterfaceName') || '')
      const [listRes, curRes] = await Promise.all([
        api.listWifiNetworks(iface, { forceScan: Boolean(options?.forceScan) }),
        api.currentWifi().catch(() => ({ ssid: '' }))
      ])
      if (!mountedRef.current) return
      const nets = listRes.networks || []
      const cur = listRes.current_ssid || curRes.ssid || ''
      setWifiNetworks(nets)
      setCurrentWifi(cur)
      const errText = listRes.error && nets.length === 0 ? listRes.error : ''
      setWifiError(errText)
      if (options?.toast) {
        if (errText) message.warning(`扫描 WiFi 异常：${errText}`)
        else if (nets.length > 0) message.success(`已刷新附近 WiFi（共 ${nets.length} 个）`)
        else if (cur) message.info(`仅检测到当前 WiFi「${cur}」，也可手动输入 SSID`)
        else message.info('未扫到可用 WiFi，可确认随身 WiFi 已唤醒后重试或手动输入')
      }
    } catch (err: unknown) {
      if (!mountedRef.current) return
      const errText = err instanceof Error ? err.message : '扫描失败'
      setWifiNetworks([])
      setWifiError(errText)
      if (options?.toast) message.error(`扫描 WiFi 失败：${errText}`)
    } finally {
      if (mountedRef.current) setWifiScanning(false)
    }
  }, [form, message])

  const refreshPublicWifiNetworks = useCallback(async (
    ifaceOverride?: string,
    options?: { forceScan?: boolean; toast?: boolean }
  ): Promise<void> => {
    const gen = ++publicWifiScanGenRef.current
    setPublicWifiScanning(true)
    setPublicWifiError('')
    try {
      const iface = ifaceOverride !== undefined
        ? ifaceOverride
        : String(form.getFieldValue('publicInterfaceName') || '')
      const listRes = await api.listWifiNetworks(iface, {
        realOnly: true,
        forceScan: Boolean(options?.forceScan)
      })
      if (!mountedRef.current || gen !== publicWifiScanGenRef.current) return
      const nets = listRes.networks || []
      setPublicWifiNetworks(nets)
      const errText = listRes.error && nets.length === 0 ? listRes.error : ''
      if (errText) setPublicWifiError(errText)
      if (options?.toast) {
        if (errText) message.warning(`扫描办公 WiFi 异常：${errText}`)
        else if (nets.length > 0) message.success(`已刷新办公 WiFi（共 ${nets.length} 个）`)
        else message.info('未扫到办公 WiFi，可确认网卡已开启后重试或手动输入')
      }
    } catch (err: unknown) {
      if (!mountedRef.current || gen !== publicWifiScanGenRef.current) return
      const errText = err instanceof Error ? err.message : '扫描失败'
      setPublicWifiNetworks([])
      setPublicWifiError(errText)
      if (options?.toast) message.error(`扫描办公 WiFi 失败：${errText}`)
    } finally {
      if (mountedRef.current && gen === publicWifiScanGenRef.current) {
        setPublicWifiScanning(false)
      }
    }
  }, [form, message])

  const refreshUsbDevices = useCallback(async (showToast = false): Promise<void> => {
    setUsbLoading(true)
    try {
      const res = await api.listUsbDevices()
      if (!mountedRef.current) return
      const devs = res.devices || []
      setUsbDevices(devs)
      setUsbError(res.error || '')
      if (showToast) {
        if (res.error) message.warning(`扫描 USB 设备异常：${res.error}`)
        else if (devs.length > 0) message.success(`已扫描到 ${devs.length} 个 USB / UKey 设备`)
        else message.info('未检测到外部 USB / UKey 设备，请插稳后重试')
      }
    } catch (e: unknown) {
      if (!mountedRef.current) return
      const errText = e instanceof Error ? e.message : String(e)
      setUsbDevices([])
      setUsbError(errText)
      if (showToast) message.error(`扫描 USB 设备失败：${errText}`)
    } finally {
      if (mountedRef.current) setUsbLoading(false)
    }
  }, [message])

  const refreshSerialPorts = useCallback(async (showToast = false): Promise<void> => {
    setSerialPortsLoading(true)
    setSerialPortsError('')
    try {
      const res = await api.listSerialPorts()
      if (!mountedRef.current) return
      const ports = res.ports || []
      setSerialPorts(ports)
      setSerialPortsError(res.error || '')
      if (showToast) {
        if (res.error) message.warning(`扫描串口异常：${res.error}`)
        else if (ports.length > 0) message.success(`已检测到 ${ports.length} 个可用串口`)
        else message.info('未检测到 USB 串口，可填写 auto 自动探测')
      }
    } catch (e: unknown) {
      if (!mountedRef.current) return
      const errText = e instanceof Error ? e.message : String(e)
      setSerialPorts([])
      setSerialPortsError(errText)
      if (showToast) message.error(`扫描串口失败：${errText}`)
    } finally {
      if (mountedRef.current) setSerialPortsLoading(false)
    }
  }, [message])

  const refreshNetworkResources = useCallback(async (
    options?: { interfacesOnly?: boolean; toast?: boolean }
  ): Promise<void> => {
    setInterfacesLoading(true)
    try {
      const [ifaceRes, rulesRes] = await Promise.all([
        api.listInterfaces(),
        options?.interfacesOnly
          ? Promise.resolve(null)
          : api.listRouteRules().catch(() => ({ rules: [] as RouteRule[] }))
      ])
      if (!mountedRef.current) return
      const ifaceList = ifaceRes.interfaces || []
      setInterfaces(ifaceList)
      setInterfaceError(ifaceRes.error || '')
      if (rulesRes) {
        const loadedRules = rulesRes.rules || []
        setRouteRules(loadedRules)
        setRouteRulesDirty(false)
        // 若数据库里已有路由规则但未显式保存 privateDomains/wifiInterfaceName，同步进快捷视图
        if (loadedRules.length > 0) {
          const curDomains = String(form.getFieldValue('privateDomains') || '').trim()
          const curNic = String(form.getFieldValue('wifiInterfaceName') || '').trim()
          const enabledRules = loadedRules.filter((r) => r.enabled && r.domain_pattern.trim())
          if (!curNic && enabledRules[0]?.interface_name) {
            form.setFieldValue('wifiInterfaceName', enabledRules[0].interface_name)
            setPrivateNicState(enabledRules[0].interface_name)
            if (!baselineRef.current.wifiInterfaceName) {
              baselineRef.current.wifiInterfaceName = enabledRules[0].interface_name
            }
          }
          if (!curDomains && enabledRules.length > 0) {
            const joined = Array.from(new Set(enabledRules.map((r) => r.domain_pattern.trim()))).join(', ')
            form.setFieldValue('privateDomains', joined)
            setPrivateDomainsState(joined)
          }
        }
      }
      if (options?.toast) {
        if (ifaceRes.error) message.warning(`读取网卡列表异常：${ifaceRes.error}`)
        else if (ifaceList.length > 0) message.success(`已刷新本机网卡（共 ${ifaceList.length} 张）`)
        else message.info('未检测到可用网卡')
      }
    } catch (e: unknown) {
      if (!mountedRef.current) return
      const errText = e instanceof Error ? e.message : String(e)
      setInterfaceError(errText)
      if (options?.toast) message.error(`刷新网卡失败：${errText}`)
    } finally {
      if (mountedRef.current) setInterfacesLoading(false)
    }
  }, [form, message])

  useEffect(() => {
    mountedRef.current = true
    stationsDirty.current = false
    void loadSettings()
    void refreshWifiNetworks()
    void refreshUsbDevices()
    void refreshSerialPorts()
    void refreshNetworkResources()
    const onImported = (): void => {
      void loadSettings(true)
      void refreshNetworkResources()
    }
    window.addEventListener('settings-imported', onImported)
    return () => {
      mountedRef.current = false
      settingsLoadGeneration.current += 1
      window.removeEventListener('settings-imported', onImported)
    }
  }, [loadSettings, refreshWifiNetworks, refreshUsbDevices, refreshSerialPorts, refreshNetworkResources])

  useEffect(() => {
    if (!settingsLoaded) return
    void refreshPublicWifiNetworks(publicNicState)
  }, [settingsLoaded, publicNicState, refreshPublicWifiNetworks])

  useEffect(() => {
    if (!settingsLoaded) return
    if (privateNicState) {
      void refreshWifiNetworks(privateNicState)
    }
  }, [settingsLoaded, privateNicState, refreshWifiNetworks])

  /** 把双网卡快捷配置的「专网域名 + 专网网卡」同步合并成路由规则列表。 */
  const buildMergedRouteRules = (formVals: SiteSettingsForm): RouteRule[] => {
    const privateNic = String(formVals.wifiInterfaceName || '').trim()
    const domains = parseDomainList(String(formVals.privateDomains || ''))
    const expectedSsid = !formVals.multiStationEnabled ? String(formVals.wifiSsid || '').trim() : ''
    if (showAdvancedRoutes && routeRulesDirty) {
      return routeRules.filter((r) => r.domain_pattern.trim() && r.interface_name.trim())
    }
    if (!privateNic || domains.length === 0) {
      return routeRules.filter((r) => r.domain_pattern.trim() && r.interface_name.trim())
    }
    const byDomain = new Map<string, RouteRule>()
    for (const r of routeRules) {
      const dom = r.domain_pattern.trim()
      if (dom && r.interface_name.trim()) {
        byDomain.set(dom.toLowerCase(), r)
      }
    }
    const merged: RouteRule[] = []
    for (const dom of domains) {
      const prev = byDomain.get(dom.toLowerCase())
      merged.push({
        domain_pattern: dom,
        interface_name: privateNic,
        expected_ssid: prev?.expected_ssid || expectedSsid,
        enabled: true
      })
      byDomain.delete(dom.toLowerCase())
    }
    // 保留高级模式里额外配置的其他域名规则
    for (const extra of byDomain.values()) {
      merged.push(extra)
    }
    return merged
  }

  const persistSettings = async (syncRoutes = false): Promise<SiteSettingsForm> => {
    await form.validateFields()
    const v = form.getFieldsValue(true) as SiteSettingsForm
    const hasConfiguredWifi = stationWifiList.length > 0 || Boolean(String(v.wifiSsid || '').trim())
    const kv: Record<string, string> = {}
    if (isPersonal) {
      const personalKeys: Array<keyof SiteSettingsForm> = [
        'siteUrl',
        'loginMode',
        'certPassword',
        'account',
        'accountPassword'
      ]
      for (const k of personalKeys) {
        kv[k] = String(v[k] ?? '')
      }
    } else {
      for (const [k, val] of Object.entries(v)) {
        kv[k] = String(val ?? '')
      }
      kv.wifiAutoConnectEnabled = String(hasConfiguredWifi)
      if (stationsReady) kv.stationProfiles = serializeStationDrafts(stations)
    }
    const changed: Record<string, string> = {}
    for (const [key, value] of Object.entries(kv)) {
      if (baselineRef.current[key] === value) continue
      if ((key === 'wifiPassword' || key === 'publicWifiPassword' || key === 'workbenchToken') && !value.trim()) continue
      changed[key] = value
    }
    if (Object.keys(changed).length > 0) {
      await settingsStore.save(changed)
      const fresh = await settingsStore.reload()
      for (const [key, value] of Object.entries(changed)) {
        const got = fresh[key] ?? ''
        if (key === 'stationProfiles') continue
        if ((got === '******' || got === value) && (value === got || got === '******')) continue
        if (got !== value) {
          throw new Error(`保存后校验失败：${key}`)
        }
      }
      baselineRef.current = { ...baselineRef.current, ...changed }
      stationsDirty.current = false
      if (fresh.stationProfiles !== undefined) {
        setStations(parseStationDrafts(String(fresh.stationProfiles || '')))
        baselineRef.current.stationProfiles = String(fresh.stationProfiles || '')
      }
      if ('wifiPassword' in changed) {
        form.setFieldValue('wifiPassword', '')
        baselineRef.current.wifiPassword = ''
        setWifiPasswordSaved(true)
      }
      if ('publicWifiPassword' in changed) {
        form.setFieldValue('publicWifiPassword', '')
        baselineRef.current.publicWifiPassword = ''
        setPublicWifiPasswordSaved(true)
      }
      if ('workbenchToken' in changed) {
        form.setFieldValue('workbenchToken', '')
        baselineRef.current.workbenchToken = ''
      }
    }

    if (syncRoutes || routeRulesDirty || 'wifiInterfaceName' in changed || 'privateDomains' in changed) {
      const mergedRules = buildMergedRouteRules(v)
      if (mergedRules.length > 0 || routeRulesDirty) {
        await api.saveRouteRules(mergedRules)
        setRouteRules(mergedRules)
        setRouteRulesDirty(false)
      }
    }

    setDirtyHint(false)
    window.dispatchEvent(new Event('settings-updated'))
    return v
  }

  const save = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功，不能保存')
      return
    }
    setSaving(true)
    try {
      await persistSettings(false)
      message.success('设置已保存')
    } catch (error: unknown) {
      message.error(error instanceof Error ? error.message : String(error))
    } finally {
      setSaving(false)
    }
  }

  const applyDualNicClosure = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    if (nicConflict) {
      message.warning('专网网卡与外网网卡不能是同一张，请重新选择')
      return
    }
    const vals = form.getFieldsValue(true) as SiteSettingsForm
    const mergedRules = buildMergedRouteRules(vals)
    if (mergedRules.length === 0) {
      message.warning('请先选择「专网无线网卡」并填写至少一个专网域名（如 pm.gd.csg.cn）')
      return
    }
    setRouteApplying(true)
    try {
      await persistSettings(true)
      const res = await api.applyRouteRules()
      setRouteApplyReport(res)
      if (res.status === 'ok') {
        message.success(`双网卡闭环验证通过，已应用 ${res.applied} 条专网路由`)
      } else if (res.status === 'degraded') {
        message.warning(res.message || '专网可用，外网不可达；采集可继续落本地')
      } else {
        message.warning(res.message || '双网卡闭环未通过，请查看下方逐项校验结果')
      }
    } catch (e: unknown) {
      message.error('双网卡校验失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setRouteApplying(false)
    }
  }

  const testWifiNow = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setWifiTesting(true)
    try {
      await persistSettings(false)
      const res = await api.testWifiConnection()
      if (res.ok) message.success(res.message || 'WiFi 连接准备完成')
      else message.warning(res.message || 'WiFi 连接失败')
      void refreshWifiNetworks()
    } catch (e: unknown) {
      message.error('测试 WiFi 失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setWifiTesting(false)
    }
  }

  const testWifiSwitchNow = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setWifiSwitchTesting(true)
    try {
      await persistSettings(false)
      const res = await api.testWifiSwitch()
      void refreshWifiNetworks()
      modal.info({
        title: `WiFi 切换测试 · ${res.passed}/${res.total} 通过`,
        width: 560,
        okText: '关闭',
        content: (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
            {res.results.length === 0 ? (
              <div style={{ color: '#667085', fontSize: 13 }}>{res.message}</div>
            ) : (
              res.results.map((item) => (
                <div
                  key={`${item.id}-${item.ssid}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 10,
                    padding: '7px 10px',
                    borderRadius: 6,
                    background: item.ok ? 'var(--app-success-soft, #f6fbf8)' : 'var(--app-error-soft, #fff5f5)',
                    border: `1px solid ${item.ok ? 'var(--app-success-border, #dcfce7)' : 'var(--app-error-border, #fecaca)'}`,
                    fontSize: 12.5
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 600, color: 'var(--app-text, #1a1d21)' }}>
                      {item.name} · <span style={{ fontWeight: 400, color: 'var(--app-text-secondary, #475569)' }}>{item.ssid}</span>
                    </div>
                    <div style={{ color: '#64748b', marginTop: 2 }}>{item.message}</div>
                  </div>
                  <Space size={4} style={{ flexShrink: 0 }}>
                    {item.woke_by_workbench && (
                      <Tag color="purple" bordered={false} style={{ margin: 0 }}>工作站唤醒</Tag>
                    )}
                    <Tag color={item.ok ? 'success' : 'error'} bordered={false} style={{ margin: 0 }}>
                      {item.ok ? `通过 ${item.elapsed_ms}ms` : '失败'}
                    </Tag>
                  </Space>
                </div>
              ))
            )}
            {res.public_wifi?.message && (
              <div style={{ fontSize: 12, color: res.public_wifi.ok ? '#059669' : '#d97706', paddingTop: 4 }}>
                办公外网：{res.public_wifi.message}
              </div>
            )}
          </div>
        )
      })
    } catch (e: unknown) {
      message.error('切换测试失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setWifiSwitchTesting(false)
    }
  }

  const editStations = (updater: (rows: StationDraft[]) => StationDraft[]): void => {
    stationsDirty.current = true
    setDirtyHint(true)
    setStations(updater)
  }

  const openCreateStationDrawer = (): void => {
    setStationDrawerMode('create')
    setStationDraft({
      id: `st-${Date.now().toString(36)}`,
      name: '',
      deviceId: '',
      orgName: '',
      wifiSsid: '',
      wifiPassword: '',
      certPassword: '',
      wifiPasswordSaved: false,
      certPasswordSaved: false
    })
    setStationDrawerOpen(true)
  }

  const openEditStationDrawer = (station: StationDraft): void => {
    setStationDrawerMode('edit')
    setStationDraft({ ...station })
    setStationDrawerOpen(true)
  }

  const closeStationDrawer = (): void => {
    setStationDrawerOpen(false)
    setStationDraft(null)
  }

  const updateStationDraft = (patch: Partial<StationDraft>): void => {
    setStationDraft((prev) => (prev ? { ...prev, ...patch } : prev))
  }

  const commitStationDrawer = (): void => {
    if (!stationDraft) return
    const hasContent = Boolean(
      stationDraft.name.trim()
      || stationDraft.wifiSsid.trim()
      || stationDraft.orgName.trim()
      || stationDraft.deviceId.trim()
    )
    if (!hasContent) {
      message.warning('请至少填写场站名称或随身 WiFi')
      return
    }
    if (stationDrawerMode === 'create') {
      editStations((rows) => [...rows, stationDraft])
    } else {
      editStations((rows) => rows.map((row) => (row.id === stationDraft.id ? stationDraft : row)))
    }
    closeStationDrawer()
  }

  const wakeSingleStation = async (station: StationDraft): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setWorkbenchWakingId(station.id)
    try {
      await persistSettings(false)
      const res = await api.wakeWorkbench({
        ssid: station.wifiSsid.trim(),
        name: station.name.trim(),
        wait: true
      })
      if (res.ok) {
        message.success(`${station.name || station.wifiSsid} 已在线${res.slot_id ? ` (槽${res.slot_id})` : ''}`)
      } else {
        message.warning(res.message || `唤醒状态：${res.status}`)
      }
    } catch (err) {
      message.error(err instanceof Error ? err.message : '调用工作站唤醒失败')
    } finally {
      setWorkbenchWakingId('')
    }
  }

  const downloadUkeyBundle = async (): Promise<void> => {
    setUkeyDownloading(true)
    try {
      const res = await api.downloadUkeyReport(downloadDir)
      if (res.status === 'error') {
        message.error(res.message || 'UKey 诊断包没有生成')
        return
      }
      if (res.warning) message.warning(`诊断包已保存，但采集不完整：${res.warning}`)
      else message.success(`UKey 诊断包已保存: ${res.filename}`)
      if (res.path) {
        const folder = res.path.replace(/[\\/][^\\/]*$/, '')
        if (folder) await window.api.openDir(folder)
      }
    } catch (e: unknown) {
      message.error('下载失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setUkeyDownloading(false)
    }
  }

  const checkInsertedUkeys = async (): Promise<void> => {
    setUkeyChecking(true)
    try {
      const report = await api.ukeyReport()
      setUkeyChecked(true)
      const deviceLines = (report.devices || []).map((device) => (
        `${device.ukeyCandidate ? 'UKey' : 'USB'}  ${device.name}  序列号 ${device.serial || '无'}`
      ))
      const certLines = (report.certificates || []).map((item) => (
        `单位 ${item.organization || '无'}  截止 ${item.notAfter}  颁发者 ${item.issuer}`
      ))
      modal.info({
        title: report.distinguishable ? '可以区分多把 UKey' : 'UKey 检测结果',
        width: 680,
        okText: '关闭',
        footer: (
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
            <Button icon={<DownloadOutlined />} onClick={() => { void downloadUkeyBundle() }}>
              下载诊断包
            </Button>
            <Button type="primary" onClick={() => Modal.destroyAll()}>关闭</Button>
          </div>
        ),
        content: (
          <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.7 }}>
            {report.summary}
            {deviceLines.length > 0 ? `\n\n外部 USB：\n${deviceLines.join('\n')}` : ''}
            {certLines.length > 0 ? `\n\n证书：\n${certLines.join('\n')}` : ''}
          </div>
        )
      })
    } catch (e: unknown) {
      setUkeyChecked(true)
      message.error('检测失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setUkeyChecking(false)
    }
  }

  const previewStationWindow = async (): Promise<void> => {
    setStationPicking(true)
    try {
      const res = await api.pickStation({
        forceWindow: true,
        useSupplied: true,
        stations: stations
          .filter((row) => row.name.trim())
          .map((row) => ({ id: row.id, name: row.name.trim(), wifiSsid: row.wifiSsid.trim() }))
      })
      if (!res.ok || !res.station) {
        message.info(res.message || '已取消选择场站')
        return
      }
      const prefix = res.demo ? '当前不足两个场站，已用示例数据。' : ''
      message.success(`${prefix}已选择 ${res.station.name}，将连接 ${res.station.wifiSsid}`)
    } catch (e: unknown) {
      message.error('选择窗口失败: ' + (e instanceof Error ? e.message : String(e)))
    } finally {
      setStationPicking(false)
    }
  }

  const runWorkbenchAction = async (
    action: 'status' | 'sync' | 'discover' | 'wake_all'
  ): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setWorkbenchBusy(true)
    try {
      await persistSettings(false)
      if (action === 'status') {
        const res = await api.getWorkbenchStatus()
        if (res.ok && res.data) {
          const slots = res.data.slots || []
          const online = slots.filter((s) => s.present && s.wifiOnline).length
          const present = slots.filter((s) => s.present).length
          message.success(`工作站已连通 (${res.data.transport || 'http'})：在位 ${present} 槽，在线 ${online} 槽，母线 ${res.data.busVolts ?? '-'}V`)
        } else {
          message.error(res.error || '工作站连接失败')
        }
      } else if (action === 'sync') {
        const res = await api.syncWorkbenchProfiles()
        if (res.ok) message.success(`已同步 ${res.count} 条场站档案到工作站`)
        else message.error(res.error || '同步失败')
      } else if (action === 'discover') {
        const res = await api.discoverWorkbenchSlots(false)
        if (res.ok) message.success('已触发工作站全槽动态认槽，请稍候查看状态')
        else message.error(res.error || '触发动态认槽失败')
      } else {
        const res = await api.wakeAllWorkbench()
        if (res.ok) message.success('已下发全槽智能唤醒')
        else message.error(res.error || '唤醒失败')
      }
      window.dispatchEvent(new Event('workbench-updated'))
    } catch (err) {
      message.error(err instanceof Error ? err.message : '调用工作站失败')
    } finally {
      setWorkbenchBusy(false)
    }
  }

  const runHardwareSelfTest = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setHardwareTesting(true)
    try {
      await persistSettings(false)
      const res = await api.hardwareSelfTest()
      modal.info({
        title: `硬件自检 · ${res.mode === 'virtual' ? '纯软件模拟' : '真实硬件'}`,
        width: 520,
        okText: '关闭',
        content: (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginTop: 10 }}>
            {res.checks.map((item, idx) => (
              <div
                key={idx}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '6px 10px',
                  borderRadius: 6,
                  background: 'var(--app-surface-subtle, #fafbf9)',
                  border: '1px solid var(--app-border-subtle, #eceee9)',
                  fontSize: 13
                }}
              >
                <span style={{ color: 'var(--app-text, #1a1d21)' }}>{item.summary}</span>
                <Tag color={item.ok ? 'success' : 'warning'} bordered={false} style={{ margin: 0 }}>
                  {item.ok ? '正常' : '未就绪'}
                </Tag>
              </div>
            ))}
          </div>
        )
      })
    } catch (err) {
      message.error(err instanceof Error ? err.message : '硬件自检失败')
    } finally {
      setHardwareTesting(false)
    }
  }

  return (
    <div className="site-page">
      {/* 页头：用户页使用吸顶毛玻璃页头；嵌入运维中心子页时使用紧凑操作条 */}
      <div className={`site-topbar${opsEmbedded ? ' is-inline' : ''}`}>
        <div className="site-topbar-left">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <h2 className="site-topbar-title">
              {isPersonal && currentTab === 'site'
                ? '站点配置'
                : (embeddedTab ? EMBEDDED_TITLES[embeddedTab] : '网站与网络')}
            </h2>
            {dirtyHint && <span className="site-pill dirty">未保存</span>}
          </div>
          {!embeddedTab && (
            <Segmented
              value={activeTab}
              onChange={(val) => setActiveTab(val as SiteTab)}
              options={[
                { value: 'site', label: '站点与场站' },
                { value: 'dual_nic', label: '双网卡分流' },
                { value: 'workbench', label: '硬件与工作站' }
              ]}
            />
          )}
        </div>

        <Space size={8} wrap>
          {!embeddedTab && (
            <Button
              loading={hardwareTesting}
              disabled={!settingsLoaded}
              onClick={() => { void runHardwareSelfTest() }}
            >
              硬件自检
            </Button>
          )}
          {!isPersonal && (
            <Button
              icon={<SyncOutlined spin={usbLoading || wifiScanning || publicWifiScanning || interfacesLoading || serialPortsLoading} />}
              onClick={() => {
                void refreshUsbDevices()
                void refreshWifiNetworks(undefined, { forceScan: true })
                void refreshPublicWifiNetworks(undefined, { forceScan: true })
                void refreshSerialPorts()
                void refreshNetworkResources({ interfacesOnly: routeRulesDirty })
              }}
            >
              刷新
            </Button>
          )}
          <Button
            type="primary"
            icon={<SaveOutlined />}
            disabled={!settingsLoaded}
            loading={saving}
            onClick={() => { void save() }}
          >
            保存
          </Button>
        </Space>
      </div>

      {settingsError && (
        <Alert
          type="error"
          showIcon
          message="设置没有加载成功"
          description={settingsError}
          action={<Button onClick={() => { void loadSettings() }}>重试</Button>}
        />
      )}

      <Form
        form={form}
        layout="vertical"
        onValuesChange={() => {
          if (settingsLoaded) setDirtyHint(true)
        }}
        style={{ display: 'flex', flexDirection: 'column', gap: 18 }}
      >
        {/* ==================== TAB 1：站点与场站（用户常用） ==================== */}
        <div style={{ display: currentTab === 'site' ? 'flex' : 'none', flexDirection: 'column', gap: 18 }}>
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">目标站点与登录方式</span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">登录方式</span>
                </div>
                <div className="apple-row-control">
                  <Form.Item name="loginMode" style={{ marginBottom: 0 }}>
                    <Segmented
                      options={[
                        { value: 'cert', label: '证书登录' },
                        { value: 'password', label: '密码登录' }
                      ]}
                    />
                  </Form.Item>
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">站点地址</span>
                </div>
                <div className="apple-row-control is-wide">
                  <Form.Item name="siteUrl" style={{ marginBottom: 0, width: '100%' }}>
                    <Input placeholder="https://pm.gd.csg.cn" />
                  </Form.Item>
                </div>
              </div>

              {loginMode === 'cert' ? (
                <div className="apple-row">
                  <div className="apple-row-label">
                    <span className="apple-row-title">
                      <span>默认证书密码</span>
                      <Tip title="单场站直接使用；开启多场站后可在下方按场站分别设置" />
                    </span>
                  </div>
                  <div className="apple-row-control is-wide">
                    <Form.Item name="certPassword" style={{ marginBottom: 0, width: '100%' }}>
                      <Input.Password visibilityToggle={false} placeholder="留空或输入密码" />
                    </Form.Item>
                  </div>
                </div>
              ) : (
                <>
                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">平台账号</span>
                    </div>
                    <div className="apple-row-control is-wide">
                      <Form.Item name="account" style={{ marginBottom: 0, width: '100%' }}>
                        <Input placeholder="平台账号" />
                      </Form.Item>
                    </div>
                  </div>
                  <div className="apple-row">
                    <div className="apple-row-label">
                      <span className="apple-row-title">登录密码</span>
                    </div>
                    <div className="apple-row-control is-wide">
                      <Form.Item name="accountPassword" style={{ marginBottom: 0, width: '100%' }}>
                        <Input.Password visibilityToggle={false} placeholder="登录密码" />
                      </Form.Item>
                    </div>
                  </div>
                </>
              )}
            </div>
          </section>

          {!isPersonal && loginMode === 'cert' && (
            <section className="apple-section">
              <div className="apple-section-head">
                <span className="apple-section-title">
                  <span>场站配置</span>
                  {stations.length > 0 && (
                    <span className="apple-status-pill">{stations.length} 个场站</span>
                  )}
                </span>
                <Button
                  type="primary"
                  icon={<PlusOutlined />}
                  onClick={openCreateStationDrawer}
                >
                  新增场站
                </Button>
              </div>

              <div className="apple-group">
                <div className="apple-row">
                  <div className="apple-row-label">
                    <span className="apple-row-title">
                      <span>多场站自动切换</span>
                      <Tip title="开启后按任务所选场站自动切换随身 WiFi 与证书" />
                    </span>
                  </div>
                  <div className="apple-row-control">
                    <Form.Item name="multiStationEnabled" valuePropName="checked" style={{ marginBottom: 0 }}>
                      <Switch checkedChildren="开" unCheckedChildren="关" />
                    </Form.Item>
                  </div>
                </div>

                {usbError && (
                  <div style={{ padding: '0 16px 12px' }}>
                    <Alert
                      type="warning"
                      showIcon
                      message="USB 设备读取失败"
                      description={usbError}
                    />
                  </div>
                )}

                {stations.length === 0 ? (
                  <div className="site-empty">
                    <div>暂无场站</div>
                    <Button type="primary" ghost icon={<PlusOutlined />} onClick={openCreateStationDrawer}>
                      新增场站
                    </Button>
                  </div>
                ) : (
                  <div className="site-station-table-wrap">
                    <table className="site-station-table">
                      <thead>
                        <tr>
                          <th style={{ width: 56 }}>#</th>
                          <th style={{ width: '24%' }}>场站名称</th>
                          <th style={{ width: '24%' }}>随身 WiFi</th>
                          <th>证书单位</th>
                          <th style={{ width: 112, textAlign: 'right' }}>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {stations.map((station, index) => (
                          <tr
                            key={station.id}
                            className="site-station-row"
                            onClick={() => openEditStationDrawer(station)}
                          >
                            <td>
                              <span className="site-station-num">{String(index + 1).padStart(2, '0')}</span>
                            </td>
                            <td>
                              <span className="site-station-name">
                                {station.name.trim() || `场站 ${index + 1}`}
                              </span>
                            </td>
                            <td>
                              {station.wifiSsid.trim() ? (
                                <Tag bordered={false} color="blue" style={{ margin: 0, fontSize: 12 }}>
                                  <WifiOutlined style={{ marginRight: 4 }} />
                                  {station.wifiSsid.trim()}
                                </Tag>
                              ) : (
                                <span className="site-station-cell-muted">—</span>
                              )}
                            </td>
                            <td>
                              {station.orgName.trim() ? (
                                <span className="site-station-org" title={station.orgName.trim()}>
                                  {station.orgName.trim()}
                                </span>
                              ) : (
                                <span className="site-station-cell-muted">—</span>
                              )}
                            </td>
                            <td style={{ textAlign: 'right' }} onClick={(e) => e.stopPropagation()}>
                              <div className="site-station-actions">
                                {station.wifiSsid.trim() && (
                                  <Tooltip title="唤醒">
                                    <Button
                                      type="text"
                                      size="small"
                                      htmlType="button"
                                      aria-label="唤醒场站"
                                      icon={<ThunderboltOutlined />}
                                      disabled={!settingsLoaded}
                                      loading={workbenchWakingId === station.id}
                                      onClick={() => { void wakeSingleStation(station) }}
                                    />
                                  </Tooltip>
                                )}
                                <Tooltip title="编辑">
                                  <Button
                                    type="text"
                                    size="small"
                                    htmlType="button"
                                    aria-label="编辑场站"
                                    icon={<EditOutlined />}
                                    onClick={() => openEditStationDrawer(station)}
                                  />
                                </Tooltip>
                                <Popconfirm
                                  title={`确认删除场站「${station.name || '未命名场站'}」？`}
                                  okText="删除"
                                  cancelText="取消"
                                  okButtonProps={{ danger: true }}
                                  onConfirm={() => {
                                    editStations((rows) => rows.filter((row) => row.id !== station.id))
                                    if (stationDraft?.id === station.id) closeStationDrawer()
                                  }}
                                >
                                  <Tooltip title="删除">
                                    <Button
                                      danger
                                      type="text"
                                      size="small"
                                      htmlType="button"
                                      aria-label="删除场站"
                                      icon={<DeleteOutlined />}
                                    />
                                  </Tooltip>
                                </Popconfirm>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </section>
          )}
        </div>

        {/* ==================== TAB 2：双网卡分流 ==================== */}
        <div style={{ display: currentTab === 'dual_nic' ? 'flex' : 'none', flexDirection: 'column', gap: 14 }}>
          {interfaceError && (
            <Alert type="warning" showIcon message="本机网卡列表读取异常" description={interfaceError} />
          )}

          {nicConflict && (
            <Alert type="warning" showIcon message="专网网卡与外网网卡不能选择同一张" />
          )}

          <div className="nic-split-grid">
            <section className="nic-card private-card">
              <div className="nic-card-head">
                <span className="nic-card-badge">
                  <WifiOutlined style={{ color: 'var(--app-primary, #1f5fff)' }} />
                  专网网卡
                  <Tag bordered={false} color="blue" style={{ margin: 0, fontSize: 11.5 }}>随身 WiFi</Tag>
                </span>
                {currentWifi && (
                  <Tag bordered={false} color="green" style={{ margin: 0, fontSize: 11.5 }}>
                    {currentWifi}
                  </Tag>
                )}
              </div>
              <div className="nic-card-body">
                <Form.Item
                  label={
                    <span className="site-label-with-tip">
                      <span>无线网卡</span>
                      <Tip title="专门用于连接随身 WiFi 的无线网卡（如 WLAN 2），切站时只操作此卡" />
                    </span>
                  }
                >
                  <Space.Compact style={{ width: '100%' }}>
                    <Form.Item name="wifiInterfaceName" noStyle>
                      <Select
                        allowClear
                        showSearch
                        loading={interfacesLoading}
                        style={{ flex: 1, minWidth: 0 }}
                        placeholder="选择无线网卡"
                        options={interfaceSelectOptions}
                        notFoundContent={interfacesLoading ? '正在读取本机网卡…' : '未检测到网卡，可点右侧刷新'}
                      />
                    </Form.Item>
                    <RefreshIconButton
                      loading={interfacesLoading}
                      tooltip="刷新本机网卡列表"
                      onClick={() => { void refreshNetworkResources({ interfacesOnly: true, toast: true }) }}
                    />
                  </Space.Compact>
                </Form.Item>

                <Form.Item
                  label={
                    <span className="site-label-with-tip">
                      <span>专网域名</span>
                      <Tip title="域名解析 IP 将写入精确 /32 静态路由指向此网卡，多个用逗号分隔" />
                    </span>
                  }
                >
                  <Space.Compact style={{ width: '100%' }}>
                    <Form.Item name="privateDomains" noStyle>
                      <Input placeholder="pm.gd.csg.cn" />
                    </Form.Item>
                    <Button
                      htmlType="button"
                      onClick={() => {
                        const host = extractHost(String(form.getFieldValue('siteUrl') || ''))
                        form.setFieldValue('privateDomains', host)
                        setPrivateDomainsState(host)
                        setDirtyHint(true)
                      }}
                    >
                      同站点
                    </Button>
                  </Space.Compact>
                </Form.Item>

                {stationWifiList.length > 0 ? (
                  <div className="nic-station-link-box">
                    <span className="site-label-with-tip">
                      <span>随身 WiFi</span>
                      <Tip title="执行时自动按任务涉及的场站在这张无线网卡上切换对应随身 WiFi，无需在此重复填写" />
                    </span>
                    <Space size={6}>
                      <span style={{ color: 'var(--app-primary, #1f5fff)', fontWeight: 500 }}>
                        已绑定 {stationWifiList.length} 个场站
                      </span>
                      <Button
                        type="link"
                        style={{ padding: 0, height: 'auto', fontSize: 12 }}
                        onClick={() => {
                          if (onGoToSite) onGoToSite()
                          else setActiveTab('site')
                        }}
                      >
                        查看
                      </Button>
                    </Space>
                  </div>
                ) : (
                  <div className="site-grid-2">
                    <Form.Item
                      label={
                        <span className="site-label-with-tip">
                          <span>默认随身 WiFi</span>
                          <Tip title="未配置多场站时使用；已配置多场站时自动跟随各场站档案" />
                        </span>
                      }
                    >
                      <Space.Compact style={{ width: '100%' }}>
                        <Form.Item name="wifiSsid" noStyle>
                          <AutoComplete
                            allowClear
                            style={{ flex: 1, minWidth: 0 }}
                            popupMatchSelectWidth={false}
                            placeholder={wifiScanning ? '扫描中...' : '选择或输入 SSID'}
                            options={wifiOptions}
                            notFoundContent={
                              wifiScanning
                                ? '正在扫描附近 WiFi…'
                                : wifiError
                                  ? `扫描失败：${wifiError}`
                                  : '未扫到 WiFi，可点右侧刷新重试或手动输入'
                            }
                            onFocus={() => {
                              if (!wifiScanning && wifiNetworks.length === 0) {
                                void refreshWifiNetworks(privateNicState)
                              }
                            }}
                            filterOption={(input, option) =>
                              String(option?.value || '').toLowerCase().includes(input.toLowerCase())
                            }
                          />
                        </Form.Item>
                        <RefreshIconButton
                          loading={wifiScanning}
                          tooltip="重新扫描附近随身 WiFi"
                          onClick={() => { void refreshWifiNetworks(privateNicState, { forceScan: true, toast: true }) }}
                        />
                      </Space.Compact>
                    </Form.Item>
                    <Form.Item
                      name="wifiPassword"
                      label={
                        <span className="site-label-with-tip">
                          <span>WiFi 密码</span>
                          {wifiPasswordSaved && <span className="site-field-saved">已保存</span>}
                        </span>
                      }
                    >
                      <Input.Password
                        visibilityToggle={false}
                        placeholder={wifiPasswordSaved ? '留空不变' : '输入密码'}
                      />
                    </Form.Item>
                  </div>
                )}

                <div className="site-grid-2">
                  <Form.Item
                    name="wifiFailTaskOnError"
                    label={
                      <span className="site-label-with-tip">
                        <span>断网中止</span>
                        <Tip title="随身 WiFi 无法连接时直接中止任务，关闭则继续尝试" />
                      </span>
                    }
                    valuePropName="checked"
                  >
                    <Switch checkedChildren="中止" unCheckedChildren="继续" />
                  </Form.Item>
                  <Form.Item name="wifiConnectTimeoutSec" label="连接超时">
                    <Input placeholder="30" addonAfter="秒" />
                  </Form.Item>
                </div>
              </div>
            </section>

            <section className="nic-card public-card">
              <div className="nic-card-head">
                <span className="nic-card-badge">
                  <GlobalOutlined style={{ color: '#10b981' }} />
                  外网网卡
                  <Tag bordered={false} color="green" style={{ margin: 0, fontSize: 11.5 }}>办公室网络</Tag>
                </span>
                <Form.Item name="publicNetworkType" style={{ marginBottom: 0 }}>
                  <Segmented
                    options={[
                      { value: 'ethernet', label: '网线' },
                      { value: 'wifi', label: '办公 WiFi' }
                    ]}
                  />
                </Form.Item>
              </div>
              <div className="nic-card-body">
                <Form.Item
                  label={
                    <span className="site-label-with-tip">
                      <span>{publicNetworkTypeState === 'wifi' ? '办公无线网卡' : '有线网卡'}</span>
                      <Tip
                        title={
                          publicNetworkTypeState === 'wifi'
                            ? '双无线网卡场景：选择专门连接办公室 WiFi 的第二张无线网卡，不可与左侧专网无线网卡相同'
                            : '插办公室网线的以太网网卡，承担默认外网路由（上传 / 告警 / 更新）'
                        }
                      />
                    </span>
                  }
                >
                  <Space.Compact style={{ width: '100%' }}>
                    <Form.Item name="publicInterfaceName" noStyle>
                      <Select
                        allowClear
                        showSearch
                        loading={interfacesLoading}
                        style={{ flex: 1, minWidth: 0 }}
                        placeholder={publicNetworkTypeState === 'wifi' ? '选择办公无线网卡' : '选择以太网网卡'}
                        options={interfaceSelectOptions}
                        notFoundContent={interfacesLoading ? '正在读取本机网卡…' : '未检测到网卡，可点右侧刷新'}
                      />
                    </Form.Item>
                    <RefreshIconButton
                      loading={interfacesLoading}
                      tooltip="刷新本机网卡列表"
                      onClick={() => { void refreshNetworkResources({ interfacesOnly: true, toast: true }) }}
                    />
                  </Space.Compact>
                </Form.Item>

                {publicNetworkTypeState === 'wifi' && (
                  <div className="site-grid-2">
                    <Form.Item
                      label={
                        <span className="site-label-with-tip">
                          <span>办公 WiFi</span>
                          <Tip title="用于在这张办公无线网卡上自动连接办公室 WiFi，避免掉线影响上传与告警" />
                        </span>
                      }
                    >
                      <Space.Compact style={{ width: '100%' }}>
                        <Form.Item name="publicWifiSsid" noStyle>
                          <AutoComplete
                            allowClear
                            style={{ flex: 1, minWidth: 0 }}
                            popupMatchSelectWidth={false}
                            placeholder={publicWifiScanning ? '扫描中...' : '选择或输入 SSID'}
                            options={publicWifiOptions}
                            notFoundContent={
                              publicWifiScanning
                                ? '正在扫描本机 WiFi…'
                                : publicWifiError
                                  ? `扫描失败：${publicWifiError}`
                                  : '未扫到 WiFi，可点右侧刷新重试或手动输入'
                            }
                            onFocus={() => {
                              if (!publicWifiScanning && publicWifiNetworks.length === 0) {
                                void refreshPublicWifiNetworks(publicNicState)
                              }
                            }}
                            filterOption={(input, option) =>
                              String(option?.value || '').toLowerCase().includes(input.toLowerCase())
                            }
                          />
                        </Form.Item>
                        <RefreshIconButton
                          loading={publicWifiScanning}
                          tooltip="重新扫描附近办公 WiFi"
                          onClick={() => { void refreshPublicWifiNetworks(publicNicState, { forceScan: true, toast: true }) }}
                        />
                      </Space.Compact>
                    </Form.Item>
                    <Form.Item
                      name="publicWifiPassword"
                      label={
                        <span className="site-label-with-tip">
                          <span>WiFi 密码</span>
                          {publicWifiPasswordSaved && <span className="site-field-saved">已保存</span>}
                        </span>
                      }
                    >
                      <Input.Password
                        visibilityToggle={false}
                        placeholder={publicWifiPasswordSaved ? '留空不变' : '输入密码'}
                      />
                    </Form.Item>
                  </div>
                )}

                <div className="nic-flow-box">
                  <div className="nic-flow-row">
                    <span className="nic-flow-dest">{privateDomainsState.trim() || 'pm.gd.csg.cn'}</span>
                    <span className="nic-flow-nic" style={{ color: 'var(--app-primary, #1f5fff)' }}>
                      → {privateNicState.trim() || '未选'}
                      {stationWifiList.length > 0 ? ` (${stationWifiList.length}站随身WiFi)` : ''}
                    </span>
                  </div>
                  <div className="nic-flow-row">
                    <span className="nic-flow-dest">上传 / 更新 / 告警</span>
                    <span className="nic-flow-nic" style={{ color: '#059669' }}>
                      → {publicNicState.trim() || '默认外网'}
                      {publicNetworkTypeState === 'wifi'
                        ? (publicWifiSsidState.trim() ? ` (${publicWifiSsidState.trim()})` : ' (办公WiFi)')
                        : ' (网线)'}
                    </span>
                  </div>
                </div>
              </div>
            </section>
          </div>

          <section className="site-card">
            <div className={`site-card-head${!routeApplyReport && !showAdvancedRoutes ? ' collapsed-only' : ''}`}>
              <div className="site-card-title-wrap">
                <span className="site-card-title">
                  <SafetyCertificateOutlined style={{ color: 'var(--app-primary, #1f5fff)' }} />
                  <span>分流校验</span>
                  <Tip title="解析专网域名 IP 写入 /32 静态路由（Windows 需管理员权限），并同时验证专网与外网连通性" />
                </span>
                <Button
                  type="text"
                  style={{ color: '#667085', fontSize: 12 }}
                  icon={showAdvancedRoutes ? <DownOutlined /> : <RightOutlined />}
                  onClick={() => setShowAdvancedRoutes((v) => !v)}
                >
                  自定义规则 ({routeRules.length})
                </Button>
              </div>
              <Space size={8} wrap>
                <Button
                  htmlType="button"
                  loading={wifiTesting}
                  disabled={!settingsLoaded}
                  onClick={() => { void testWifiNow() }}
                >
                  测试 WiFi
                </Button>
                <Button
                  htmlType="button"
                  loading={wifiSwitchTesting}
                  disabled={!settingsLoaded}
                  onClick={() => { void testWifiSwitchNow() }}
                >
                  测试切网
                </Button>
                <Button
                  type="primary"
                  htmlType="button"
                  loading={routeApplying}
                  disabled={!settingsLoaded || nicConflict}
                  onClick={() => { void applyDualNicClosure() }}
                >
                  应用并校验
                </Button>
              </Space>
            </div>

            {(routeApplyReport || showAdvancedRoutes) && (
              <div className="site-card-body">
                {routeApplyReport && (
                  <div className="nic-closure-card">
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
                      <Space size={8}>
                        {routeApplyReport.status === 'ok' ? (
                          <Tag color="success" icon={<CheckCircleOutlined />} style={{ margin: 0 }}>通过</Tag>
                        ) : routeApplyReport.status === 'degraded' ? (
                          <Tag color="warning" style={{ margin: 0 }}>仅专网通</Tag>
                        ) : (
                          <Tag color="error" icon={<CloseCircleOutlined />} style={{ margin: 0 }}>未通过</Tag>
                        )}
                        <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--app-text, #1a1d21)' }}>
                          {routeApplyReport.message || `已应用 ${routeApplyReport.applied} 条`}
                        </span>
                      </Space>
                      {routeApplyReport.details?.length > 0 && (
                        <Button
                          type="link"
                          onClick={() => setShowRawDetails((v) => !v)}
                        >
                          {showRawDetails ? '收起日志' : `日志 (${routeApplyReport.details.length})`}
                        </Button>
                      )}
                    </div>

                    {(routeApplyReport.results || []).map((item) => (
                      <div key={`${item.domain}-${item.interface_name}`} className="nic-result-row">
                        <div className="nic-result-top">
                          <Space size={8} wrap>
                            <span style={{ fontWeight: 600, fontSize: 13 }}>{item.domain}</span>
                            <Tag bordered={false} style={{ margin: 0 }}>{item.interface_name}</Tag>
                            {item.current_ssid && (
                              <Tag bordered={false} color="blue" style={{ margin: 0 }}>{item.current_ssid}</Tag>
                            )}
                          </Space>
                          <Space size={6} wrap>
                            <Tag color={item.routes_ok ? 'success' : 'error'} style={{ margin: 0 }}>
                              路由 {item.routes_ok ? '✓' : '✗'}
                            </Tag>
                            <Tag color={item.private_ok ? 'success' : 'error'} style={{ margin: 0 }}>
                              专网 {item.private_ok ? '✓' : '✗'}
                            </Tag>
                            <Tag color={item.public_ok ? 'success' : 'warning'} style={{ margin: 0 }}>
                              外网 {item.public_ok ? '✓' : '✗'}
                            </Tag>
                          </Space>
                        </div>
                        <div className="nic-result-meta">
                          <span>IP：{item.resolved_ips?.length ? item.resolved_ips.join(', ') : '-'}</span>
                          {item.gateway && <span>网关：{item.gateway}</span>}
                          {item.error && <span style={{ color: '#cf1322' }}>{item.error}</span>}
                        </div>
                      </div>
                    ))}

                    {showRawDetails && routeApplyReport.details?.length > 0 && (
                      <pre
                        style={{
                          margin: 0,
                          padding: 10,
                          background: 'var(--app-surface, #ffffff)',
                          border: '1px solid var(--app-border-subtle, #eceee9)',
                          borderRadius: 6,
                          fontSize: 11.5,
                          color: 'var(--app-text-secondary, #4b5563)',
                          whiteSpace: 'pre-wrap',
                          maxHeight: 200,
                          overflow: 'auto'
                        }}
                      >
                        {routeApplyReport.details.join('\n')}
                      </pre>
                    )}
                  </div>
                )}

                {showAdvancedRoutes && (
                  <div
                    style={{
                      marginTop: routeApplyReport ? 14 : 0,
                      paddingTop: routeApplyReport ? 12 : 0,
                      borderTop: routeApplyReport ? '1px solid var(--app-border-subtle, #eff0ec)' : 'none',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 8
                    }}
                  >
                    {routeRules.map((rule, idx) => (
                      <div key={idx} className="nic-adv-row">
                        <Input
                          placeholder="域名"
                          value={rule.domain_pattern}
                          onChange={(e) => {
                            const next = [...routeRules]
                            next[idx] = { ...next[idx], domain_pattern: e.target.value }
                            setRouteRules(next)
                            setRouteRulesDirty(true)
                            setDirtyHint(true)
                          }}
                        />
                        <Space.Compact style={{ width: '100%' }}>
                          <Select
                            allowClear
                            showSearch
                            loading={interfacesLoading}
                            style={{ flex: 1, minWidth: 0 }}
                            placeholder="网卡"
                            value={rule.interface_name || undefined}
                            options={interfaces.map((i) => ({ label: i.name, value: i.name }))}
                            onChange={(v) => {
                              const next = [...routeRules]
                              next[idx] = { ...next[idx], interface_name: v || '' }
                              setRouteRules(next)
                              setRouteRulesDirty(true)
                              setDirtyHint(true)
                            }}
                          />
                          <RefreshIconButton
                            loading={interfacesLoading}
                            tooltip="刷新本机网卡列表"
                            onClick={() => { void refreshNetworkResources({ interfacesOnly: true, toast: true }) }}
                          />
                        </Space.Compact>
                        <Space.Compact style={{ width: '100%' }}>
                          <AutoComplete
                            allowClear
                            style={{ flex: 1, minWidth: 0 }}
                            popupMatchSelectWidth={false}
                            placeholder={wifiScanning ? '扫描中...' : 'SSID（可选）'}
                            value={rule.expected_ssid || ''}
                            options={wifiOptions}
                            notFoundContent={wifiScanning ? '正在扫描附近 WiFi…' : '未扫到 WiFi，可点右侧刷新或手填'}
                            filterOption={(input, option) =>
                              String(option?.value || '').toLowerCase().includes(input.toLowerCase())
                            }
                            onChange={(val) => {
                              const next = [...routeRules]
                              next[idx] = { ...next[idx], expected_ssid: String(val ?? '') }
                              setRouteRules(next)
                              setRouteRulesDirty(true)
                              setDirtyHint(true)
                            }}
                          />
                          <RefreshIconButton
                            loading={wifiScanning}
                            tooltip="重新扫描附近 WiFi"
                            onClick={() => {
                              void refreshWifiNetworks(rule.interface_name || privateNicState, {
                                forceScan: true,
                                toast: true
                              })
                            }}
                          />
                        </Space.Compact>
                        <Popconfirm
                          title="确认删除此条分流规则？"
                          okText="删除"
                          cancelText="取消"
                          okButtonProps={{ danger: true }}
                          onConfirm={() => {
                            setRouteRules(routeRules.filter((_, i) => i !== idx))
                            setRouteRulesDirty(true)
                            setDirtyHint(true)
                          }}
                        >
                          <Tooltip title="删除">
                            <Button
                              danger
                              type="text"
                              icon={<DeleteOutlined />}
                            />
                          </Tooltip>
                        </Popconfirm>
                      </div>
                    ))}
                    <div>
                      <Button
                        icon={<PlusOutlined />}
                        onClick={() => {
                          setRouteRules([
                            ...routeRules,
                            {
                              domain_pattern: '',
                              interface_name: privateNicState || '',
                              expected_ssid: '',
                              enabled: true
                            }
                          ])
                          setRouteRulesDirty(true)
                          setDirtyHint(true)
                        }}
                      >
                        添加规则
                      </Button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </section>
        </div>

        {/* ==================== TAB 3：硬件与工作站（运维专用） ==================== */}
        <div style={{ display: currentTab === 'workbench' ? 'flex' : 'none', flexDirection: 'column', gap: 18 }}>
          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">硬件适配与装机诊断</span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>硬件适配模式</span>
                    <Tip title="自动：本机模拟站自动跳过硬件依赖；真实硬件：强制使用本机 WiFi/双网卡/UKey；纯软件：跳过硬件检测，用于无硬件独立测软件" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Form.Item name="hardwareMode" style={{ marginBottom: 0 }}>
                    <Segmented
                      options={[
                        { value: 'auto', label: '自动' },
                        { value: 'real', label: '真实硬件' },
                        { value: 'virtual', label: '纯软件' }
                      ]}
                    />
                  </Form.Item>
                </div>
              </div>

              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>硬件与 UKey 诊断</span>
                    <Tip title="检查本机网卡、UKey 证书区分能力及多场站选择窗效果" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Space size={6} wrap>
                    <Button
                      loading={hardwareTesting}
                      disabled={!settingsLoaded}
                      onClick={() => { void runHardwareSelfTest() }}
                    >
                      硬件自检
                    </Button>
                    <Button
                      icon={<UsbOutlined />}
                      loading={ukeyChecking}
                      onClick={() => { void checkInsertedUkeys() }}
                    >
                      检测 UKey
                    </Button>
                    {ukeyChecked && (
                      <Button
                        icon={<DownloadOutlined />}
                        loading={ukeyDownloading}
                        onClick={() => { void downloadUkeyBundle() }}
                      >
                        UKey 诊断包
                      </Button>
                    )}
                    <Button
                      icon={<EyeOutlined />}
                      loading={stationPicking}
                      onClick={() => { void previewStationWindow() }}
                    >
                      预览场站窗
                    </Button>
                  </Space>
                </div>
              </div>
            </div>
          </section>

          <section className="apple-section">
            <div className="apple-section-head">
              <span className="apple-section-title">WifiRack 移动工作站联动</span>
            </div>
            <div className="apple-group">
              <div className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>启用工作站联动</span>
                    <Tip title="接入 WifiRack 移动工作站后开启，可按 SSID 自动唤醒随身 WiFi" />
                  </span>
                </div>
                <div className="apple-row-control">
                  <Form.Item name="workbenchEnabled" valuePropName="checked" style={{ marginBottom: 0 }}>
                    <Switch checkedChildren="开" unCheckedChildren="关" />
                  </Form.Item>
                </div>
              </div>

              <div className="apple-channel-body" style={{ display: workbenchEnabledState ? 'block' : 'none' }}>
                <div className="site-grid-3">
                  <Form.Item label="通信方式" name="workbenchTransport">
                    <Select
                      options={[
                        { label: '自动（串口优先）', value: 'auto' },
                        { label: 'HTTP', value: 'http' },
                        { label: 'USB 串口', value: 'serial' }
                      ]}
                    />
                  </Form.Item>
                  <Form.Item label="HTTP 地址" name="workbenchUrl">
                    <Input placeholder="http://wifirack.local" />
                  </Form.Item>
                  <Form.Item label="API Token" name="workbenchToken">
                    <Input.Password placeholder="留空不变" />
                  </Form.Item>
                  <Form.Item
                    label={
                      <span className="site-label-with-tip">
                        <span>USB 串口</span>
                        <Tip title="留空或填 auto 自动探测串口号，也可从下拉选择或手填如 COM5" />
                      </span>
                    }
                  >
                    <Space.Compact style={{ width: '100%' }}>
                      <Form.Item name="workbenchSerialPort" noStyle>
                        <AutoComplete
                          allowClear
                          style={{ flex: 1, minWidth: 0 }}
                          popupMatchSelectWidth={false}
                          placeholder={serialPortsLoading ? '扫描串口中...' : 'auto / COM5'}
                          options={serialPortOptions}
                          notFoundContent={
                            serialPortsLoading
                              ? '正在扫描本机串口…'
                              : serialPortsError
                                ? `扫描失败：${serialPortsError}`
                                : '未检测到串口，可填 auto 或点右侧刷新'
                          }
                          onFocus={() => {
                            if (!serialPortsLoading && serialPorts.length === 0) {
                              void refreshSerialPorts(false)
                            }
                          }}
                          filterOption={(input, option) =>
                            String(option?.label || option?.value || '').toLowerCase().includes(input.toLowerCase())
                          }
                        />
                      </Form.Item>
                      <RefreshIconButton
                        loading={serialPortsLoading}
                        tooltip="重新扫描本机 USB 串口"
                        onClick={() => { void refreshSerialPorts(true) }}
                      />
                    </Space.Compact>
                  </Form.Item>
                  <Form.Item label="唤醒超时" name="workbenchWakeTimeoutSec">
                    <Input placeholder="45" addonAfter="秒" />
                  </Form.Item>
                </div>

                <div className="site-workbench-actions">
                  <Button
                    htmlType="button"
                    icon={<ApiOutlined />}
                    disabled={!settingsLoaded}
                    loading={workbenchBusy}
                    onClick={() => { void runWorkbenchAction('status') }}
                  >
                    测试连通
                  </Button>
                  <Button
                    htmlType="button"
                    icon={<CloudSyncOutlined />}
                    disabled={!settingsLoaded}
                    loading={workbenchBusy}
                    onClick={() => { void runWorkbenchAction('sync') }}
                  >
                    同步场站
                  </Button>
                  <Button
                    htmlType="button"
                    icon={<RadarChartOutlined />}
                    disabled={!settingsLoaded}
                    loading={workbenchBusy}
                    onClick={() => { void runWorkbenchAction('discover') }}
                  >
                    动态认槽
                  </Button>
                  <Button
                    htmlType="button"
                    icon={<ThunderboltOutlined />}
                    disabled={!settingsLoaded}
                    loading={workbenchBusy}
                    onClick={() => { void runWorkbenchAction('wake_all') }}
                  >
                    全部唤醒
                  </Button>
                </div>
              </div>
            </div>
          </section>
        </div>
      </Form>

      <Drawer
        open={stationDrawerOpen}
        onClose={closeStationDrawer}
        title={
          stationDrawerMode === 'create'
            ? '新增场站'
            : `编辑场站${stationDraft?.name.trim() ? ` · ${stationDraft.name.trim()}` : ''}`
        }
        width={440}
        footer={
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <div>
              {stationDrawerMode === 'edit' && stationDraft?.wifiSsid.trim() && (
                <Button
                  htmlType="button"
                  icon={<ThunderboltOutlined />}
                  disabled={!settingsLoaded}
                  loading={workbenchWakingId === stationDraft.id}
                  onClick={() => { void wakeSingleStation(stationDraft) }}
                >
                  唤醒
                </Button>
              )}
            </div>
            <Space size={8}>
              <Button htmlType="button" onClick={closeStationDrawer}>
                取消
              </Button>
              <Button type="primary" htmlType="button" onClick={commitStationDrawer}>
                确定
              </Button>
            </Space>
          </div>
        }
      >
        {stationDraft && (
          <div className="site-drawer-form">
            <div className="site-field">
              <span className="site-field-label">场站名称</span>
              <Input
                placeholder="场站名称"
                value={stationDraft.name}
                onChange={(event) => updateStationDraft({ name: event.target.value })}
              />
            </div>

            <div className="site-field">
              <span className="site-field-label">
                <span className="site-label-with-tip">
                  <span>证书单位</span>
                  <Tip title="填证书弹窗「单位」列中可唯一命中的关键词" />
                </span>
              </span>
              <Input
                placeholder="如 阳江"
                value={stationDraft.orgName}
                onChange={(event) => updateStationDraft({ orgName: event.target.value })}
              />
            </div>

            <div className="site-field">
              <span className="site-field-label">
                <span className="site-label-with-tip">
                  <span>UKey 设备</span>
                  <Tip title="选择外部 USB / UKey 特征码；同型号无序列号 UKey 请固定 USB 口" />
                </span>
              </span>
              <Space.Compact style={{ width: '100%' }}>
                <AutoComplete
                  allowClear
                  style={{ flex: 1, minWidth: 0 }}
                  value={stationDraft.deviceId}
                  placeholder={usbLoading ? '读取中...' : '选择或粘贴'}
                  options={usbOptions}
                  virtual={false}
                  notFoundContent={
                    usbLoading
                      ? '正在扫描 USB / UKey…'
                      : usbError
                        ? `读取失败：${usbError}`
                        : '未检测到外部 USB / UKey，插稳后可点右侧刷新'
                  }
                  onFocus={() => {
                    if (!usbLoading && usbDevices.length === 0) {
                      void refreshUsbDevices(false)
                    }
                  }}
                  filterOption={(input, option) => {
                    if (!option || !('searchText' in option)) return false
                    return typeof option.searchText === 'string'
                      && option.searchText.includes(input.toLowerCase())
                  }}
                  onChange={(value) => updateStationDraft({ deviceId: String(value ?? '') })}
                />
                <RefreshIconButton
                  loading={usbLoading}
                  tooltip="重新扫描已插入的 USB / UKey"
                  onClick={() => { void refreshUsbDevices(true) }}
                />
              </Space.Compact>
            </div>

            <div className="site-field">
              <span className="site-field-label">
                <span className="site-label-with-tip">
                  <span>随身 WiFi</span>
                  <Tip title="未看到目标随身 WiFi 时，点击右侧刷新按钮重新扫描附近热点，也可直接手动输入 SSID" />
                </span>
              </span>
              <Space.Compact style={{ width: '100%' }}>
                <AutoComplete
                  allowClear
                  style={{ flex: 1, minWidth: 0 }}
                  popupMatchSelectWidth={false}
                  value={stationDraft.wifiSsid}
                  placeholder={wifiScanning ? '扫描中...' : '选择或输入 SSID'}
                  options={wifiOptions}
                  notFoundContent={
                    wifiScanning
                      ? '正在扫描附近 WiFi…'
                      : wifiError
                        ? `扫描失败：${wifiError}`
                        : '未扫到 WiFi，可点右侧刷新重试或手动输入'
                  }
                  onFocus={() => {
                    if (!wifiScanning && wifiNetworks.length === 0) {
                      void refreshWifiNetworks(privateNicState)
                    }
                  }}
                  filterOption={(input, option) =>
                    String(option?.value || '').toLowerCase().includes(input.toLowerCase())
                  }
                  onChange={(value) => updateStationDraft({ wifiSsid: String(value ?? '') })}
                />
                <RefreshIconButton
                  loading={wifiScanning}
                  tooltip="重新扫描附近随身 WiFi"
                  onClick={() => { void refreshWifiNetworks(privateNicState, { forceScan: true, toast: true }) }}
                />
              </Space.Compact>
            </div>

            <div className="site-field">
              <span className="site-field-label">
                <span>WiFi 密码</span>
                {stationDraft.wifiPasswordSaved && <span className="site-field-saved">已保存</span>}
              </span>
              <Input.Password
                visibilityToggle={false}
                placeholder={stationDraft.wifiPasswordSaved ? '留空不变' : '输入密码'}
                value={stationDraft.wifiPassword}
                onChange={(event) => updateStationDraft({ wifiPassword: event.target.value })}
              />
            </div>

            <div className="site-field">
              <span className="site-field-label">
                <span>证书密码</span>
                {stationDraft.certPasswordSaved && <span className="site-field-saved">已保存</span>}
              </span>
              <Input.Password
                visibilityToggle={false}
                placeholder={stationDraft.certPasswordSaved ? '留空不变' : '输入密码'}
                value={stationDraft.certPassword}
                onChange={(event) => updateStationDraft({ certPassword: event.target.value })}
              />
            </div>
          </div>
        )}
      </Drawer>
    </div>
  )
}
