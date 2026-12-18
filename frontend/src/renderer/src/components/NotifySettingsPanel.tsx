import { useCallback, useEffect, useRef, useState } from 'react'
import { Alert, App as AntApp, Button, Drawer, Form, Input, Popconfirm, Select, Space, Switch, Tooltip } from 'antd'
import {
  BellOutlined,
  DeleteOutlined,
  MailOutlined,
  MessageOutlined,
  PlusOutlined,
  QuestionCircleOutlined,
  RightOutlined,
  SaveOutlined,
  SendOutlined
} from '@ant-design/icons'
import { api, settingsStore } from '../services/api'

export interface RecipientRow {
  id: string
  email: string
  note: string
}

export const SMTP_PRESETS = [
  { label: 'QQ邮箱', host: 'smtp.qq.com', port: '465', security: 'ssl' },
  { label: '163邮箱', host: 'smtp.163.com', port: '465', security: 'ssl' },
  { label: '腾讯企业邮', host: 'smtp.exmail.qq.com', port: '465', security: 'ssl' },
  { label: '阿里企业邮', host: 'smtp.qiye.aliyun.com', port: '465', security: 'ssl' }
] as const

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const SPLIT_RE = /[,;，；\r\n]+/

let recipientSeq = 0
function nextRecipientId(): string {
  recipientSeq += 1
  return `rcpt_${recipientSeq}_${Math.random().toString(16).slice(2, 6)}`
}

export function parseRecipientRows(rawTo: string, rawJson = ''): RecipientRow[] {
  const rows: RecipientRow[] = []
  const seen = new Set<string>()

  if (rawJson.trim()) {
    try {
      const parsed = JSON.parse(rawJson)
      if (Array.isArray(parsed)) {
        for (const item of parsed) {
          if (!item || typeof item !== 'object') continue
          const rec = item as Record<string, unknown>
          const email = String(rec.email || '').trim()
          const note = String(rec.note || '').trim()
          if (!email && !note) continue
          const key = email.toLowerCase()
          if (email && seen.has(key)) continue
          if (email) seen.add(key)
          rows.push({ id: nextRecipientId(), email, note })
        }
      }
    } catch {
      // ignore malformed json and fallback to rawTo
    }
  }

  for (const part of String(rawTo || '').split(SPLIT_RE)) {
    const email = part.trim()
    if (!email) continue
    const key = email.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    rows.push({ id: nextRecipientId(), email, note: '' })
  }

  return rows.length > 0 ? rows : [{ id: nextRecipientId(), email: '', note: '' }]
}

export function serializeRecipientRows(rows: RecipientRow[]): {
  emailTo: string
  recipientsJson: string
} {
  const seen = new Set<string>()
  const kept: Array<{ email: string; note: string }> = []
  for (const row of rows) {
    const email = row.email.trim()
    const note = row.note.trim()
    if (!email) continue
    const key = email.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    kept.push({ email, note })
  }
  return {
    emailTo: kept.map((r) => r.email).join(', '),
    recipientsJson: JSON.stringify(kept)
  }
}

export function validateRecipientRows(rows: RecipientRow[]): string | null {
  const nonEmpty = rows.map((r) => r.email.trim()).filter(Boolean)
  if (nonEmpty.length === 0) return '请至少填写一个收件邮箱'
  const invalid = nonEmpty.filter((addr) => !EMAIL_RE.test(addr))
  if (invalid.length > 0) return `收件邮箱格式无效：${invalid.join('、')}`
  return null
}

function LabelTip({ text, tip }: { text: string; tip: string }): JSX.Element {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
      <span>{text}</span>
      <Tooltip title={tip}>
        <QuestionCircleOutlined className="apple-tip-icon" />
      </Tooltip>
    </span>
  )
}

