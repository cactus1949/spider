import { useCallback, useEffect, useState } from 'react'
import { App as AntApp, Form, Select, Space, Switch, Tooltip } from 'antd'
import { QuestionCircleOutlined } from '@ant-design/icons'
import { api, type UploadProfile } from '../services/api'
import { RefreshIconButton } from './RefreshIconButton'

const uploadLabel = (
  <span>
    自动上传
    <Tooltip title="开启自动上传会按双网卡分流或配置的上传通道自动发送采集结果">
      <QuestionCircleOutlined style={{ marginLeft: 6, color: '#8A8F95' }} />
    </Tooltip>
  </span>
)

/** 任务基本信息和补数据共用的上传配置、自动上传开关。 */
export default function TaskUploadFields({
  active,
  profileId,
  autoUpload,
  onChange
}: {
  active: boolean
  profileId?: string
  autoUpload?: boolean
  onChange?: (next: { profileId: string; autoUpload: boolean }) => void
}): JSX.Element {
  const { message } = AntApp.useApp()
  const [profiles, setProfiles] = useState<UploadProfile[]>([])
  const [loading, setLoading] = useState(false)

  const loadProfiles = useCallback(async (showToast = false): Promise<void> => {
    setLoading(true)
    try {
      const res = await api.listUploadProfiles()
      const list = res.profiles || []
      setProfiles(list)
      if (showToast) {
        if (list.length > 0) message.success(`已刷新 ${list.length} 个上传配置`)
        else message.info('当前暂无上传配置，请先在「设置 → 数据上传」中添加')
      }
    } catch {
      setProfiles([])
      if (showToast) message.error('刷新上传配置失败')
    } finally {
      setLoading(false)
    }
  }, [message])

  useEffect(() => {
    if (!active) return
    void loadProfiles(false)
  }, [active, loadProfiles])

  const options = profiles.map((item) => ({ label: item.name, value: item.id }))
  if (onChange) {
    return (
      <div className="task-form-grid">
        <div>
          <div className="catchup-field-label">上传配置</div>
          <Space.Compact style={{ width: '100%' }}>
            <Select
              allowClear
              loading={loading}
              placeholder="不上传"
              style={{ flex: 1, minWidth: 0 }}
              value={profileId || undefined}
              options={options}
              notFoundContent={loading ? '正在读取上传配置…' : '暂无上传配置，可点右侧刷新'}
              onChange={(value) => onChange({ profileId: value || '', autoUpload: Boolean(autoUpload) })}
            />
            <RefreshIconButton
              loading={loading}
              tooltip="刷新上传配置列表"
              onClick={() => { void loadProfiles(true) }}
            />
          </Space.Compact>
        </div>
        <div>
          <div className="catchup-field-label">{uploadLabel}</div>
          <Switch
            checked={Boolean(autoUpload)}
            checkedChildren="开"
            unCheckedChildren="关"
            onChange={(checked) => onChange({ profileId: profileId || '', autoUpload: checked })}
          />
        </div>
      </div>
    )
  }

  return (
    <>
      <Form.Item label="上传配置">
        <Space.Compact style={{ width: '100%' }}>
          <Form.Item name="uploadProfileId" noStyle>
            <Select
              allowClear
              loading={loading}
              placeholder="不上传"
              style={{ flex: 1, minWidth: 0 }}
              options={options}
              notFoundContent={loading ? '正在读取上传配置…' : '暂无上传配置，可点右侧刷新'}
            />
          </Form.Item>
          <RefreshIconButton
            loading={loading}
            tooltip="刷新上传配置列表"
            onClick={() => { void loadProfiles(true) }}
          />
        </Space.Compact>
      </Form.Item>
      <Form.Item label={uploadLabel} name="autoUpload" valuePropName="checked">
        <Switch checkedChildren="开" unCheckedChildren="关" />
      </Form.Item>
    </>
  )
}
