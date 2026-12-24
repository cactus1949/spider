import { useCallback, useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { Alert, App, Button, Dropdown, Form, Input, Modal, Select, Space, Tag, Tooltip, Typography } from 'antd'
import {
  ChromeOutlined,
  ClockCircleOutlined,
  DownOutlined,
  EllipsisOutlined,
  FolderOpenOutlined,
  PlayCircleOutlined,
  ReloadOutlined,
  SafetyCertificateOutlined,
  UpOutlined
} from '@ant-design/icons'

import { api, backendUrl, settingsStore, type PinGuardEntry, type RuishuFuseState } from '../services/api'
import { appearanceStore } from '../theme'
import ActiveRunOverlay, { ActiveRunDock, type OverlayMode } from './ActiveRunOverlay'
import ProgressModal from './ProgressModal'

const PAGE_LOAD_FAILED = '业务页面加载失败（chrome-error），请在专用浏览器中刷新并确认 U-Key 证书客户端已运行后重新登录'

type Page = {
  id: string
  title: string
  url: string
  load_error?: boolean
  kind?: 'workbench' | 'business' | 'error' | 'blank' | 'other'
  poisoned?: boolean
}

function pageLabel(page: Page): string {
  const prefix =
    page.poisoned
      ? '[400异常] '
      : page.load_error
        ? '[加载失败] '
        : page.kind === 'workbench'
          ? '[工作台] '
          : page.kind === 'business'
            ? '[业务页] '
            : ''
  return `${prefix}${page.title || '无标题'} · ${page.url}`
}

type Run = {
  id: string
  name: string
  state: string
  reason: string
  pause_version: number
  station?: string
  indicator?: string
  step_label?: string
  pause_requested?: boolean
}

type NextRunInfo = {
  job_id?: string
  task_name?: string
  next_run_at?: string
  next_run_hhmm?: string
  next_run_day_label?: string
  next_run_kind?: string
  next_run_label?: string
  total_gaps?: number | null
  countdown_text?: string
  scheduler_armed?: boolean
  channel?: string
}

type ActiveSessionInfo = {
  station_name?: string
  ukey_serial?: string
  wifi_ssid?: string
  login_identity?: string
  logged_in_at?: string
}

type State = {
  running: boolean
  busy: boolean
  owns_process: boolean
  selected_page_id?: string
  download_dir?: string
  run?: Run
  config: Record<string, string>
  ruishu_fuse?: RuishuFuseState | null
  pin_guards?: PinGuardEntry[]
  next_run?: NextRunInfo | null
  active_session?: ActiveSessionInfo | null
  session_invalidated_reason?: string
}

export default function BrowserSessionPanel(): JSX.Element {
  const navigate = useNavigate()
  const location = useLocation()
  const hideTopSchedule = location.pathname === '/' || location.pathname === '/tasks'
  const { message, modal, notification } = App.useApp()
  const [state, setState] = useState<State | null>(null)
  const [pages, setPages] = useState<Page[]>([])
  const [open, setOpen] = useState(false)
  const [showAdvanced, setShowAdvanced] = useState(false)
  const [loading, setLoading] = useState(false)
  const [diagWorking, setDiagWorking] = useState(false)
  const [quickRun, setQuickRun] = useState<{ id: string; title: string } | null>(null)
  const [form] = Form.useForm()

  const notifiedPauseRef = useRef('')
  const notifiedFuseRef = useRef('')

  const refresh = useCallback(async () => {
    try {
      const res = await fetch(await backendUrl('/api/browser/status'))
      if (!res.ok) return
      const next: State = await res.json()
      setState(next)
      if (next.running && !next.busy) {
        const result = await fetch(await backendUrl('/api/browser/pages'))
        if (result.ok) setPages(await result.json())
      } else if (!next.running) {
        setPages([])
      }
    } catch { /* backend may be starting */ }
  }, [])

  useEffect(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), 2000)
    return () => window.clearInterval(timer)
  }, [refresh])

  // 当任务首次进入人工接管暂停或瑞数 400 熔断时，发出不自动关闭的提醒。
  // 仅在未开启「任务悬浮控制条」时才把主窗口抢到前台：开启时由桌面置顶胶囊展示暂停/熔断与操作按钮，
  // 若这里再 raiseMainWindow 会把主窗口抬到 Chrome 之上反而遮住胶囊（系统通知仍保留）。
  useEffect(() => {
    const shouldRaiseMainWindow = !appearanceStore.get().floatingCapsuleEnabled
    const run = state?.run
    if (state?.busy && run?.state === 'paused') {
      const pauseKey = `${run.id}:${run.pause_version}`
      if (notifiedPauseRef.current !== pauseKey) {
        notifiedPauseRef.current = pauseKey
        if (shouldRaiseMainWindow) void window.api?.raiseMainWindow?.().catch(() => {})
        notification.warning({
          key: 'spider-takeover-paused',
          message: `任务已暂停，等待处理：${run.name}`,
          description: run.reason || '请在专用浏览器处理后点击「我已处理，继续」。',
          duration: 0
        })
      }
    } else if (notifiedPauseRef.current) {
      notifiedPauseRef.current = ''
      notification.destroy('spider-takeover-paused')
    }

    const fuse = state?.ruishu_fuse
    if (fuse?.tripped) {
      const fuseKey = fuse.tripped_at || fuse.reason || 'tripped'
      if (notifiedFuseRef.current !== fuseKey) {
        notifiedFuseRef.current = fuseKey
        if (shouldRaiseMainWindow) void window.api?.raiseMainWindow?.().catch(() => {})
        notification.error({
          key: 'spider-ruishu-fuse',
          message: '紧急：已触发瑞数反爬 400 全局熔断',
          description: '已自动停止采集并生成脱敏诊断包。请先将诊断包发给研发排查修复，再解除熔断。',
          duration: 0
        })
      }
    } else if (notifiedFuseRef.current) {
      notifiedFuseRef.current = ''
      notification.destroy('spider-ruishu-fuse')
    }
  }, [state, notification])

  const action = async (path: string, body?: unknown): Promise<boolean> => {
    setLoading(true)
    try {
      const res = await fetch(await backendUrl(`/api/browser/${path}`), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body === undefined ? undefined : JSON.stringify(body)
      })
      const result = await res.json().catch(() => ({}))
      if (!res.ok || result.status === 'error') {
        throw new Error(result.message || result.detail || '操作失败')
      }
      if (path === 'auth/check') {
        if (result.state === 'authenticated') message.success('业务登录状态已验证')
        else message.warning(result.reason || '尚未确认登录')
      } else if (path === 'reset') {
        message.success(`已清除 ${result.origin || '当前站点'} 的 Cookie 并刷新`)
      } else if (path === 'pause') {
        message.info('已发出暂停指令，将在当前安全点暂停')
      } else if (path === 'cancel') {
        message.warning('已发出停止指令，正在中止任务并释放资源')
      }
      await refresh()
      return true
    } catch (error) {
      message.error(error instanceof Error ? error.message : String(error))
      return false
    } finally {
      setLoading(false)
    }
  }

  const confirmStopRun = (run: Run): void => {
    modal.confirm({
      title: '确认立即停止当前采集任务？',
      content: (
        <div style={{ lineHeight: 1.7 }}>
          <div>
            即将中止任务 <strong>「{run.name}」</strong>
            {run.station ? <>（当前场站：{run.station}）</> : null}。
          </div>
          <div style={{ color: '#64748b', marginTop: 4 }}>
            停止后会立即释放浏览器与工作站硬件锁；本次已完成下载的数据文件会保留。
          </div>
        </div>
      ),
      okText: '确认停止',
      cancelText: '继续运行',
      okButtonProps: { danger: true },
      onOk: async () => {
        await action('cancel', { run_id: run.id })
      }
    })
  }

  const handleOpenFuseDiag = async (fuse: RuishuFuseState): Promise<void> => {
    if (fuse.diag_zip_path && window.api?.revealFile) {
      await window.api.revealFile(fuse.diag_zip_path)
      return
    }
    setDiagWorking(true)
    try {
      const settings = await settingsStore.load().catch(() => ({} as Record<string, string>))
      const rel = await window.api?.getReleaseInfo?.().catch(() => null)
      const res = await api.downloadDiagnostics(settings.downloadDir || '', rel?.version || '')
      message.success(`诊断包已导出：${res.filename}`)
      if (res.path && window.api?.revealFile) await window.api.revealFile(res.path)
    } catch (err) {
      message.error('导出诊断包失败：' + (err instanceof Error ? err.message : String(err)))
    } finally {
      setDiagWorking(false)
    }
  }

  const confirmClearRuishuFuse = (): void => {
    modal.confirm({
      title: '确认排查完成并解除瑞数 400 熔断？',
      content: (
        <div style={{ lineHeight: 1.7 }}>
          <div>解除后将恢复自动与手动采集任务，并尝试清空当前业务站点 Cookie 后刷新页面。</div>
          <div style={{ color: '#b91c1c', marginTop: 4 }}>
            请务必先确认研发已定位并修复触发 400 的操作，否则重跑仍可能再次触发反爬。
          </div>
        </div>
      ),
      okText: '清 Cookie 并解除熔断',
      cancelText: '暂不解除',
      okButtonProps: { danger: true },
      onOk: async () => {
        setLoading(true)
        try {
          await api.clearRuishuGuard(true)
          message.success('已解除瑞数 400 熔断并尝试重置 Cookie')
          await refresh()
        } catch (err) {
          message.error('解除熔断失败：' + (err instanceof Error ? err.message : String(err)))
        } finally {
          setLoading(false)
        }
      }
    })
  }

  const confirmClearPinGuards = (): void => {
    modal.confirm({
      title: '确认已核对 U-Key 证书密码并解除防锁卡保护？',
      content: '建议先在「网站与网络」更新正确的证书密码（改密后会自动解除）；仅在确认原密码确实正确时手动解除。',
      okText: '确认解除',
      cancelText: '取消',
      onOk: async () => {
        setLoading(true)
        try {
          await api.clearPinGuard('')
          message.success('已解除 U-Key PIN 防锁卡保护')
          await refresh()
        } catch (err) {
          message.error('解除失败：' + (err instanceof Error ? err.message : String(err)))
        } finally {
          setLoading(false)
        }
      }
    })
  }

  const configure = (): void => {
    setShowAdvanced(false)
    form.setFieldsValue({
      ...state?.config,
      mode: 'managed',
      auth_policy: state?.config.auth_policy || 'reuse_only',
      target_origin: state?.config.target_origin || 'https://pm.gd.csg.cn',
      success_selector: state?.config.success_selector || '.ant-menu-horizontal, .el-menu',
      profile_dir: state?.config.mode === 'managed' ? state?.config.profile_dir || '' : ''
    })
    setOpen(true)
  }

  const run = state?.run
  const fuse = state?.ruishu_fuse?.tripped ? state.ruishu_fuse : null
  const pinGuards = state?.pin_guards || []
  const isBusy = Boolean(state?.busy && run)
  const isPaused = Boolean(isBusy && run?.state === 'paused')
  const isRunning = Boolean(isBusy && run?.state === 'running')

  const overlayMode: OverlayMode = fuse
    ? 'fuse'
    : isPaused
      ? 'paused'
      : isRunning
        ? 'running'
        : 'idle'

  const currentPage = pages.find((p) => p.id === state?.selected_page_id)
  const hasLoadError = Boolean(currentPage?.load_error)

  const moreMenuItems = [
    { key: 'configure', label: '修改连接与登录策略' },
    { key: 'detach', label: '断开浏览器连接', disabled: Boolean(state?.busy) },
    ...(state?.owns_process ? [{ key: 'close', label: '关闭专用浏览器', disabled: Boolean(state?.busy) }] : []),
    { type: 'divider' as const },
    { key: 'reset', label: '清空站点 Cookie 并刷新', danger: true, disabled: Boolean(state?.busy || !state?.selected_page_id) }
  ]

  return (
    <>
      <ActiveRunOverlay mode={overlayMode} />
      {isBusy && run && (
        <ActiveRunDock
          run={run}
          loading={loading}
          isFuse={Boolean(fuse)}
          onPause={() => { void action('pause', { run_id: run.id }) }}
          onResume={() => { void action('resume', { run_id: run.id, pause_version: run.pause_version }) }}
          onSkipStation={
            run.station
              ? () => { void action('skip-station', { run_id: run.id, pause_version: run.pause_version }) }
              : undefined
          }
          onStop={() => confirmStopRun(run)}
        />
      )}
      <div
        className="browser-session-bar"
        style={{
          padding: '6px 18px',
          background: 'var(--app-surface, #fff)',
          borderBottom: '1px solid var(--app-border, #eee)',
          flexShrink: 0
        }}
      >
        {/* 顶行：精简浏览器会话状态 + 下次计划 + 更多操作 */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap' }}>
          <Space wrap size={8} align="center">
            <Tag
              className="browser-status-tag"
              icon={<ChromeOutlined style={{ color: state?.running ? '#10b981' : '#94a3b8' }} />}
              color={state?.running ? 'success' : 'default'}
            >
              {state?.running ? '专用浏览器已连接' : '专用浏览器未启动'}
            </Tag>
            {/* 统一「界面密度」通过 data-ui-size + browser-status-tag 缩放（AntD Tag 不跟 componentSize） */}
            {state?.running && state.active_session?.station_name && (
              <Tag className="browser-status-tag" color="blue" style={{ margin: 0 }}>
                当前会话：{state.active_session.station_name}
                {state.active_session.wifi_ssid ? ` · ${state.active_session.wifi_ssid}` : ''}
              </Tag>
            )}
            {state?.running && state.session_invalidated_reason && (
              <Tag className="browser-status-tag" color="warning" style={{ margin: 0 }}>
                登录待复核：{state.session_invalidated_reason}
              </Tag>
            )}
            {!state?.running && (
              <Button type="primary" ghost onClick={() => configure()} disabled={loading || state?.busy}>
                打开专用浏览器
              </Button>
            )}
            {state?.running && pages.length > 1 && (
              <Select
                aria-label="当前绑定标签"
                value={state.selected_page_id || undefined}
                placeholder="选择绑定标签页"
                showSearch
                optionFilterProp="label"
                style={{ width: 280, maxWidth: '34vw' }}
                disabled={state.busy || loading}
                options={pages.map((page) => ({ value: page.id, label: pageLabel(page) }))}
                onChange={(page_id) => void action('select', { page_id })}
              />
            )}
            {state?.running && pages.length <= 1 && currentPage && (
              <Typography.Text
                type={hasLoadError ? 'warning' : 'secondary'}
                ellipsis
                style={{ maxWidth: 320, fontSize: 12.5 }}
                title={pageLabel(currentPage)}
              >
                {currentPage.title || currentPage.url}
              </Typography.Text>
            )}
            {!isBusy && !hideTopSchedule && state?.next_run?.next_run_hhmm && (() => {
              const nr = state.next_run!
              const namePrefix = nr.task_name ? `${nr.task_name} ` : ''
              const timeSummary = nr.next_run_day_label
                ? `${nr.next_run_day_label} ${nr.next_run_hhmm}`
                : nr.next_run_hhmm
              const countdownSuffix = nr.countdown_text ? `（${nr.countdown_text}）` : ''
              const tip = `下次自动执行：${namePrefix}${nr.next_run_label || nr.next_run_at || nr.next_run_hhmm}${countdownSuffix}，点击前往任务配置`
              const hasGapFill = nr.next_run_kind === 'gap_retry' || nr.next_run_kind === 'daily_fill'
              const gapTip = typeof nr.total_gaps === 'number' && nr.total_gaps > 0
                ? `当前有 ${nr.total_gaps} 项缺失/历史数据待补，点击立即补采`
                : '当前有待补缺口数据，点击立即补采'
              return (
                <Space size={4}>
                  <Tag
                    className="browser-status-tag"
                    icon={<ClockCircleOutlined />}
                    onClick={() => navigate('/tasks')}
                    style={{
                      cursor: 'pointer',
                      marginInlineEnd: 0,
                      background: 'var(--app-surface-subtle, #f8fafc)',
                      borderColor: 'var(--app-border, #e2e8f0)',
                      color: 'var(--app-text-secondary, #475569)'
                    }}
                    title={tip}
                  >
                    下次 {namePrefix}{timeSummary}{countdownSuffix}
                  </Tag>
                  {nr.job_id && hasGapFill && (
                    <Tooltip title={gapTip}>
                      <Button
                        type="primary"
                        ghost
                        icon={<PlayCircleOutlined />}
                        onClick={() => setQuickRun({ id: nr.job_id!, title: `${nr.task_name || nr.job_id}补缺` })}
                      >
                        立即补缺
                      </Button>
                    </Tooltip>
                  )}
                </Space>
              )
            })()}
          </Space>

          <Space size={6}>
            {state?.running && (
              <>
                <Button
                  disabled={state.busy || loading || !state.selected_page_id}
                  onClick={() => void action('auth/check')}
                >
                  检查登录
                </Button>
                <Dropdown
                  trigger={['click']}
                  menu={{
                    items: moreMenuItems,
                    onClick: ({ key }) => {
                      if (key === 'configure') configure()
                      else if (key === 'detach') void action('detach')
                      else if (key === 'close') void action('close')
                      else if (key === 'reset') {
                        modal.confirm({
                          title: '清除当前站点 Cookie 并刷新？',
                          content: '操作会退出当前业务登录态，需要重新登录 U-Key 后继续采集。',
                          okText: '清除并刷新',
                          cancelText: '取消',
                          okButtonProps: { danger: true },
                          onOk: async () => { await action('reset') }
                        })
                      }
                    }
                  }}
                >
                  <Button icon={<EllipsisOutlined />} disabled={loading} aria-label="更多浏览器操作" />
                </Dropdown>
              </>
            )}
            <Button type="text" icon={<ReloadOutlined />} onClick={() => void refresh()} title="刷新状态" />
          </Space>
        </div>

        {hasLoadError && (
          <div style={{ marginTop: 4 }}>
            <Typography.Text type="warning" style={{ fontSize: 12 }}>{PAGE_LOAD_FAILED}</Typography.Text>
          </div>
        )}

        {/* 瑞数反爬 400 全局熔断警示条（不可关闭，必须导出诊断包排查修复后人工解除） */}
        {fuse && (
          <Alert
            type="error"
            showIcon
            style={{ marginTop: 8 }}
            message={
              <span style={{ fontWeight: 600 }}>
                已触发瑞数反爬 400 全局熔断 — 后续采集已自动停止保护
              </span>
            }
            description={
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
                <div style={{ fontSize: 12.5 }}>
                  触发时间：{fuse.tripped_at || '未知'}
                  {fuse.task_name ? ` · 任务：${fuse.task_name}` : ''}
                  {fuse.station ? ` · 场站：${fuse.station}` : ''}
                  {fuse.indicator ? ` · 指标：${fuse.indicator}` : ''}
                </div>
                <div style={{ fontSize: 12.5, color: '#991b1b' }}>
                  原因：{fuse.reason || '网关返回 HTTP 400 / 页面白屏'}
                </div>
                <div style={{ fontSize: 12.5, color: '#7f1d1d' }}>
                  刚刚有操作触发了瑞数风控，在研发排查修复前请勿重跑！请先将诊断包发送给开发人员分析。
                </div>
                <Space wrap size={8} style={{ marginTop: 2 }}>
                  <Button
                    type="primary"
                    danger
                    icon={<FolderOpenOutlined />}
                    loading={diagWorking}
                    onClick={() => { void handleOpenFuseDiag(fuse) }}
                  >
                    {fuse.diag_filename ? `打开诊断包（${fuse.diag_filename}）` : '导出诊断包'}
                  </Button>
                  <Button
                    loading={loading}
                    onClick={() => confirmClearRuishuFuse()}
                  >
                    已修复：清 Cookie 并解除熔断
                  </Button>
                </Space>
              </div>
            }
          />
        )}

        {/* U-Key PIN 防锁卡熔断警示条（不可静默关闭） */}
        {pinGuards.length > 0 && (
          <Alert
            type="warning"
            showIcon
            icon={<SafetyCertificateOutlined />}
            style={{ marginTop: 8 }}
            message={`U-Key 防锁卡保护已拦截 ${pinGuards.length} 个场站（防止连续输错锁死证书）`}
            description={
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
                {pinGuards.map((g) => (
                  <div key={g.station_key} style={{ fontSize: 12.5 }}>
                    <strong>{g.station_key}</strong>：{g.reason}（{g.tripped_at || '近期'}）
                  </div>
                ))}
                <Space wrap size={8} style={{ marginTop: 2 }}>
                  <Button type="primary" onClick={() => navigate('/site-settings')}>
                    去修改证书密码（改密后自动解锁）
                  </Button>
                  <Button loading={loading} onClick={() => confirmClearPinGuards()}>
                    确认密码无误，手动解锁
                  </Button>
                </Space>
              </div>
            }
          />
        )}

        {/* 非运行态残留异常提示（如上次失败/中断，不可静默永久藏匿） */}
        {!isBusy && run && ['interrupted', 'failed'].includes(run.state) && !fuse && (
          <Alert
            style={{ marginTop: 8 }}
            showIcon
            closable
            type={run.state === 'failed' ? 'error' : 'warning'}
            message={`上次任务${run.state === 'failed' ? '执行失败' : '已中断'}：${run.name}`}
            description={run.reason || '请在执行日志中查看详情'}
          />
        )}

        <Modal
          title="打开专用浏览器"
          open={open}
          confirmLoading={loading}
          okText="打开"
          cancelText="取消"
          onCancel={() => setOpen(false)}
          onOk={async () => {
            try {
              const values = await form.validateFields()
              if (await action('connect', { ...values, mode: 'managed' })) setOpen(false)
            } catch { /* form shows validation */ }
          }}
        >
          <Form form={form} layout="vertical" style={{ marginTop: 16 }}>
            <Form.Item name="auth_policy" label="登录方式" rules={[{ required: true }]}>
              <Select
                options={[
                  { value: 'reuse_only', label: '仅复用已有登录；未登录时暂停等待' },
                  { value: 'reuse_or_auto', label: '优先复用，未登录时执行自动登录流程' },
                  { value: 'manual', label: '由用户手动登录后继续' }
                ]}
              />
            </Form.Item>
            <Form.Item name="target_origin" label="业务站点地址" rules={[{ required: true }]}>
              <Input />
            </Form.Item>

            <div style={{ marginBottom: 12 }}>
              <Button
                type="link"
                style={{ paddingInline: 0 }}
                icon={showAdvanced ? <UpOutlined /> : <DownOutlined />}
                onClick={() => setShowAdvanced((v) => !v)}
              >
                {showAdvanced ? '收起高级选项（运维）' : '展开高级选项（运维调试）'}
              </Button>
            </div>

            <div style={{ display: showAdvanced ? 'block' : 'none' }}>
              <Form.Item name="profile_dir" label="专用浏览器数据目录（留空使用默认目录）">
                <Input />
              </Form.Item>
              <Form.Item name="success_selector" label="登录成功元素选择器" rules={[{ required: true }]}>
                <Input />
              </Form.Item>
              <Space align="start" style={{ width: '100%' }}>
                <Form.Item name="identity_selector" label="企业 / 账号选择器（可选）">
                  <Input />
                </Form.Item>
                <Form.Item name="expected_identity" label="预期企业 / 账号文字">
                  <Input />
                </Form.Item>
              </Space>
            </div>

            <Typography.Text type="secondary" style={{ fontSize: 12.5 }}>
              定时任务、手动补数与单步测试共用此会话；任务运行或暂停期间会话保持独占。
            </Typography.Text>
          </Form>
        </Modal>
      </div>
      <ProgressModal
        open={Boolean(quickRun)}
        workflowName={quickRun?.id || ''}
        title={quickRun?.title || '执行任务'}
        headless={false}
        minimized={false}
        isTask={true}
        onClose={() => {
          setQuickRun(null)
          void refresh()
        }}
      />
    </>
  )
}