export function RecipientEmailList({
  rows,
  onChange,
  onTestRecipient,
  testingRecipientId = '',
  disabled = false
}: {
  rows: RecipientRow[]
  onChange: (next: RecipientRow[]) => void
  onTestRecipient?: (row: RecipientRow) => void
  testingRecipientId?: string
  disabled?: boolean
}): JSX.Element {
  const updateEmail = (id: string, rawValue: string): void => {
    if (SPLIT_RE.test(rawValue)) {
      const parts = rawValue
        .split(SPLIT_RE)
        .map((item) => item.trim())
        .filter(Boolean)
      if (parts.length > 1) {
        const next: RecipientRow[] = []
        for (const row of rows) {
          if (row.id === id) {
            parts.forEach((addr, idx) => {
              next.push({
                id: idx === 0 ? id : nextRecipientId(),
                email: addr,
                note: idx === 0 ? row.note : ''
              })
            })
          } else {
            next.push(row)
          }
        }
        onChange(next)
        return
      }
    }
    onChange(rows.map((row) => (row.id === id ? { ...row, email: rawValue } : row)))
  }

  const updateNote = (id: string, note: string): void => {
    onChange(rows.map((row) => (row.id === id ? { ...row, note } : row)))
  }

  const addRow = (): void => {
    onChange([...rows, { id: nextRecipientId(), email: '', note: '' }])
  }

  const removeRow = (id: string): void => {
    const rest = rows.filter((row) => row.id !== id)
    onChange(rest.length > 0 ? rest : [{ id: nextRecipientId(), email: '', note: '' }])
  }

  return (
    <div>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          marginBottom: 8
        }}
      >
        <LabelTip text="收件邮箱" tip="支持添加多位收件人并备注联系人，粘贴多个逗号分隔邮箱会自动拆行" />
        <Button
          type="link"
          icon={<PlusOutlined />}
          onClick={addRow}
          style={{ padding: 0, height: 22 }}
        >
          添加收件人
        </Button>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {rows.map((row, idx) => {
          const trimmed = row.email.trim()
          const valid = Boolean(trimmed) && EMAIL_RE.test(trimmed)
          const invalid = Boolean(trimmed) && !valid
          const isTestingThis = testingRecipientId === row.id
          const isDeleteDisabled = rows.length === 1 && !row.email && !row.note
          return (
            <div key={row.id}>
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'minmax(0, 1.5fr) minmax(0, 1fr) auto',
                  gap: 8,
                  alignItems: 'center'
                }}
              >
                <Input
                  value={row.email}
                  status={invalid ? 'error' : undefined}
                  placeholder={idx === 0 ? 'ops@company.com' : `收件邮箱 ${idx + 1}`}
                  spellCheck={false}
                  onChange={(e) => updateEmail(row.id, e.target.value)}
                />
                <Input
                  value={row.note}
                  placeholder="备注（选填）"
                  maxLength={40}
                  onChange={(e) => updateNote(row.id, e.target.value)}
                />
                <Space size={2}>
                  {onTestRecipient && (
                    <Tooltip title={valid ? `发送测试邮件至 ${trimmed}` : '请先填写有效邮箱地址'}>
                      <Button
                        type="text"
                        icon={<SendOutlined />}
                        loading={isTestingThis}
                        disabled={disabled || !valid || (Boolean(testingRecipientId) && !isTestingThis)}
                        aria-label="发送测试邮件"
                        onClick={() => onTestRecipient(row)}
                      />
                    </Tooltip>
                  )}
                  <Popconfirm
                    title={rows.length > 1 ? '确定移除此收件邮箱？' : '确定清空此收件邮箱？'}
                    description={trimmed ? `邮箱：${trimmed}` : undefined}
                    okText={rows.length > 1 ? '移除' : '清空'}
                    cancelText="取消"
                    okButtonProps={{ danger: true }}
                    disabled={isDeleteDisabled}
                    onConfirm={() => removeRow(row.id)}
                  >
                    <Tooltip title={rows.length > 1 ? '移除' : '清空'}>
                      <Button
                        type="text"
                        danger={rows.length > 1}
                        icon={<DeleteOutlined />}
                        disabled={isDeleteDisabled}
                        aria-label={rows.length > 1 ? '移除' : '清空'}
                      />
                    </Tooltip>
                  </Popconfirm>
                </Space>
              </div>
              {invalid && (
                <div style={{ fontSize: 11.5, color: '#ff4d4f', marginTop: 2 }}>
                  请输入正确的邮箱地址
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}

interface NotifyState {
  emailEnabled: boolean
  wecomEnabled: boolean
  dingtalkEnabled: boolean
  deliveryEmailSmtpHost: string
  deliveryEmailSmtpPort: string
  deliveryEmailSmtpSecurity: string
  deliveryEmailUsername: string
  deliveryEmailPasswordSaved: boolean
  recipients: RecipientRow[]
  deliveryWecomWebhook: string
  deliveryDingtalkWebhook: string
  deliveryDingtalkSecretSaved: boolean
}

interface DrawerFormValues {
  deliveryEmailSmtpHost: string
  deliveryEmailSmtpPort: string
  deliveryEmailSmtpSecurity: string
  deliveryEmailUsername: string
  deliveryEmailPassword: string
  deliveryWecomWebhook: string
  deliveryDingtalkWebhook: string
  deliveryDingtalkSecret: string
}

type ChannelKey = 'smtp_email' | 'wecom_webhook' | 'dingtalk_webhook'

const CHANNEL_META: Record<ChannelKey, { title: string; iconBg: string }> = {
  smtp_email: { title: '邮箱（SMTP）', iconBg: 'linear-gradient(145deg, #007aff, #1f5fff)' },
  wecom_webhook: { title: '企业微信群机器人', iconBg: 'linear-gradient(145deg, #22c55e, #07c160)' },
  dingtalk_webhook: { title: '钉钉群机器人', iconBg: 'linear-gradient(145deg, #38bdf8, #1677ff)' }
}

const INITIAL_STATE: NotifyState = {
  emailEnabled: false,
  wecomEnabled: false,
  dingtalkEnabled: false,
  deliveryEmailSmtpHost: '',
  deliveryEmailSmtpPort: '465',
  deliveryEmailSmtpSecurity: 'auto',
  deliveryEmailUsername: '',
  deliveryEmailPasswordSaved: false,
  recipients: parseRecipientRows(''),
  deliveryWecomWebhook: '',
  deliveryDingtalkWebhook: '',
  deliveryDingtalkSecretSaved: false
}

export default function NotifySettingsPanel(): JSX.Element {
  const { message } = AntApp.useApp()
  const [form] = Form.useForm<DrawerFormValues>()
  const [state, setState] = useState<NotifyState>(INITIAL_STATE)
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [togglingChannel, setTogglingChannel] = useState<ChannelKey | ''>('')
  const [testingChannel, setTestingChannel] = useState<ChannelKey | ''>('')
  const [testingRecipientId, setTestingRecipientId] = useState('')
  const [drawerChannel, setDrawerChannel] = useState<ChannelKey | null>(null)
  const [drawerEnableOnSave, setDrawerEnableOnSave] = useState(false)
  const [drawerRecipients, setDrawerRecipients] = useState<RecipientRow[]>(() => parseRecipientRows(''))
  const [drawerSaving, setDrawerSaving] = useState(false)
  const baselineRef = useRef<Record<string, string>>({})

  const loadSettings = useCallback(async (): Promise<void> => {
    setLoadError('')
    setLoaded(false)
    try {
      const s = await settingsStore.reload()
      const hasMulti =
        'notifyEmailEnabled' in s ||
        'notifyWecomEnabled' in s ||
        'notifyDingtalkEnabled' in s
      const legacyEnabled = (s.deliveryEnabled || '').trim().toLowerCase() === 'true'
      const legacyBackend = (s.deliveryBackend || '').trim().toLowerCase().replace('-', '_')
      const wecomWebhook = (s.deliveryWecomWebhook || s.webhook || '').trim()

      let nextEmail = false
      let nextWecom = false
      let nextDingtalk = false
      if (hasMulti) {
        nextEmail = (s.notifyEmailEnabled || '').trim().toLowerCase() === 'true'
        nextWecom = (s.notifyWecomEnabled || '').trim().toLowerCase() === 'true'
        nextDingtalk = (s.notifyDingtalkEnabled || '').trim().toLowerCase() === 'true'
      } else if (legacyEnabled) {
        nextEmail = legacyBackend === 'smtp_email'
        nextWecom = legacyBackend === 'wecom_webhook'
        nextDingtalk = legacyBackend === 'dingtalk_webhook'
      } else if (wecomWebhook && (s.alertMode || '') === 'wecom') {
        nextWecom = true
      }

      const nextRecipients = parseRecipientRows(
        s.deliveryEmailTo || '',
        s.deliveryEmailRecipientsJson || ''
      )
      const serialized = serializeRecipientRows(nextRecipients)

      const nextState: NotifyState = {
        emailEnabled: nextEmail,
        wecomEnabled: nextWecom,
        dingtalkEnabled: nextDingtalk,
        deliveryEmailSmtpHost: s.deliveryEmailSmtpHost || '',
        deliveryEmailSmtpPort: s.deliveryEmailSmtpPort || '465',
        deliveryEmailSmtpSecurity: s.deliveryEmailSmtpSecurity || 'auto',
        deliveryEmailUsername: s.deliveryEmailUsername || '',
        deliveryEmailPasswordSaved: Boolean(s.deliveryEmailPassword),
        recipients: nextRecipients,
        deliveryWecomWebhook: wecomWebhook,
        deliveryDingtalkWebhook: (s.deliveryDingtalkWebhook || '').trim(),
        deliveryDingtalkSecretSaved: Boolean(s.deliveryDingtalkSecret)
      }

      setState(nextState)
      setDrawerChannel(null)
      baselineRef.current = {
        notifyEmailEnabled: String(nextEmail),
        notifyWecomEnabled: String(nextWecom),
        notifyDingtalkEnabled: String(nextDingtalk),
        deliveryEnabled: String(legacyEnabled),
        deliveryBackend: legacyBackend,
        deliveryEmailSmtpHost: nextState.deliveryEmailSmtpHost,
        deliveryEmailSmtpPort: nextState.deliveryEmailSmtpPort,
        deliveryEmailSmtpSecurity: nextState.deliveryEmailSmtpSecurity,
        deliveryEmailUsername: nextState.deliveryEmailUsername,
        deliveryEmailTo: serialized.emailTo,
        deliveryEmailRecipientsJson: serialized.recipientsJson,
        deliveryWecomWebhook: (s.deliveryWecomWebhook || '').trim(),
        deliveryDingtalkWebhook: nextState.deliveryDingtalkWebhook
      }
      setLoaded(true)
    } catch (err: unknown) {
      setLoadError(err instanceof Error ? err.message : '读取通知设置失败')
    }
  }, [])

  useEffect(() => {
    void loadSettings()
    const onImported = (): void => { void loadSettings() }
    window.addEventListener('settings-imported', onImported)
    return () => window.removeEventListener('settings-imported', onImported)
  }, [loadSettings])

  const validRecipientCount = state.recipients.filter((r) => EMAIL_RE.test(r.email.trim())).length
  const emailConfigured = Boolean(
    state.deliveryEmailSmtpHost.trim() &&
    EMAIL_RE.test(state.deliveryEmailUsername.trim()) &&
    validRecipientCount > 0
  )
  const wecomConfigured = Boolean(state.deliveryWecomWebhook.trim())
  const dingtalkConfigured = Boolean(state.deliveryDingtalkWebhook.trim())

  const isChannelConfigured = (ch: ChannelKey): boolean => {
    if (ch === 'smtp_email') return emailConfigured
    if (ch === 'wecom_webhook') return wecomConfigured
    return dingtalkConfigured
  }

  const isChannelEnabled = (ch: ChannelKey): boolean => {
    if (ch === 'smtp_email') return state.emailEnabled
    if (ch === 'wecom_webhook') return state.wecomEnabled
    return state.dingtalkEnabled
  }

  const persistSnapshot = async (
    next: NotifyState,
    secrets?: { emailPassword?: string; dingtalkSecret?: string }
  ): Promise<void> => {
    const { emailTo, recipientsJson } = serializeRecipientRows(next.recipients)
    const anyEnabled = next.emailEnabled || next.wecomEnabled || next.dingtalkEnabled
    const primaryBackend = next.emailEnabled
      ? 'smtp_email'
      : next.wecomEnabled
        ? 'wecom_webhook'
        : next.dingtalkEnabled
          ? 'dingtalk_webhook'
          : (baselineRef.current.deliveryBackend || 'smtp_email')

    const kv: Record<string, string> = {
      notifyEmailEnabled: String(next.emailEnabled),
      notifyWecomEnabled: String(next.wecomEnabled),
      notifyDingtalkEnabled: String(next.dingtalkEnabled),
      deliveryEnabled: String(anyEnabled),
      deliveryBackend: primaryBackend,
      deliveryEmailSmtpHost: next.deliveryEmailSmtpHost.trim(),
      deliveryEmailSmtpPort: next.deliveryEmailSmtpPort.trim() || '465',
      deliveryEmailSmtpSecurity: next.deliveryEmailSmtpSecurity.trim() || 'auto',
      deliveryEmailUsername: next.deliveryEmailUsername.trim(),
      deliveryEmailTo: emailTo,
      deliveryEmailRecipientsJson: recipientsJson,
      deliveryWecomWebhook: next.deliveryWecomWebhook.trim(),
      deliveryDingtalkWebhook: next.deliveryDingtalkWebhook.trim()
    }

    const changed: Record<string, string> = {}
    for (const [k, val] of Object.entries(kv)) {
      if (baselineRef.current[k] === val) continue
      changed[k] = val
    }
    const emailPassword = (secrets?.emailPassword || '').trim()
    const dingtalkSecret = (secrets?.dingtalkSecret || '').trim()
    if (emailPassword) changed.deliveryEmailPassword = emailPassword
    if (dingtalkSecret) changed.deliveryDingtalkSecret = dingtalkSecret

    if (Object.keys(changed).length > 0) {
      await settingsStore.save(changed)
      await settingsStore.reload()
      const nextBase = { ...baselineRef.current, ...changed }
      delete nextBase.deliveryEmailPassword
      delete nextBase.deliveryDingtalkSecret
      baselineRef.current = nextBase
      window.dispatchEvent(new Event('settings-updated'))
    }

    setState({
      ...next,
      recipients: parseRecipientRows(emailTo, recipientsJson),
      deliveryEmailPasswordSaved: next.deliveryEmailPasswordSaved || Boolean(emailPassword),
      deliveryDingtalkSecretSaved: next.deliveryDingtalkSecretSaved || Boolean(dingtalkSecret)
    })
  }

  const openChannelDrawer = (channel: ChannelKey, enableOnSave = false): void => {
    setDrawerChannel(channel)
    setDrawerEnableOnSave(enableOnSave)
    setDrawerRecipients(state.recipients.map((r) => ({ ...r })))
    form.setFieldsValue({
      deliveryEmailSmtpHost: state.deliveryEmailSmtpHost,
      deliveryEmailSmtpPort: state.deliveryEmailSmtpPort,
      deliveryEmailSmtpSecurity: state.deliveryEmailSmtpSecurity,
      deliveryEmailUsername: state.deliveryEmailUsername,
      deliveryEmailPassword: '',
      deliveryWecomWebhook: state.deliveryWecomWebhook,
      deliveryDingtalkWebhook: state.deliveryDingtalkWebhook,
      deliveryDingtalkSecret: ''
    })
  }

  const handleToggleChannel = async (channel: ChannelKey, checked: boolean): Promise<void> => {
    if (!loaded || togglingChannel) return
    if (checked && !isChannelConfigured(channel)) {
      openChannelDrawer(channel, true)
      return
    }
    setTogglingChannel(channel)
    try {
      const next: NotifyState = {
        ...state,
        emailEnabled: channel === 'smtp_email' ? checked : state.emailEnabled,
        wecomEnabled: channel === 'wecom_webhook' ? checked : state.wecomEnabled,
        dingtalkEnabled: channel === 'dingtalk_webhook' ? checked : state.dingtalkEnabled
      }
      await persistSnapshot(next)
      message.success(`${checked ? '已开启' : '已暂停'}${CHANNEL_META[channel].title}`)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '切换失败')
    } finally {
      setTogglingChannel('')
    }
  }

  const validateAndBuildDrawerState = (
    channel: ChannelKey,
    requireValid: boolean,
    singleRecipient?: string
  ): { next: NotifyState; emailPassword: string; dingtalkSecret: string } | null => {
    const v = form.getFieldsValue(true) as Partial<DrawerFormValues>
    const smtpHost = String(v.deliveryEmailSmtpHost ?? '').trim()
    const smtpPort = String(v.deliveryEmailSmtpPort ?? '465').trim() || '465'
    const smtpSecurity = String(v.deliveryEmailSmtpSecurity ?? 'auto').trim() || 'auto'
    const emailUsername = String(v.deliveryEmailUsername ?? '').trim()
    const emailPassword = String(v.deliveryEmailPassword ?? '').trim()
    const wecomWebhook = String(v.deliveryWecomWebhook ?? '').trim()
    const dingtalkWebhook = String(v.deliveryDingtalkWebhook ?? '').trim()
    const dingtalkSecret = String(v.deliveryDingtalkSecret ?? '').trim()

    if (requireValid) {
      if (channel === 'smtp_email') {
        if (!smtpHost) {
          message.warning('请填写 SMTP 服务器地址')
          return null
        }
        if (!emailUsername || !EMAIL_RE.test(emailUsername)) {
          message.warning('请填写有效的发件邮箱')
          return null
        }
        if (singleRecipient) {
          if (!EMAIL_RE.test(singleRecipient)) {
            message.warning(`收件邮箱格式无效（${singleRecipient}）`)
            return null
          }
        } else {
          const rcptErr = validateRecipientRows(drawerRecipients)
          if (rcptErr) {
            message.warning(rcptErr)
            return null
          }
        }
      } else if (channel === 'wecom_webhook' && !wecomWebhook) {
        message.warning('请填写企业微信群机器人 Webhook 地址')
        return null
      } else if (channel === 'dingtalk_webhook' && !dingtalkWebhook) {
        message.warning('请填写钉钉群机器人 Webhook 地址')
        return null
      }
    }

    const next: NotifyState = {
      ...state,
      ...(channel === 'smtp_email'
        ? {
            deliveryEmailSmtpHost: smtpHost,
            deliveryEmailSmtpPort: smtpPort,
            deliveryEmailSmtpSecurity: smtpSecurity,
            deliveryEmailUsername: emailUsername,
            recipients: drawerRecipients,
            emailEnabled: drawerEnableOnSave ? true : state.emailEnabled
          }
        : {}),
      ...(channel === 'wecom_webhook'
        ? {
            deliveryWecomWebhook: wecomWebhook,
            wecomEnabled: drawerEnableOnSave ? true : state.wecomEnabled
          }
        : {}),
      ...(channel === 'dingtalk_webhook'
        ? {
            deliveryDingtalkWebhook: dingtalkWebhook,
            dingtalkEnabled: drawerEnableOnSave ? true : state.dingtalkEnabled
          }
        : {})
    }
    return { next, emailPassword, dingtalkSecret }
  }

  const handleSaveDrawer = async (): Promise<void> => {
    if (!drawerChannel || !loaded) return
    const needValidate = drawerEnableOnSave || isChannelEnabled(drawerChannel)
    const built = validateAndBuildDrawerState(drawerChannel, needValidate)
    if (!built) return
    setDrawerSaving(true)
    try {
      await persistSnapshot(built.next, {
        emailPassword: built.emailPassword,
        dingtalkSecret: built.dingtalkSecret
      })
      message.success(drawerEnableOnSave ? `${CHANNEL_META[drawerChannel].title}已保存并开启` : '通道配置已保存')
      setDrawerChannel(null)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '保存失败')
    } finally {
      setDrawerSaving(false)
    }
  }

  const sendTestAlert = async (channel: ChannelKey, fromDrawer: boolean, singleRecipient?: string): Promise<void> => {
    if (!loaded) return
    if (singleRecipient) setTestingRecipientId(singleRecipient)
    else setTestingChannel(channel)
    try {
      if (fromDrawer) {
        const built = validateAndBuildDrawerState(channel, true, singleRecipient)
        if (!built) return
        // 测试时不强行改开关状态，仅保存最新填写参数
        const keepSwitch: NotifyState = {
          ...built.next,
          emailEnabled: state.emailEnabled,
          wecomEnabled: state.wecomEnabled,
          dingtalkEnabled: state.dingtalkEnabled
        }
        await persistSnapshot(keepSwitch, {
          emailPassword: built.emailPassword,
          dingtalkSecret: built.dingtalkSecret
        })
        form.setFieldsValue({ deliveryEmailPassword: '', deliveryDingtalkSecret: '' })
      }
      const res = await api.testAlert(channel, singleRecipient)
      const labelMap: Record<ChannelKey, string> = {
        smtp_email: singleRecipient ? `测试邮件已发送至 ${singleRecipient}` : '测试邮件已发送，请查收收件箱',
        wecom_webhook: '测试通知已发送至企业微信群',
        dingtalk_webhook: '测试通知已发送至钉钉群'
      }
      if (res.sent) message.success(labelMap[channel])
      else message.warning(res.error || '发送失败，请核对配置')
    } catch (err: unknown) {
      message.error('测试发送失败: ' + (err instanceof Error ? err.message : String(err)))
    } finally {
      setTestingChannel('')
      setTestingRecipientId('')
    }
  }

  const enabledCount = Number(state.emailEnabled) + Number(state.wecomEnabled) + Number(state.dingtalkEnabled)

  const channels: Array<{
    key: ChannelKey
    title: string
    icon: JSX.Element
    iconBg: string
    enabled: boolean
    configured: boolean
    summary: string
  }> = [
    {
      key: 'smtp_email',
      title: '邮箱（SMTP）',
      icon: <MailOutlined />,
      iconBg: CHANNEL_META.smtp_email.iconBg,
      enabled: state.emailEnabled,
      configured: emailConfigured,
      summary: emailConfigured
        ? `${state.deliveryEmailSmtpHost.trim()} · ${validRecipientCount} 位收件人`
        : '未配置'
    },
    {
      key: 'wecom_webhook',
      title: '企业微信群机器人',
      icon: <MessageOutlined />,
      iconBg: CHANNEL_META.wecom_webhook.iconBg,
      enabled: state.wecomEnabled,
      configured: wecomConfigured,
      summary: wecomConfigured ? '已配置 Webhook' : '未配置'
    },
    {
      key: 'dingtalk_webhook',
      title: '钉钉群机器人',
      icon: <BellOutlined />,
      iconBg: CHANNEL_META.dingtalk_webhook.iconBg,
      enabled: state.dingtalkEnabled,
      configured: dingtalkConfigured,
      summary: dingtalkConfigured
        ? (state.deliveryDingtalkSecretSaved ? '已配置 Webhook · 已加签' : '已配置 Webhook')
        : '未配置'
    }
  ]

  return (
    <div className="settings-pane">
      <div className="apple-pane-header">
        <div className="apple-pane-header-row">
          <div className="apple-pane-title-line">
            <h2 className="apple-pane-title">通知推送</h2>
            <Tooltip title="登录暂停、UKey 保护、反爬熔断或采集异常时通过外网推送，支持多通道同时开启；关闭开关仅暂停发送，不会清除已存配置">
              <QuestionCircleOutlined className="apple-tip-icon" />
            </Tooltip>
            <span className={`apple-status-pill${enabledCount > 0 ? ' is-accent' : ''}`}>
              {enabledCount > 0 ? `已开启 ${enabledCount} 个` : '全部关闭'}
            </span>
          </div>
        </div>
      </div>

      {loadError && (
        <Alert
          type="error"
          showIcon
          message="通知设置读取失败"
          description={loadError}
          action={<Button onClick={() => { void loadSettings() }}>重试</Button>}
        />
      )}

      <section className="apple-section">
        <div className="apple-section-head">
          <span className="apple-section-title">推送通道</span>
        </div>

        <div className="apple-group">
          {channels.map((ch) => (
            <div
              key={ch.key}
              className="apple-row is-clickable"
              onClick={() => openChannelDrawer(ch.key, false)}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0, flex: 1 }}>
                <span className="apple-channel-icon" style={{ background: ch.iconBg }}>
                  {ch.icon}
                </span>
                <div className="apple-row-label">
                  <span className="apple-row-title">
                    <span>{ch.title}</span>
                    {ch.enabled ? (
                      <span className="apple-status-pill is-ok">已开启</span>
                    ) : ch.configured ? (
                      <span className="apple-status-pill">已暂停</span>
                    ) : null}
                  </span>
                  <span className="apple-row-desc">{ch.summary}</span>
                </div>
              </div>

              <div className="apple-row-control" onClick={(e) => e.stopPropagation()}>
                {ch.configured && (
                  <Tooltip title="发送测试消息">
                    <Button
                      type="text"
                      size="small"
                      icon={<SendOutlined />}
                      loading={testingChannel === ch.key}
                      disabled={!loaded || Boolean(testingChannel) || Boolean(togglingChannel)}
                      onClick={() => { void sendTestAlert(ch.key, false) }}
                    >
                      测试
                    </Button>
                  </Tooltip>
                )}
                <Button
                  type="text"
                  size="small"
                  style={{ color: 'var(--apple-label-2)' }}
                  disabled={!loaded}
                  onClick={() => openChannelDrawer(ch.key, false)}
                >
                  <span>{ch.configured ? '配置' : '去配置'}</span>
                  <RightOutlined style={{ fontSize: 11, marginLeft: 3 }} />
                </Button>
                <Switch
                  checked={ch.enabled}
                  loading={togglingChannel === ch.key}
                  disabled={!loaded || Boolean(togglingChannel)}
                  checkedChildren="开"
                  unCheckedChildren="关"
                  onChange={(checked) => { void handleToggleChannel(ch.key, checked) }}
                />
              </div>
            </div>
          ))}
        </div>
      </section>

      <Drawer
        open={drawerChannel !== null}
        onClose={() => { if (!drawerSaving) setDrawerChannel(null) }}
        title={drawerChannel ? `${CHANNEL_META[drawerChannel].title}配置` : ''}
        width={drawerChannel === 'smtp_email' ? 560 : 460}
        destroyOnClose={false}
        footer={
          drawerChannel && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <Button
                icon={drawerChannel === 'smtp_email' ? <SendOutlined /> : <BellOutlined />}
                loading={testingChannel === drawerChannel}
                disabled={!loaded || drawerSaving}
                onClick={() => { void sendTestAlert(drawerChannel, true) }}
              >
                {drawerChannel === 'smtp_email' ? '测试发信' : '测试推送'}
              </Button>
              <Space size={8}>
                <Button disabled={drawerSaving} onClick={() => setDrawerChannel(null)}>
                  取消
                </Button>
                <Button
                  type="primary"
                  icon={<SaveOutlined />}
                  loading={drawerSaving}
                  disabled={!loaded || Boolean(testingChannel)}
                  onClick={() => { void handleSaveDrawer() }}
                >
                  {drawerEnableOnSave ? '保存并开启' : '保存'}
                </Button>
              </Space>
            </div>
          )
        }
      >
        <Form form={form} layout="vertical" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          {drawerChannel === 'smtp_email' && (
            <>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12, color: 'var(--apple-label-2)' }}>常用预设：</span>
                {SMTP_PRESETS.map((preset) => (
                  <Button
                    key={preset.label}
                    size="small"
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

              <div style={{ display: 'grid', gridTemplateColumns: '1.6fr 0.7fr 0.9fr', gap: 12 }}>
                <Form.Item name="deliveryEmailSmtpHost" label="SMTP 服务器" style={{ marginBottom: 0 }}>
                  <Input placeholder="smtp.qq.com" />
                </Form.Item>
                <Form.Item name="deliveryEmailSmtpPort" label="端口" style={{ marginBottom: 0 }}>
                  <Input placeholder="465" />
                </Form.Item>
                <Form.Item name="deliveryEmailSmtpSecurity" label="加密方式" style={{ marginBottom: 0 }}>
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

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                <Form.Item name="deliveryEmailUsername" label="发件邮箱" style={{ marginBottom: 0 }}>
                  <Input placeholder="name@example.com" />
                </Form.Item>
                <Form.Item
                  name="deliveryEmailPassword"
                  label={<LabelTip text="授权码 / 密码" tip="QQ、163、企业邮箱请填客户端授权码而非网页登录密码" />}
                  style={{ marginBottom: 0 }}
                >
                  <Input.Password
                    placeholder={state.deliveryEmailPasswordSaved ? '已保存，留空不变' : '输入授权码'}
                    autoComplete="new-password"
                  />
                </Form.Item>
              </div>

              <RecipientEmailList
                rows={drawerRecipients}
                onChange={setDrawerRecipients}
                onTestRecipient={(row) => {
                  const target = row.email.trim()
                  if (!target || !EMAIL_RE.test(target)) {
                    message.warning('请先填写有效的收件邮箱地址')
                    return
                  }
                  void sendTestAlert('smtp_email', true, target)
                }}
                testingRecipientId={
                  drawerRecipients.find((r) => r.email.trim() === testingRecipientId)?.id || ''
                }
                disabled={!loaded || drawerSaving || Boolean(testingChannel)}
              />
            </>
          )}

          {drawerChannel === 'wecom_webhook' && (
            <Form.Item name="deliveryWecomWebhook" label="Webhook 地址" style={{ marginBottom: 0 }}>
              <Input.Password placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." />
            </Form.Item>
          )}

          {drawerChannel === 'dingtalk_webhook' && (
            <>
              <Form.Item name="deliveryDingtalkWebhook" label="Webhook 地址" style={{ marginBottom: 0 }}>
                <Input.Password placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." />
              </Form.Item>
              <Form.Item
                name="deliveryDingtalkSecret"
                label={<LabelTip text="加签密钥（选填）" tip="钉钉机器人开启「加签」安全设置时填写 SEC 开头的密钥" />}
                style={{ marginBottom: 0 }}
              >
                <Input.Password
                  placeholder={state.deliveryDingtalkSecretSaved ? '已保存，留空不变' : 'SEC...（选填）'}
                  autoComplete="new-password"
                />
              </Form.Item>
            </>
          )}
        </Form>
      </Drawer>
    </div>
  )
}
