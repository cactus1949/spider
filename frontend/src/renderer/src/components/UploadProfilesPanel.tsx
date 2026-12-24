import { forwardRef, useCallback, useEffect, useImperativeHandle, useState, type ReactNode } from 'react'
import { AutoComplete, Button, Card, Checkbox, Empty, Form, Input, Modal, Popconfirm, Segmented, Select, Space, Tooltip, App as AntApp } from 'antd'
import {
  ApiOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  GlobalOutlined,
  InfoCircleOutlined,
  LinkOutlined,
  PlusOutlined,
  ReloadOutlined,
  SaveOutlined,
  WifiOutlined
} from '@ant-design/icons'
import { api, type UploadHeader, type UploadNetworkMode, type UploadParam, type UploadProfile } from '../services/api'

export interface UploadProfilesHandle {
  save: () => Promise<void>
}

type Draft = UploadProfile

const HEADER_COLUMNS = 'minmax(0, 1fr) minmax(0, 1.4fr) 52px 32px'
const PARAM_COLUMNS = 'minmax(0, 1fr) minmax(0, 1.3fr) 112px 52px 32px'

function newId(prefix: string): string {
  return `${prefix}_${Math.random().toString(16).slice(2, 14)}`
}

function emptyHeader(): UploadHeader {
  return { id: newId('uh'), name: '', value: '', secret: false, saved: false }
}

function emptyParam(): UploadParam {
  return { id: newId('upm'), name: '', value: '', in: 'query', secret: false, saved: false }
}

function emptyDraft(): Draft {
  return {
    id: newId('up'),
    name: '',
    url: '',
    remark: '',
    fileFieldName: 'file',
    headers: [],
    params: [],
    networkMode: 'default',
    wifiSsid: '',
    wifiPassword: '',
    wifiPasswordSaved: false,
    wifiInterface: '',
    bindInterface: ''
  }
}

function normalizeHeader(raw: Partial<UploadHeader> | null | undefined): UploadHeader {
  const secret = Boolean(raw?.secret)
  return {
    id: raw?.id || newId('uh'),
    name: raw?.name || '',
    value: secret ? '' : (raw?.value ?? ''),
    secret,
    saved: Boolean(raw?.saved) || (secret && Boolean(raw?.value))
  }
}

function normalizeParam(raw: Partial<UploadParam> | null | undefined): UploadParam {
  const secret = Boolean(raw?.secret)
  return {
    id: raw?.id || newId('upm'),
    name: raw?.name || '',
    value: secret ? '' : (raw?.value ?? ''),
    in: raw?.in === 'form' ? 'form' : 'query',
    secret,
    saved: Boolean(raw?.saved) || (secret && Boolean(raw?.value))
  }
}

function resolveNetworkMode(raw: Partial<UploadProfile>): UploadNetworkMode {
  if (raw.networkMode === 'wifi' || raw.networkMode === 'interface' || raw.networkMode === 'default') {
    return raw.networkMode
  }
  if ((raw.wifiSsid || '').trim()) return 'wifi'
  if ((raw.bindInterface || '').trim()) return 'interface'
  return 'default'
}

function normalize(raw: UploadProfile): Draft {
  return {
    ...emptyDraft(),
    ...raw,
    remark: typeof raw.remark === 'string' ? raw.remark : '',
    networkMode: resolveNetworkMode(raw),
    wifiPassword: '',
    bindInterface: typeof raw.bindInterface === 'string' ? raw.bindInterface : '',
    fileFieldName: (raw.fileFieldName || 'file').trim() || 'file',
    headers: Array.isArray(raw.headers) ? raw.headers.map((item) => normalizeHeader(item)) : [],
    params: Array.isArray(raw.params) ? raw.params.map((item) => normalizeParam(item)) : []
  }
}

function compact(row: Draft): Draft {
  const mode = resolveNetworkMode(row)
  return {
    ...row,
    name: row.name.trim(),
    url: row.url.trim(),
    remark: (row.remark || '').trim(),
    fileFieldName: row.fileFieldName.trim(),
    networkMode: mode,
    wifiSsid: mode === 'wifi' ? (row.wifiSsid || '').trim() : '',
    wifiPassword: mode === 'wifi' ? (row.wifiPassword || '') : '',
    wifiPasswordSaved: mode === 'wifi' ? Boolean(row.wifiPasswordSaved) : false,
    wifiInterface: mode === 'wifi' ? (row.wifiInterface || '').trim() : '',
    bindInterface: mode === 'interface' ? (row.bindInterface || '').trim() : '',
    headers: row.headers
      .map((item) => ({ ...item, name: item.name.trim() }))
      .filter((item) => item.name || item.value.trim()),
    params: row.params
      .map((item) => ({
        ...item,
        name: item.name.trim(),
        in: item.in === 'form' ? 'form' as const : 'query' as const
      }))
      .filter((item) => item.name || item.value.trim())
  }
}

