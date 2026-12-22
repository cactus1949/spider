import { Button, Tooltip } from 'antd'
import { SyncOutlined } from '@ant-design/icons'
import type { WifiNetwork } from '../services/api'

export interface RefreshIconButtonProps {
  loading?: boolean
  disabled?: boolean
  tooltip?: string
  ariaLabel?: string
  onClick: () => void
}

/**
 * 紧贴下拉框右侧的轻量刷新图标按钮，配合 `<Space.Compact style={{ width: '100%' }}>` 使用。
 */
export function RefreshIconButton({
  loading = false,
  disabled = false,
  tooltip = '重新扫描刷新列表',
  ariaLabel,
  onClick
}: RefreshIconButtonProps): JSX.Element {
  return (
    <Tooltip title={loading ? '正在刷新…' : tooltip}>
      <Button
        htmlType="button"
        className="field-refresh-btn"
        icon={<SyncOutlined spin={loading} />}
        disabled={disabled}
        aria-label={ariaLabel || tooltip}
        onClick={onClick}
        style={{ flexShrink: 0, width: 34, paddingInline: 0 }}
      />
    </Tooltip>
  )
}

/**
 * 构造 WiFi AutoComplete 候选项：若当前已连接的 SSID 未出现在扫描结果中，自动补到首位。
 */
export function buildWifiAutoCompleteOptions(
  networks: WifiNetwork[],
  currentWifi = ''
): { value: string; label: string }[] {
  const seen = new Set<string>()
  const out: { value: string; label: string }[] = []
  const cur = currentWifi.trim()

  for (const item of networks) {
    const ssid = (item.ssid || '').trim()
    if (!ssid || seen.has(ssid)) continue
    seen.add(ssid)
    const isCurrent = Boolean(item.current || (cur && ssid === cur))
    out.push({
      value: ssid,
      label: [
        ssid,
        isCurrent ? '当前' : '',
        item.signal ? `信号 ${item.signal}` : ''
      ].filter(Boolean).join(' · ')
    })
  }

  if (cur && !seen.has(cur)) {
    out.unshift({
      value: cur,
      label: `${cur} · 当前`
    })
  }
  return out
}
