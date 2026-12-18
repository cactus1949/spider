import { useCallback, useEffect, useRef, useState } from 'react'
import { Modal, Form, Input, Switch, Button, Space, Menu, Alert, App as AntApp, Divider, Popconfirm, Segmented, Select, Tooltip } from 'antd'
import { BellOutlined, DeleteOutlined, FolderOpenOutlined, SyncOutlined, ExportOutlined, ImportOutlined, WarningOutlined, InfoCircleOutlined, PlusOutlined, SendOutlined } from '@ant-design/icons'
import { api, settingsStore } from '../services/api'
import UploadProfilesPanel, { type UploadProfilesHandle } from './UploadProfilesPanel'
import VersionCenterPanel from './VersionCenterPanel'
import type { ReleaseInfo } from '../../../preload/index.d'

type NotifyChannel = 'off' | 'smtp_email' | 'wecom_webhook'

interface RecipientRow {
  id: string
  email: string
}

const SMTP_PRESETS = [
  { label: 'QQ邮箱', host: 'smtp.qq.com', port: '465', security: 'ssl' },
  { label: '163邮箱', host: 'smtp.163.com', port: '465', security: 'ssl' },
  { label: '腾讯企业邮', host: 'smtp.exmail.qq.com', port: '465', security: 'ssl' },
  { label: '阿里企业邮', host: 'smtp.qiye.aliyun.com', port: '465', security: 'ssl' }
] as const

const SPLIT_RE = /[,;，；\r\n]+/
let rcptSeq = 0
function nextRcptId(): string {
  rcptSeq += 1
  return `m_rcpt_${rcptSeq}`
}

function parseRecipientRows(raw: string): RecipientRow[] {
  const parts = String(raw || '').split(SPLIT_RE).map((s) => s.trim()).filter(Boolean)
  const seen = new Set<string>()
  const out: RecipientRow[] = []
  for (const addr of parts) {
    const key = addr.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push({ id: nextRcptId(), email: addr })
  }
  return out.length > 0 ? out : [{ id: nextRcptId(), email: '' }]
}

function serializeRecipientRows(rows: RecipientRow[]): string {
  const seen = new Set<string>()
  const out: string[] = []
  for (const r of rows) {
    const addr = r.email.trim()
    if (!addr) continue
    const key = addr.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(addr)
  }
  return out.join(', ')
}

interface Settings {
  downloadDir: string
  autoLaunch: boolean
  deliveryWecomWebhook: string
  deliveryEmailSmtpHost: string
  deliveryEmailSmtpPort: string
  deliveryEmailSmtpSecurity: string
  deliveryEmailUsername: string
  deliveryEmailPassword: string
}

const SECTIONS = [
  { key: 'section-basic', label: '基础' },
  { key: 'section-upload', label: '数据上传' },
  { key: 'section-versions', label: '版本中心' },
  { key: 'section-about', label: '关于' }
] as const

function LabelTip({ text, tip }: { text: string; tip: string }): JSX.Element {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <span>{text}</span>
      <Tooltip title={tip}>
        <InfoCircleOutlined style={{ color: '#8c95a2', fontSize: 12, cursor: 'help' }} />
      </Tooltip>
    </span>
  )
}