function validateDraft(row: Draft): string | null {
  const name = row.name.trim()
  if (!name) return '上传配置名称不能为空'
  const url = row.url.trim()
  if (!url) return `上传配置「${name}」的接口 URL 不能为空`
  if (!/^https?:\/\//i.test(url)) {
    return `上传配置「${name}」的接口 URL 必须以 http:// 或 https:// 开头`
  }
  const field = row.fileFieldName.trim()
  if (!field) return `上传配置「${name}」的文件字段名不能为空`
  const headerNames = new Set<string>()
  for (const header of row.headers) {
    if (!header.name) return '请求头名称不能为空'
    const key = header.name.toLowerCase()
    if (headerNames.has(key)) return `请求头名称重复: ${header.name}`
    headerNames.add(key)
  }
  const paramKeys = new Set<string>()
  for (const param of row.params) {
    if (!param.name) return '参数名称不能为空'
    const where = param.in === 'form' ? '表单参数' : '查询参数'
    const key = `${param.in}:${param.name}`
    if (paramKeys.has(key)) return `${where}名称重复: ${param.name}`
    paramKeys.add(key)
    if (param.in === 'form' && param.name === field) return `表单参数「${param.name}」与文件字段名冲突`
  }
  const mode = resolveNetworkMode(row)
  if (mode === 'wifi' && !(row.wifiSsid || '').trim()) {
    return `上传配置「${name}」已选择切换 WiFi，请填写或选择 WiFi 名称`
  }
  if (mode === 'interface' && !(row.bindInterface || '').trim()) {
    return `上传配置「${name}」已选择指定网卡，请选择一张本机网卡`
  }
  return null
}

function networkSummary(row: Draft): string {
  const mode = resolveNetworkMode(row)
  if (mode === 'wifi') {
    const ssid = (row.wifiSsid || '').trim()
    const iface = (row.wifiInterface || '').trim()
    return `切 WiFi：${ssid || '未填'}${iface ? `（${iface}）` : ''}`
  }
  if (mode === 'interface') {
    return `指定网卡：${(row.bindInterface || '').trim() || '未选'}`
  }
  return '默认网络（沿用系统/双网卡外网）'
}

function requestSummary(row: Draft): string {
  const field = row.fileFieldName.trim() || 'file'
  const headerCount = row.headers.filter((item) => item.name.trim()).length
  const paramCount = row.params.filter((item) => item.name.trim()).length
  return `字段 ${field} · 请求头 ${headerCount} · 参数 ${paramCount}`
}

function InfoLine({
  icon,
  label,
  value,
  title
}: {
  icon: ReactNode
  label: string
  value: ReactNode
  title?: string
}): JSX.Element {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
      <span style={{ color: '#8A8F95', fontSize: 12, flexShrink: 0, display: 'inline-flex' }}>{icon}</span>
      <span style={{ color: '#8A8F95', width: 48, flexShrink: 0 }}>{label}</span>
      <span
        title={title}
        style={{
          color: 'var(--app-text, #1A1D21)',
          minWidth: 0,
          flex: 1,
          overflow: 'hidden',
          textOverflow: 'ellipsis',
          whiteSpace: 'nowrap'
        }}
      >
        {value}
      </span>
    </div>
  )
}

function SectionLabel({ children, tip }: { children: string; tip?: string }): JSX.Element {
  return (
    <div style={{ margin: '2px 0 10px', fontSize: 13, fontWeight: 600, color: 'var(--app-text, #3f4650)', display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <span>{children}</span>
      {tip && (
        <Tooltip title={tip}>
          <InfoCircleOutlined style={{ color: '#8c95a2', fontSize: 12, cursor: 'help' }} />
        </Tooltip>
      )}
    </div>
  )
}

function SecretValueInput({
  secret,
  saved,
  value,
  onChange
}: {
  secret: boolean
  saved: boolean
  value: string
  onChange: (value: string) => void
}): JSX.Element {
  const placeholder = secret ? (saved ? '已保存，留空保持' : '值') : '值'
  if (secret) {
    return (
      <Input.Password
        value={value}
        placeholder={placeholder}
        visibilityToggle={false}
        autoComplete="new-password"
        onChange={(event) => onChange(event.target.value)}
      />
    )
  }
  return (
    <Input
      value={value}
      placeholder={placeholder}
      onChange={(event) => onChange(event.target.value)}
    />
  )
}

function ColumnLabels({ columns, labels }: { columns: string; labels: string[] }): JSX.Element {
  return (
    <div
      style={{
        display: 'grid',
        gridTemplateColumns: columns,
        gap: 8,
        marginBottom: 6,
        color: '#8A8F95',
        fontSize: 12
      }}
    >
      {labels.map((label) => (
        <span key={label}>{label}</span>
      ))}
    </div>
  )
}

const UploadProfilesPanel = forwardRef<UploadProfilesHandle, { open: boolean; pageMode?: boolean }>(function UploadProfilesPanel(
  { open, pageMode = false },
  ref
) {
  const { message, modal } = AntApp.useApp()
  const [rows, setRows] = useState<Draft[]>([])
  const [editor, setEditor] = useState<Draft | null>(null)
  const [testingUploadId, setTestingUploadId] = useState('')
  const [testingWifi, setTestingWifi] = useState(false)
  const [interfaces, setInterfaces] = useState<Array<{ name: string; desc: string; status: string; index: number }>>([])
  const [interfacesLoading, setInterfacesLoading] = useState(false)
  const [wifiOptions, setWifiOptions] = useState<Array<{ value: string; label: string }>>([])
  const [wifiScanning, setWifiScanning] = useState(false)
  const [saving, setSaving] = useState(false)
  const [dirty, setDirty] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState(false)

  const refreshInterfaces = useCallback(async (toast = false): Promise<void> => {
    setInterfacesLoading(true)
    try {
      const res = await api.listInterfaces()
      setInterfaces(res.interfaces || [])
      if (toast) message.success(`已检测到 ${(res.interfaces || []).length} 张本机网卡`)
    } catch (err: unknown) {
      if (toast) message.warning(err instanceof Error ? err.message : '读取网卡列表失败')
    } finally {
      setInterfacesLoading(false)
    }
  }, [message])

  const refreshWifiList = useCallback(async (ifaceName = '', forceScan = false): Promise<void> => {
    setWifiScanning(true)
    try {
      const res = await api.listWifiNetworks(ifaceName, { realOnly: true, forceScan })
      const opts = (res.networks || [])
        .map((n) => ({
          value: n.ssid,
          label: `${n.ssid}${n.current ? '（当前已连）' : ''}${n.signal ? ` · ${n.signal}` : ''}`
        }))
        .filter((o) => o.value)
      setWifiOptions(opts)
      if (forceScan) message.success(opts.length ? `扫描到 ${opts.length} 个附近 WiFi` : '未扫描到附近 WiFi，可手动输入')
    } catch (err: unknown) {
      if (forceScan) message.warning(err instanceof Error ? err.message : '扫描 WiFi 失败')
    } finally {
      setWifiScanning(false)
    }
  }, [message])

  useEffect(() => {
    if (!editor) return
    const mode = resolveNetworkMode(editor)
    if ((mode === 'interface' || mode === 'wifi') && interfaces.length === 0 && !interfacesLoading) {
      void refreshInterfaces(false)
    }
  }, [editor, interfaces.length, interfacesLoading, refreshInterfaces])

  useEffect(() => {
    if (!open) {
      setLoaded(false)
      setLoadError(false)
      setEditor(null)
      return
    }
    let cancelled = false
    setLoaded(false)
    setLoadError(false)
    void api.listUploadProfiles().then((res) => {
      if (cancelled) return
      const next = (res.profiles || []).map(normalize)
      setRows(next)
      setLoaded(true)
    }).catch(() => {
      if (cancelled) return
      setLoadError(true)
      message.warning('上传配置读取失败')
    })
    return () => { cancelled = true }
  }, [open, message])

  const persistRows = async (): Promise<void> => {
    if (!loaded) return
    const nextRows = rows.map(compact)
    for (const row of nextRows) {
      const error = validateDraft(row)
      if (error) throw new Error(error)
    }
    const res = await api.saveUploadProfiles(nextRows)
    const next = (res.profiles || []).map(normalize)
    setRows(next)
    setDirty(false)
    setEditor((current) => current && next.some((row) => row.id === current.id) ? current : null)
  }

  useImperativeHandle(ref, () => ({
    save: persistRows
  }), [loaded, rows])

  const saveInPage = async (): Promise<void> => {
    setSaving(true)
    try {
      await persistRows()
      message.success('上传配置已保存')
    } catch (error: unknown) {
      message.error(error instanceof Error ? error.message : String(error))
    } finally {
      setSaving(false)
    }
  }

  const isNew = editor ? !rows.some((row) => row.id === editor.id) : false

  const patchEditor = (partial: Partial<Draft>): void => {
    setEditor((prev) => prev ? { ...prev, ...partial } : prev)
  }

  const openCreate = (): void => {
    setEditor(emptyDraft())
  }

  const openEdit = (row: Draft): void => {
    setEditor({
      ...row,
      headers: row.headers.map((item) => ({ ...item })),
      params: row.params.map((item) => ({ ...item }))
    })
  }

  const closeEditor = (): void => {
    setEditor(null)
  }

  const commitEditor = (): void => {
    if (!editor) return
    const next = compact(editor)
    const error = validateDraft(next)
    if (error) {
      message.warning(error)
      return
    }
    setRows((prev) => prev.some((row) => row.id === next.id)
      ? prev.map((row) => row.id === next.id ? next : row)
      : [...prev, next])
    setDirty(true)
    setEditor(null)
  }

  const confirmDelete = (row: Draft): void => {
    modal.confirm({
      title: `删除上传配置「${row.name.trim() || '未命名配置'}」？`,
      content: pageMode ? '删除后需点击右上角「保存」才会生效。' : '删除后要点右下角「保存」才会生效。',
      okText: '删除',
      cancelText: '取消',
      okButtonProps: { danger: true },
      zIndex: 2000,
      onOk: () => {
        setRows((prev) => prev.filter((item) => item.id !== row.id))
        setDirty(true)
        setEditor((current) => current?.id === row.id ? null : current)
      }
    })
  }

  const testUpload = async (profile: Draft): Promise<void> => {
    const next = compact(profile)
    const error = validateDraft(next)
    if (error) {
      message.warning(error)
      return
    }
    setTestingUploadId(profile.id)
    try {
      const res = await api.testUploadProfile({ profile: next })
      const extra = [res.wifiMessage, res.restoreMessage].filter(Boolean).join('；')
      if (res.ok) message.success(extra ? `${res.message || '测试上传成功'}（${extra}）` : (res.message || '测试上传成功'))
      else message.error(res.message || '测试上传失败')
    } catch (error: unknown) {
      message.error('测试上传失败: ' + (error instanceof Error ? error.message : String(error)))
    } finally {
      setTestingUploadId('')
    }
  }

  const testWifi = async (profile: Draft): Promise<void> => {
    const next = compact(profile)
    if (!(next.wifiSsid || '').trim()) {
      message.warning('请先填写或选择目标 WiFi 名称')
      return
    }
    setTestingWifi(true)
    try {
      const res = await api.testUploadWifi({ profile: next })
      if (res.ok) message.success(res.message || 'WiFi 切换测试成功')
      else message.error(res.message || 'WiFi 切换测试失败')
    } catch (error: unknown) {
      message.error('WiFi 切换测试失败: ' + (error instanceof Error ? error.message : String(error)))
    } finally {
      setTestingWifi(false)
    }
  }

  const updateHeader = (id: string, partial: Partial<UploadHeader>): void => {
    setEditor((prev) => prev ? {
      ...prev,
      headers: prev.headers.map((item) => item.id === id ? { ...item, ...partial } : item)
    } : prev)
  }

  const updateParam = (id: string, partial: Partial<UploadParam>): void => {
    setEditor((prev) => prev ? {
      ...prev,
      params: prev.params.map((item) => item.id === id ? { ...item, ...partial } : item)
    } : prev)
  }

  return (
    <div className={pageMode ? 'settings-pane' : undefined} style={pageMode ? undefined : { display: 'flex', flexDirection: 'column', gap: 0 }}>
      {pageMode ? (
        <div className="apple-pane-header">
          <div className="apple-pane-header-row">
            <div className="apple-pane-title-line">
              <h2 className="apple-pane-title">数据上传</h2>
              <Tooltip title="使用 multipart/form-data 上传（默认文件字段 file，文件夹自动打包为 zip）；网络沿用外网链路">
                <InfoCircleOutlined className="apple-tip-icon" />
              </Tooltip>
              {loaded && rows.length > 0 && (
                <span className="apple-status-pill">{rows.length} 个目标</span>
              )}
              {dirty && <span className="site-pill dirty">未保存</span>}
            </div>
            <Space size={8}>
              <Button
                icon={<PlusOutlined />}
                disabled={!loaded}
                onClick={openCreate}
              >
                新增配置
              </Button>
              <Button
                type="primary"
                icon={<SaveOutlined />}
                disabled={!loaded}
                loading={saving}
                onClick={() => { void saveInPage() }}
              >
                保存
              </Button>
            </Space>
          </div>
        </div>
      ) : (
        <div
          style={{
            display: 'flex',
            alignItems: 'flex-start',
            justifyContent: 'space-between',
            gap: 16,
            marginBottom: 16
          }}
        >
          <div style={{ minWidth: 0 }}>
            <h3 id="section-upload" style={{ fontSize: 18, fontWeight: 600, margin: 0, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <span>数据上传</span>
              <Tooltip title="使用 multipart/form-data 上传（默认文件字段 file，文件夹自动打包为 zip）。网络自动沿用「设置 → 双网卡分流」配置的外网（网线或办公 WiFi），修改后点右下角保存生效。">
                <InfoCircleOutlined style={{ color: '#8c95a2', fontSize: 14, cursor: 'help' }} />
              </Tooltip>
            </h3>
          </div>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!loaded}
            onClick={openCreate}
            style={{ flexShrink: 0 }}
          >
            新增配置
          </Button>
        </div>
      )}

      {!loaded && !loadError && (
        <div style={{ color: '#8A8F95', padding: '12px 0' }}>正在读取上传配置…</div>
      )}
      {loadError && (
        <div style={{ color: '#8A8F95', padding: '12px 0' }}>上传配置读取失败，关闭设置后重新打开再试。</div>
      )}
      {loaded && rows.length === 0 && (
        <Card style={{ borderRadius: 12 }} styles={{ body: { padding: '8px 16px 16px' } }}>
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="还没有上传配置，点击右上角「新增配置」"
          />
        </Card>
      )}
      {loaded && rows.length > 0 && (
        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fill, minmax(300px, 360px))',
            gap: 16
          }}
        >
          {rows.map((row) => {
            const named = row.name.trim() || '未命名配置'
            const url = row.url.trim()
            const remark = (row.remark || '').trim()
            const summary = requestSummary(row)
            return (
              <Card
                key={row.id}
                styles={{ body: { padding: 18 } }}
                style={{ borderRadius: 12, position: 'relative' }}
              >
                <div
                  style={{
                    position: 'absolute',
                    top: 12,
                    right: 12,
                    display: 'flex',
                    gap: 4
                  }}
                >
                  <Tooltip title="编辑">
                    <Button
                      type="text"
                      icon={<EditOutlined />}
                      onClick={() => openEdit(row)}
                    />
                  </Tooltip>
                  <Tooltip title="删除">
                    <Button
                      type="text"
                      danger
                      icon={<DeleteOutlined />}
                      onClick={() => confirmDelete(row)}
                    />
                  </Tooltip>
                </div>

                <div
                  style={{
                    fontSize: 16,
                    fontWeight: 600,
                    marginBottom: 12,
                    paddingRight: 64,
                    color: 'var(--app-text, #1A1D21)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap'
                  }}
                  title={named}
                >
                  {named}
                </div>

                <div style={{ fontSize: 13, color: 'var(--app-text-secondary, #5A6068)', lineHeight: 1.9 }}>
                  <InfoLine
                    icon={<LinkOutlined />}
                    label="接口"
                    title={url}
                    value={url || <span style={{ color: '#8A8F95' }}>未填写</span>}
                  />
                  <InfoLine icon={<ApiOutlined />} label="请求" title={summary} value={summary} />
                  <InfoLine
                    icon={resolveNetworkMode(row) === 'wifi' ? <WifiOutlined /> : <GlobalOutlined />}
                    label="网络"
                    title={networkSummary(row)}
                    value={networkSummary(row)}
                  />
                  <InfoLine
                    icon={<FileTextOutlined />}
                    label="备注"
                    title={remark || undefined}
                    value={remark || <span style={{ color: '#8A8F95' }}>—</span>}
                  />
                </div>

                <div
                  style={{
                    display: 'flex',
                    gap: 8,
                    marginTop: 14,
                    paddingTop: 12,
                    borderTop: '1px solid var(--app-border-subtle, #F0F1F2)'
                  }}
                >
                  <Button
                    block
                    loading={testingUploadId === row.id}
                    onClick={() => { void testUpload(row) }}
                  >
                    测试上传
                  </Button>
                </div>
              </Card>
            )
          })}
        </div>
      )}

      <Modal
        title={isNew ? '新增上传配置' : '编辑上传配置'}
        open={editor !== null}
        onCancel={closeEditor}
        width={860}
        destroyOnClose
        maskClosable={false}
        zIndex={1200}
        styles={{ body: { maxHeight: '62vh', overflowY: 'auto', paddingTop: 12 } }}
        footer={
          <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, width: '100%' }}>
            <Space>
              <Button
                loading={editor !== null && testingUploadId === editor.id}
                onClick={() => { if (editor) void testUpload(editor) }}
              >
                测试上传
              </Button>
              {editor && resolveNetworkMode(editor) === 'wifi' && (
                <Button
                  icon={<WifiOutlined />}
                  loading={testingWifi}
                  onClick={() => { void testWifi(editor) }}
                >
                  测试切换 WiFi
                </Button>
              )}
            </Space>
            <Space>
              <Button onClick={closeEditor}>取消</Button>
              <Button type="primary" onClick={commitEditor}>确定</Button>
            </Space>
          </div>
        }
      >
        {editor && (
          <Form layout="vertical" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', border: '1px solid var(--app-border-subtle, #eceee9)', borderRadius: 10, padding: '14px 16px 4px' }}>
              <div style={{ display: 'grid', gridTemplateColumns: '1.4fr 0.8fr', gap: 12 }}>
                <Form.Item label="名称" required style={{ marginBottom: 12 }}>
                  <Input
                    autoFocus
                    value={editor.name}
                    placeholder="例如：生产环境"
                    maxLength={64}
                    onChange={(event) => patchEditor({ name: event.target.value })}
                  />
                </Form.Item>
                <Form.Item
                  label={
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                      <span>文件字段名</span>
                      <Tooltip title="multipart/form-data 里的文件表单字段名，默认 file">
                        <InfoCircleOutlined style={{ color: '#8c95a2', fontSize: 12, cursor: 'help' }} />
                      </Tooltip>
                    </span>
                  }
                  style={{ marginBottom: 12 }}
                >
                  <Input
                    value={editor.fileFieldName}
                    placeholder="file"
                    onChange={(event) => patchEditor({ fileFieldName: event.target.value })}
                  />
                </Form.Item>
              </div>
              <Form.Item label="上传接口 URL" required style={{ marginBottom: 12 }}>
                <Input
                  value={editor.url}
                  placeholder="https://example.com/upload"
                  onChange={(event) => patchEditor({ url: event.target.value })}
                />
              </Form.Item>
              <Form.Item label="备注" style={{ marginBottom: 12 }}>
                <Input
                  value={editor.remark || ''}
                  placeholder="选填，例如：推送至现货预测平台测试库"
                  maxLength={200}
                  onChange={(event) => patchEditor({ remark: event.target.value })}
                />
              </Form.Item>
            </div>

            <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', border: '1px solid var(--app-border-subtle, #eceee9)', borderRadius: 10, padding: '12px 16px' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <SectionLabel tip="名称不能重复；勾选敏感后加密保存，留空不修改；值按原文发送">自定义请求头</SectionLabel>
                <Button
                  type="link"
                  icon={<PlusOutlined />}
                  onClick={() => patchEditor({ headers: [...editor.headers, emptyHeader()] })}
                  style={{ marginBottom: 10, padding: 0 }}
                >
                  添加
                </Button>
              </div>
              {editor.headers.length === 0 ? (
                <div style={{ color: '#9ca3af', fontSize: 12.5, textAlign: 'center', padding: '10px 0', border: '1px dashed var(--app-border, #e2e8f0)', borderRadius: 8, background: 'var(--app-surface, #fff)' }}>
                  暂无请求头
                </div>
              ) : (
                <div>
                  <ColumnLabels columns={HEADER_COLUMNS} labels={['名称', '值', '敏感', '']} />
                  {editor.headers.map((item) => (
                    <div
                      key={item.id}
                      style={{ display: 'grid', gridTemplateColumns: HEADER_COLUMNS, gap: 8, alignItems: 'center', marginBottom: 8 }}
                    >
                      <Input
                        value={item.name}
                        placeholder="Authorization"
                        spellCheck={false}
                        onChange={(event) => updateHeader(item.id, { name: event.target.value })}
                      />
                      <SecretValueInput
                        secret={item.secret}
                        saved={item.saved}
                        value={item.value}
                        onChange={(value) => updateHeader(item.id, { value })}
                      />
                      <span style={{ display: 'flex', justifyContent: 'center' }}>
                        <Checkbox
                          checked={item.secret}
                          onChange={(event) => updateHeader(item.id, { secret: event.target.checked })}
                        />
                      </span>
                      <Popconfirm
                        title="确定删除此请求头？"
                        okText="删除"
                        cancelText="取消"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => patchEditor({ headers: editor.headers.filter((row) => row.id !== item.id) })}
                      >
                        <Tooltip title="删除">
                          <Button
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                          />
                        </Tooltip>
                      </Popconfirm>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', border: '1px solid var(--app-border-subtle, #eceee9)', borderRadius: 10, padding: '12px 16px' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <SectionLabel tip="query 参数合并进 URL；form 参数作为表单字段（不能与文件字段名重名）">自定义参数</SectionLabel>
                <Button
                  type="link"
                  icon={<PlusOutlined />}
                  onClick={() => patchEditor({ params: [...editor.params, emptyParam()] })}
                  style={{ marginBottom: 10, padding: 0 }}
                >
                  添加
                </Button>
              </div>
              {editor.params.length === 0 ? (
                <div style={{ color: '#9ca3af', fontSize: 12.5, textAlign: 'center', padding: '10px 0', border: '1px dashed var(--app-border, #e2e8f0)', borderRadius: 8, background: 'var(--app-surface, #fff)' }}>
                  暂无参数
                </div>
              ) : (
                <div>
                  <ColumnLabels columns={PARAM_COLUMNS} labels={['名称', '值', '位置', '敏感', '']} />
                  {editor.params.map((item) => (
                    <div
                      key={item.id}
                      style={{ display: 'grid', gridTemplateColumns: PARAM_COLUMNS, gap: 8, alignItems: 'center', marginBottom: 8 }}
                    >
                      <Input
                        value={item.name}
                        placeholder="token"
                        spellCheck={false}
                        onChange={(event) => updateParam(item.id, { name: event.target.value })}
                      />
                      <SecretValueInput
                        secret={item.secret}
                        saved={item.saved}
                        value={item.value}
                        onChange={(value) => updateParam(item.id, { value })}
                      />
                      <Select
                        value={item.in}
                        options={[
                          { value: 'query', label: 'query' },
                          { value: 'form', label: 'form' }
                        ]}
                        onChange={(value: 'query' | 'form') => updateParam(item.id, { in: value })}
                      />
                      <span style={{ display: 'flex', justifyContent: 'center' }}>
                        <Checkbox
                          checked={item.secret}
                          onChange={(event) => updateParam(item.id, { secret: event.target.checked })}
                        />
                      </span>
                      <Popconfirm
                        title="确定删除此参数？"
                        okText="删除"
                        cancelText="取消"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => patchEditor({ params: editor.params.filter((row) => row.id !== item.id) })}
                      >
                        <Tooltip title="删除">
                          <Button
                            type="text"
                            danger
                            icon={<DeleteOutlined />}
                          />
                        </Tooltip>
                      </Popconfirm>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', border: '1px solid var(--app-border-subtle, #eceee9)', borderRadius: 10, padding: '12px 16px 6px' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', marginBottom: 10 }}>
                <SectionLabel tip="默认沿用系统/双网卡外网链路；如需上传至专属 WiFi 或内网网线接口，可在此按目标单独配置">网络链路（可选）</SectionLabel>
                <Segmented<UploadNetworkMode>
                  size="small"
                  value={resolveNetworkMode(editor)}
                  onChange={(val) => patchEditor({ networkMode: val })}
                  options={[
                    { value: 'default', label: '默认网络' },
                    { value: 'wifi', label: '切换 WiFi' },
                    { value: 'interface', label: '指定网卡（网线/内网）' }
                  ]}
                />
              </div>

              {resolveNetworkMode(editor) === 'default' && (
                <div style={{ fontSize: 12, color: '#64748b', paddingBottom: 8 }}>
                  不干预网络切换，直接沿用当前系统默认路由或「双网卡分流」配置的外网链路上传。
                </div>
              )}

              {resolveNetworkMode(editor) === 'wifi' && (
                <>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                    <Form.Item label="目标 WiFi 名（SSID）" required style={{ marginBottom: 10 }}>
                      <Space.Compact style={{ width: '100%' }}>
                        <AutoComplete
                          allowClear
                          style={{ flex: 1, minWidth: 0 }}
                          value={editor.wifiSsid}
                          options={wifiOptions}
                          placeholder={wifiScanning ? '扫描中…' : '选择或输入 WiFi 名称'}
                          onFocus={() => {
                            if (!wifiScanning && wifiOptions.length === 0) {
                              void refreshWifiList(editor.wifiInterface || '', false)
                            }
                          }}
                          onChange={(val) => patchEditor({ wifiSsid: val })}
                        />
                        <Tooltip title="扫描附近 WiFi">
                          <Button
                            icon={<ReloadOutlined spin={wifiScanning} />}
                            onClick={() => { void refreshWifiList(editor.wifiInterface || '', true) }}
                          />
                        </Tooltip>
                      </Space.Compact>
                    </Form.Item>
                    <Form.Item
                      label="WiFi 密码（可选）"
                      style={{ marginBottom: 10 }}
                      extra={editor.wifiPasswordSaved ? '已加密保存，留空保持原密码' : undefined}
                    >
                      <Input.Password
                        value={editor.wifiPassword}
                        placeholder={editor.wifiPasswordSaved ? '已保存，留空保持' : '开放网络或系统已记住可留空'}
                        visibilityToggle={false}
                        autoComplete="new-password"
                        onChange={(event) => patchEditor({ wifiPassword: event.target.value })}
                      />
                    </Form.Item>
                  </div>
                  <Form.Item
                    label="无线网卡（可选）"
                    style={{ marginBottom: 8 }}
                    extra="留空自动使用系统配置的无线网卡；上传前自动切过去，传完自动切回原 WiFi"
                  >
                    <Space.Compact style={{ width: '100%' }}>
                      <Select
                        allowClear
                        showSearch
                        loading={interfacesLoading}
                        value={editor.wifiInterface || undefined}
                        placeholder="自动选择无线网卡（可选）"
                        style={{ flex: 1, minWidth: 0 }}
                        options={interfaces.map((it) => ({
                          value: it.name,
                          label: `${it.name}${it.status ? ` [${it.status}]` : ''}${it.desc && it.desc !== it.name ? ` · ${it.desc}` : ''}`
                        }))}
                        onChange={(val) => patchEditor({ wifiInterface: val || '' })}
                      />
                      <Tooltip title="刷新本机网卡">
                        <Button
                          icon={<ReloadOutlined spin={interfacesLoading} />}
                          onClick={() => { void refreshInterfaces(true) }}
                        />
                      </Tooltip>
                    </Space.Compact>
                  </Form.Item>
                </>
              )}

              {resolveNetworkMode(editor) === 'interface' && (
                <Form.Item
                  label="指定上传网卡（网线 / 内网接口）"
                  required
                  style={{ marginBottom: 8 }}
                  extra="同网段直连绑定该网卡源 IP 发送；跨网段内网目标将优先走该网卡 DNS 并仅补目标 /32 精准路由（不动默认路由）"
                >
                  <Space.Compact style={{ width: '100%' }}>
                    <Select
                      allowClear
                      showSearch
                      loading={interfacesLoading}
                      value={editor.bindInterface || undefined}
                      placeholder="选择有线/内网网卡（例如：以太网）"
                      style={{ flex: 1, minWidth: 0 }}
                      options={interfaces.map((it) => ({
                        value: it.name,
                        label: `${it.name}${it.status ? ` [${it.status}]` : ''}${it.desc && it.desc !== it.name ? ` · ${it.desc}` : ''}`
                      }))}
                      onChange={(val) => patchEditor({ bindInterface: val || '' })}
                    />
                    <Tooltip title="刷新本机网卡">
                      <Button
                        icon={<ReloadOutlined spin={interfacesLoading} />}
                        onClick={() => { void refreshInterfaces(true) }}
                      />
                    </Tooltip>
                  </Space.Compact>
                </Form.Item>
              )}
            </div>
          </Form>
        )}
      </Modal>
    </div>
  )
})

export default UploadProfilesPanel