export default function SettingsModal({
  open,
  onClose
}: {
  open: boolean
  onClose: () => void
}): JSX.Element {
  const { message } = AntApp.useApp()
  const [form] = Form.useForm<Settings>()
  const [dir, setDir] = useState('')
  const [notifyChannel, setNotifyChannel] = useState<NotifyChannel>('off')
  const [recipientRows, setRecipientRows] = useState<RecipientRow[]>(() => parseRecipientRows(''))
  const [emailPasswordSaved, setEmailPasswordSaved] = useState(false)
  const [activeSection, setActiveSection] = useState('section-basic')
  const [releaseInfo, setReleaseInfo] = useState<ReleaseInfo | null>(null)
  const version = releaseInfo?.version || ''
  useEffect(() => {
    if (open) window.api.getReleaseInfo().then(setReleaseInfo).catch(() => {})
  }, [open])
  const [checking, setChecking] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [alertTesting, setAlertTesting] = useState(false)
  const uploadProfilesRef = useRef<UploadProfilesHandle>(null)
  const [settingsLoaded, setSettingsLoaded] = useState(false)
  const [settingsError, setSettingsError] = useState('')
  const settingsLoadGeneration = useRef(0)
  const settingsOpen = useRef(open)
  const [saving, setSaving] = useState(false)
  const baselineRef = useRef<Record<string, string>>({})

  const applyLoadedSettings = useCallback((s: Record<string, string>): Record<string, string> => {
    const enabled = (s.deliveryEnabled || '').trim().toLowerCase() === 'true'
    const rawBackend = (s.deliveryBackend || '').trim().toLowerCase().replace('-', '_')
    const wecomWebhook = (s.deliveryWecomWebhook || s.webhook || '').trim()
    let channel: NotifyChannel = 'off'
    if (enabled && rawBackend === 'smtp_email') {
      channel = 'smtp_email'
    } else if (enabled && rawBackend === 'wecom_webhook') {
      channel = 'wecom_webhook'
    } else if (!enabled && !rawBackend && wecomWebhook && (s.alertMode || '') === 'wecom') {
      channel = 'wecom_webhook'
    }
    const nextRecipients = parseRecipientRows(s.deliveryEmailTo || '')
    const formValues: Settings = {
      downloadDir: s.downloadDir || '',
      autoLaunch: s.autoLaunch !== 'false',
      deliveryWecomWebhook: wecomWebhook,
      deliveryEmailSmtpHost: s.deliveryEmailSmtpHost || '',
      deliveryEmailSmtpPort: s.deliveryEmailSmtpPort || '465',
      deliveryEmailSmtpSecurity: s.deliveryEmailSmtpSecurity || 'auto',
      deliveryEmailUsername: s.deliveryEmailUsername || '',
      deliveryEmailPassword: ''
    }
    form.setFieldsValue(formValues)
    setDir(formValues.downloadDir)
    setNotifyChannel(channel)
    setRecipientRows(nextRecipients)
    setEmailPasswordSaved(Boolean(s.deliveryEmailPassword))
    const snapshot: Record<string, string> = {
      downloadDir: formValues.downloadDir,
      autoLaunch: String(formValues.autoLaunch),
      deliveryEnabled: String(enabled),
      deliveryBackend: rawBackend || (channel === 'off' ? '' : channel),
      deliveryWecomWebhook: (s.deliveryWecomWebhook || '').trim(),
      deliveryEmailSmtpHost: formValues.deliveryEmailSmtpHost,
      deliveryEmailSmtpPort: formValues.deliveryEmailSmtpPort,
      deliveryEmailSmtpSecurity: formValues.deliveryEmailSmtpSecurity,
      deliveryEmailUsername: formValues.deliveryEmailUsername,
      deliveryEmailTo: serializeRecipientRows(nextRecipients)
    }
    baselineRef.current = snapshot
    return snapshot
  }, [form])

  const loadSettings = useCallback(async (): Promise<boolean> => {
    if (!settingsOpen.current) return false
    const generation = ++settingsLoadGeneration.current
    setSettingsError('')
    setSettingsLoaded(false)
    settingsStore.reset()
    try {
      const loaded = await settingsStore.load()
      if (generation !== settingsLoadGeneration.current || !settingsOpen.current) return false
      applyLoadedSettings(loaded)
      setSettingsLoaded(true)
      return true
    } catch (error: unknown) {
      if (generation !== settingsLoadGeneration.current || !settingsOpen.current) return false
      setSettingsLoaded(false)
      setSettingsError(error instanceof Error ? error.message : '设置加载失败，未使用默认值，避免覆盖已保存的数据')
      return false
    }
  }, [applyLoadedSettings])

  useEffect(() => {
    settingsOpen.current = open
    if (!open) {
      setSettingsLoaded(false)
      return
    }
    setActiveSection('section-basic')
    void loadSettings()
    return () => {
      settingsOpen.current = false
      settingsLoadGeneration.current += 1
    }
  }, [open, loadSettings])

  const pickDir = async (): Promise<void> => {
    const picked = await window.api.pickDir()
    if (picked) {
      setDir(picked)
      form.setFieldValue('downloadDir', picked)
    }
  }

  const persistSettings = async (): Promise<void> => {
    await form.validateFields()
    const v = form.getFieldsValue(true) as Partial<Settings>
    const wecomWebhook = String(v.deliveryWecomWebhook ?? baselineRef.current.deliveryWecomWebhook ?? '').trim()
    const smtpHost = String(v.deliveryEmailSmtpHost ?? baselineRef.current.deliveryEmailSmtpHost ?? '').trim()
    const smtpPort = String(v.deliveryEmailSmtpPort ?? baselineRef.current.deliveryEmailSmtpPort ?? '465').trim() || '465'
    const smtpSecurity = String(v.deliveryEmailSmtpSecurity ?? baselineRef.current.deliveryEmailSmtpSecurity ?? 'auto').trim() || 'auto'
    const emailUsername = String(v.deliveryEmailUsername ?? baselineRef.current.deliveryEmailUsername ?? '').trim()
    const emailPassword = String(v.deliveryEmailPassword ?? '').trim()
    const emailTo = serializeRecipientRows(recipientRows)

    const kv: Record<string, string> = {
      downloadDir: dir,
      autoLaunch: String(typeof v.autoLaunch === 'boolean' ? v.autoLaunch : baselineRef.current.autoLaunch !== 'false'),
      deliveryEnabled: notifyChannel === 'off' ? 'false' : 'true',
      deliveryBackend: notifyChannel === 'off' ? (baselineRef.current.deliveryBackend || 'smtp_email') : notifyChannel,
      deliveryWecomWebhook: wecomWebhook,
      deliveryEmailSmtpHost: smtpHost,
      deliveryEmailSmtpPort: smtpPort,
      deliveryEmailSmtpSecurity: smtpSecurity,
      deliveryEmailUsername: emailUsername,
      deliveryEmailTo: emailTo
    }
    const changed: Record<string, string> = {}
    for (const [key, value] of Object.entries(kv)) {
      if (baselineRef.current[key] === value) continue
      changed[key] = value
    }
    if (emailPassword) {
      changed.deliveryEmailPassword = emailPassword
    }
    if (Object.keys(changed).length === 0) {
      window.dispatchEvent(new Event('settings-updated'))
      return
    }
    await settingsStore.save(changed)
    const fresh = await settingsStore.reload()
    for (const [key, value] of Object.entries(changed)) {
      const got = fresh[key] ?? ''
      if ((got === '******' || got === value) && (value === got || got === '******')) continue
      if (got !== value) {
        throw new Error(`保存后校验失败：${key}`)
      }
    }
    const nextBaseline = { ...baselineRef.current, ...changed }
    delete nextBaseline.deliveryEmailPassword
    baselineRef.current = nextBaseline
    if (emailPassword) {
      setEmailPasswordSaved(true)
      form.setFieldValue('deliveryEmailPassword', '')
    }
    window.dispatchEvent(new Event('settings-updated'))
  }

  const save = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功，不能保存')
      return
    }
    setSaving(true)
    try {
      await persistSettings()
      try {
        await uploadProfilesRef.current?.save()
      } catch (error: unknown) {
        message.error(error instanceof Error ? error.message : String(error))
        return
      }
      message.success('设置已保存')
    } catch (error: unknown) {
      message.error(error instanceof Error ? error.message : String(error))
    } finally {
      setSaving(false)
    }
  }

  const handleTestAlert = async (): Promise<void> => {
    if (!settingsLoaded) {
      message.error(settingsError || '设置还没加载成功')
      return
    }
    setAlertTesting(true)
    try {
      await persistSettings()
      const res = await api.testAlert()
      if (res.sent) {
        message.success(
          notifyChannel === 'smtp_email'
            ? '测试邮件已发送，请查收收件箱'
            : '测试通知已发送，请在企业微信群查收'
        )
      } else {
        message.warning(
          res.error || (notifyChannel === 'smtp_email' ? '未发送邮件，请检查 SMTP 服务器、账号与收件箱' : '未发送通知，请检查企微 Webhook 地址')
        )
      }
    } catch (error: unknown) {
      message.error('测试发送失败: ' + (error instanceof Error ? error.message : String(error)))
    } finally {
      setAlertTesting(false)
    }
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      width="80vw"
      footer={null}
      closable={false}
      styles={{
        body: { padding: 0, height: 'calc(75vh)', maxHeight: 700 }
      }}
    >
      <div style={{ display: 'flex', height: '100%' }}>
        {/* ── Left sidebar ── */}
        <div
          style={{
            width: 180,
            minWidth: 180,
            display: 'flex',
            flexDirection: 'column',
            borderRadius: '8px 0 0 8px'
          }}
        >
          <div
            style={{
              padding: '24px 20px 16px',
              fontSize: 16,
              fontWeight: 600,
              letterSpacing: 0.5
            }}
          >
            设置
          </div>

          <Menu
            mode="inline"
            selectedKeys={[activeSection]}
            onClick={({ key }) => setActiveSection(key)}
            style={{
              flex: 1,
              background: 'transparent',
              border: 'none',
              padding: '8px 0'
            }}
            items={SECTIONS.map((sec) => ({
              key: sec.key,
              label: sec.label
            }))}
          />
        </div>

        {/* ── Right content ── */}
        <div style={{ flex: 1, minWidth: activeSection === 'section-versions' ? 0 : undefined, display: 'flex', flexDirection: 'column' }}>
          <div
            key={activeSection}
            style={{
              flex: 1,
              overflowY: 'auto',
              padding: '28px 32px'
            }}
          >
            {settingsError && (
              <Alert
                type="error"
                showIcon
                style={{ marginBottom: 16 }}
                message="设置没有加载成功"
                description={settingsError}
                action={<Button onClick={() => { void loadSettings() }}>重试</Button>}
              />
            )}
            <Form
              form={form}
              layout="vertical"
              style={{ maxWidth: ['section-upload', 'section-versions'].includes(activeSection) ? 'none' : 540 }}
            >
              {open && activeSection === 'section-versions' && <VersionCenterPanel />}
              {/* ── 基础 ── */}
              {activeSection === 'section-basic' && <>
              <h3
                id="section-basic"
                style={{ fontSize: 18, fontWeight: 600, marginBottom: 20, marginTop: 0 }}
              >
                基础
              </h3>

              <Form.Item label="下载目录">
                <Space.Compact style={{ width: '100%' }}>
                  <Input value={dir} readOnly placeholder="未设置" />
                  <Button icon={<FolderOpenOutlined />} onClick={pickDir}>
                    浏览
                  </Button>
                </Space.Compact>
              </Form.Item>

              <Form.Item name="autoLaunch" label="开机自启动" valuePropName="checked">
                <Switch checkedChildren="开" unCheckedChildren="关" />
              </Form.Item>

              <Divider style={{ margin: '14px 0' }} />

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
                <h4 style={{ fontSize: 15, fontWeight: 600, margin: 0, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  <span>异常与通知推送</span>
                  <Tooltip title="触发登录暂停、U-Key PIN 保护、反爬熔断或采集失败时通过外网推送通知">
                    <InfoCircleOutlined style={{ color: '#8c95a2', fontSize: 13, cursor: 'help' }} />
                  </Tooltip>
                </h4>
                <Segmented
                  value={notifyChannel}
                  onChange={(val) => setNotifyChannel(val as NotifyChannel)}
                  options={[
                    { label: '关闭', value: 'off' },
                    { label: '邮箱 (SMTP)', value: 'smtp_email' },
                    { label: '企业微信', value: 'wecom_webhook' }
                  ]}
                />
              </div>

              {notifyChannel === 'smtp_email' && (
                <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', borderRadius: 10, padding: '12px 14px 10px', marginBottom: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 10, flexWrap: 'wrap' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 12, color: '#6b7280' }}>快捷填入：</span>
                      {SMTP_PRESETS.map((preset) => (
                        <Button
                          key={preset.label}
                          type="default"
                          onClick={() => {
                            form.setFieldsValue({
                              deliveryEmailSmtpHost: preset.host,
                              deliveryEmailSmtpPort: preset.port,
                              deliveryEmailSmtpSecurity: preset.security
                            })
                          }}
                        >
                          {preset.label}
                        </Button>
                      ))}
                    </div>
                    <Button
                      icon={<BellOutlined />}
                      loading={alertTesting}
                      disabled={!settingsLoaded || saving}
                      onClick={() => { void handleTestAlert() }}
                    >
                      保存并测试发信
                    </Button>
                  </div>

                  <div style={{ display: 'grid', gridTemplateColumns: '1.5fr 0.7fr 0.9fr', gap: 10 }}>
                    <Form.Item name="deliveryEmailSmtpHost" label="SMTP 服务器" style={{ marginBottom: 8 }}>
                      <Input placeholder="smtp.qq.com" />
                    </Form.Item>
                    <Form.Item name="deliveryEmailSmtpPort" label="端口" style={{ marginBottom: 8 }}>
                      <Input placeholder="465" />
                    </Form.Item>
                    <Form.Item name="deliveryEmailSmtpSecurity" label="加密" style={{ marginBottom: 8 }}>
                      <Select
                        options={[
                          { label: '自动', value: 'auto' },
                          { label: 'SSL', value: 'ssl' },
                          { label: 'STARTTLS', value: 'starttls' },
                          { label: '无加密', value: 'none' }
                        ]}
                      />
                    </Form.Item>
                  </div>

                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
                    <Form.Item name="deliveryEmailUsername" label="发件邮箱" style={{ marginBottom: 8 }}>
                      <Input placeholder="name@example.com" />
                    </Form.Item>
                    <Form.Item
                      name="deliveryEmailPassword"
                      label={<LabelTip text="授权码 / 密码" tip="QQ、163、企业邮箱请填写客户端授权码而非网页登录密码" />}
                      style={{ marginBottom: 8 }}
                    >
                      <Input.Password
                        placeholder={emailPasswordSaved ? '已保存，留空不变' : '输入授权码'}
                        autoComplete="new-password"
                      />
                    </Form.Item>
                  </div>

                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                      <LabelTip text="收件邮箱" tip="可添加多位收件人" />
                      <Button
                        type="link"
                        icon={<PlusOutlined />}
                        style={{ padding: 0, height: 22 }}
                        onClick={() => setRecipientRows((prev) => [...prev, { id: nextRcptId(), email: '' }])}
                      >
                        添加收件人
                      </Button>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {recipientRows.map((row, idx) => {
                        const trimmed = row.email.trim()
                        const valid = /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(trimmed)
                        const deleteDisabled = recipientRows.length === 1 && !row.email
                        return (
                          <div key={row.id} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                            <Input
                              value={row.email}
                              placeholder={idx === 0 ? 'ops@example.com' : `收件邮箱 ${idx + 1}`}
                              onChange={(e) => {
                                const val = e.target.value
                                setRecipientRows((prev) => prev.map((r) => (r.id === row.id ? { ...r, email: val } : r)))
                              }}
                            />
                            <Tooltip title={valid ? `发送测试邮件至 ${trimmed}` : '请先填写有效邮箱地址'}>
                              <Button
                                type="text"
                                icon={<SendOutlined />}
                                disabled={!valid || !settingsLoaded || saving || alertTesting}
                                onClick={async () => {
                                  setAlertTesting(true)
                                  try {
                                    await persistSettings()
                                    const res = await api.testAlert('smtp_email', trimmed)
                                    if (res.sent) message.success(`测试邮件已发送至 ${trimmed}`)
                                    else message.warning(res.error || '发送失败，请核对配置')
                                  } catch (err: unknown) {
                                    message.error('测试发送失败: ' + (err instanceof Error ? err.message : String(err)))
                                  } finally {
                                    setAlertTesting(false)
                                  }
                                }}
                              />
                            </Tooltip>
                            <Popconfirm
                              title={recipientRows.length > 1 ? '确定移除此收件邮箱？' : '确定清空此收件邮箱？'}
                              okText={recipientRows.length > 1 ? '移除' : '清空'}
                              cancelText="取消"
                              okButtonProps={{ danger: true }}
                              disabled={deleteDisabled}
                              onConfirm={() => {
                                setRecipientRows((prev) => {
                                  const rest = prev.filter((r) => r.id !== row.id)
                                  return rest.length > 0 ? rest : [{ id: nextRcptId(), email: '' }]
                                })
                              }}
                            >
                              <Tooltip title={recipientRows.length > 1 ? '移除' : '清空'}>
                                <Button
                                  type="text"
                                  danger={recipientRows.length > 1}
                                  icon={<DeleteOutlined />}
                                  disabled={deleteDisabled}
                                />
                              </Tooltip>
                            </Popconfirm>
                          </div>
                        )
                      })}
                    </div>
                  </div>
                </div>
              )}

              {notifyChannel === 'wecom_webhook' && (
                <div style={{ background: 'var(--app-surface-subtle, #f8fafc)', borderRadius: 10, padding: '12px 14px 10px', marginBottom: 8 }}>
                  <Form.Item name="deliveryWecomWebhook" label="群机器人 Webhook" style={{ marginBottom: 10 }}>
                    <Input.Password placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." />
                  </Form.Item>
                  <Button
                    icon={<BellOutlined />}
                    loading={alertTesting}
                    disabled={!settingsLoaded || saving}
                    onClick={() => { void handleTestAlert() }}
                  >
                    保存并发送测试通知
                  </Button>
                </div>
              )}
              </>}

              <div style={{ display: activeSection === 'section-upload' ? 'block' : 'none' }}>
                <UploadProfilesPanel ref={uploadProfilesRef} open={open} />
              </div>

              {/* ── 关于 ── */}
              {activeSection === 'section-about' && <>
              <h3
                id="section-about"
                style={{ fontSize: 18, fontWeight: 600, marginBottom: 20, marginTop: 0 }}
              >
                关于
              </h3>

              <div style={{ fontSize: 13, color: '#888', marginBottom: 12 }}>
                <div>{releaseInfo?.productName || '广东电力数据采集系统'}</div>
                <div>版本 v{version || '...'} · {releaseInfo?.channelLabel || '...'}</div>
              </div>

              <Space wrap>
                <Button
                  icon={<SyncOutlined spin={checking} />}
                  onClick={async () => {
                    setChecking(true)
                    try {
                      const result = await window.api.checkUpdate()
                      if (result.error) {
                        message.error('检查失败: ' + result.error)
                      } else if (result.hasUpdate) {
                        message.info('发现新版本 v' + (result.version || '?'))
                      } else {
                        message.success('已是最新版本')
                      }
                    } catch {
                      message.error('检查更新失败')
                    } finally {
                      setChecking(false)
                    }
                  }}
                >
                  检查更新
                </Button>

                {/* 导出数据 */}
                <Button
                  icon={<ExportOutlined />}
                  onClick={async () => {
                    try {
                      const data = await api.exportAllData()
                      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
                      const url = URL.createObjectURL(blob)
                      const a = document.createElement('a')
                      a.href = url
                      a.download = `spider-gd-backup-${new Date().toISOString().slice(0, 10)}.json`
                      a.click()
                      URL.revokeObjectURL(url)
                      message.success('数据已导出')
                    } catch (e: unknown) {
                      message.error('导出失败: ' + (e instanceof Error ? e.message : String(e)))
                    }
                  }}
                >
                  导出数据
                </Button>

                {/* 导入数据 */}
                <Button
                  icon={<ImportOutlined />}
                  onClick={() => {
                    const input = document.createElement('input')
                    input.type = 'file'
                    input.accept = '.json'
                    input.onchange = async () => {
                      const file = input.files?.[0]
                      if (!file) return
                      try {
                        const text = await file.text()
                        const data = JSON.parse(text)
                        const res = await api.importAllData(data)
                        const refreshed = await loadSettings()
                        window.dispatchEvent(new Event('settings-imported'))
                        window.dispatchEvent(new Event('settings-updated'))
                        const refreshWarning = refreshed ? '' : '；设置刷新失败，请重试或重新打开设置核对'
                        const migrationWarning = res.warnings?.length ? '；' + res.warnings.join('; ') : ''
                        if (res.errors?.length) {
                          message.warning('部分数据导入失败: ' + res.errors.join('; ') + migrationWarning + refreshWarning)
                        } else if (!refreshed) {
                          message.warning('数据已导入' + migrationWarning + refreshWarning)
                        } else if (res.warnings?.length) {
                          message.warning(`导入完成: ${res.imported?.join(', ') || ''}` + migrationWarning)
                        } else {
                          message.success(`导入完成: ${res.imported?.join(', ') || ''}`)
                        }
                      } catch (e: unknown) {
                        message.error('导入失败: ' + (e instanceof Error ? e.message : String(e)))
                      }
                    }
                    input.click()
                  }}
                >
                  导入数据
                </Button>

                {/* 恢复出厂设置 */}
                <Button
                  danger
                  icon={<WarningOutlined />}
                  loading={resetting}
                  onClick={() => {
                    Modal.confirm({
                      title: '恢复出厂设置',
                      content: '将清空所有设置、任务、工作流和路由规则。此操作不可撤销，建议先导出数据备份。',
                      okText: '确认重置',
                      cancelText: '取消',
                      okType: 'danger',
                      onOk: async () => {
                        setResetting(true)
                        try {
                          const res = await api.factoryReset()
                          message.success(res.message || '已恢复出厂设置，请重启生效')
                          onClose()
                        } catch (e: unknown) {
                          message.error('重置失败: ' + (e instanceof Error ? e.message : String(e)))
                        } finally {
                          setResetting(false)
                        }
                      }
                    })
                  }}
                >
                  恢复出厂设置
                </Button>
              </Space>
              </>}
            </Form>
          </div>

          {/* ── Footer ── */}
          <div
            style={{
              borderTop: '1px solid var(--app-border-subtle, #f0f0f0)',
              padding: '12px 32px',
              display: 'flex',
              justifyContent: 'flex-end',
              gap: 8
            }}
          >
            <Button onClick={onClose}>取消</Button>
            <Button type="primary" onClick={save} disabled={!settingsLoaded} loading={saving}>
              保存
            </Button>
          </div>
        </div>
      </div>
    </Modal>
  )
}
