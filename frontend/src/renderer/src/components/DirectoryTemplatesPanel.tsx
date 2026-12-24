import { useCallback, useEffect, useMemo, useState } from 'react'
import { Alert, App as AntApp, Button, Card, Empty, Form, Input, Modal, Popconfirm, Space, Tag, Tooltip } from 'antd'
import {
  CheckCircleFilled,
  DeleteOutlined,
  EditOutlined,
  FolderOutlined,
  InfoCircleOutlined,
  PlusOutlined,
  StarFilled,
  StarOutlined
} from '@ant-design/icons'
import { api, settingsStore, type DirectoryTemplate, type WorkflowInfo } from '../services/api'
import StoragePathModal from './StoragePathModal'

interface TemplateDraft {
  id: string
  name: string
  description: string
  customStructure: string
}

function summarizeStructure(raw: string): string {
  const lines = String(raw || '')
    .split(/\r?\n/)
    .map((l) => l.trim())
    .filter((l) => l.startsWith('-'))
    .map((l) => l.slice(1).trim())
    .filter(Boolean)
  if (!lines.length) return '未编排目录树'
  const folders = lines.filter((l) => !l.startsWith('['))
  const files = lines.filter((l) => l.startsWith('['))
  const head = folders.slice(0, 4).join(' / ')
  if (head) {
    return `层级：${head}${folders.length > 4 ? ` 等 ${folders.length} 级` : ''}${files.length ? ` · 含 ${files.length} 项文件` : ''}`
  }
  return `平铺 ${files.length} 项文件`
}

export default function DirectoryTemplatesPanel(): JSX.Element {
  const { message } = AntApp.useApp()
  const [templates, setTemplates] = useState<DirectoryTemplate[]>([])
  const [defaultId, setDefaultId] = useState<string>('builtin_original')
  const [loaded, setLoaded] = useState(false)
  const [loadError, setLoadError] = useState('')
  const [saving, setSaving] = useState(false)
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([])
  const [downloadRoot, setDownloadRoot] = useState('')

  const [draft, setDraft] = useState<TemplateDraft | null>(null)
  const [treeModalOpen, setTreeModalOpen] = useState(false)

  const loadAll = useCallback(async (): Promise<void> => {
    setLoadError('')
    setLoaded(false)
    try {
      const [tplRes, wfList, settings] = await Promise.all([
        api.listDirectoryTemplates(),
        api.listWorkflows().catch(() => [] as WorkflowInfo[]),
        settingsStore.load().catch(() => ({} as Record<string, string>))
      ])
      setTemplates(tplRes.templates || [])
      setDefaultId(tplRes.defaultId || 'builtin_original')
      setWorkflows(Array.isArray(wfList) ? wfList : [])
      setDownloadRoot(settings.downloadDir || '')
      setLoaded(true)
    } catch (err: unknown) {
      setLoadError(err instanceof Error ? err.message : '读取目录模板库失败')
    }
  }, [])

  useEffect(() => {
    void loadAll()
  }, [loadAll])

  const allIndicatorNames = useMemo(
    () => workflows.filter((w) => !w.name.startsWith('login')).map((w) => w.name),
    [workflows]
  )

  const builtinTemplates = useMemo(() => templates.filter((t) => Boolean(t.builtin)), [templates])
  const customTemplates = useMemo(() => templates.filter((t) => !t.builtin), [templates])

  const persist = async (nextCustom: DirectoryTemplate[], nextDefaultId: string, toastText: string): Promise<void> => {
    setSaving(true)
    try {
      const res = await api.saveDirectoryTemplates(nextCustom, nextDefaultId)
      setTemplates(res.templates || [])
      setDefaultId(res.defaultId || 'builtin_original')
      window.dispatchEvent(new Event('directory-templates-updated'))
      message.success(toastText)
    } catch (err: unknown) {
      message.error(err instanceof Error ? err.message : '保存目录模板失败')
    } finally {
      setSaving(false)
    }
  }

  const handleSetDefault = (id: string): void => {
    void persist(customTemplates, id, '已设为默认导出目录模板')
  }

  const openCreate = (): void => {
    setDraft({
      id: '',
      name: '',
      description: '',
      customStructure: ''
    })
  }

  const openEdit = (tpl: DirectoryTemplate): void => {
    setDraft({
      id: tpl.id,
      name: tpl.name,
      description: tpl.description || '',
      customStructure: tpl.customStructure || ''
    })
  }

  const handleSaveDraft = async (): Promise<void> => {
    if (!draft) return
    const name = draft.name.trim()
    if (!name) {
      message.warning('请填写模板名称')
      return
    }
    if (!draft.customStructure.trim()) {
      message.warning('请先点击「编排目录结构」配置文件夹层级')
      return
    }
    const duplicate = customTemplates.some(
      (item) => item.id !== draft.id && item.name.trim().toLowerCase() === name.toLowerCase()
    )
    if (duplicate) {
      message.warning(`已存在同名模板「${name}」`)
      return
    }
    const nextItem: DirectoryTemplate = {
      id: draft.id || `tpl_${Date.now().toString(36)}`,
      name,
      description: draft.description.trim(),
      builtin: false,
      layout: 'custom_structure',
      customStructure: draft.customStructure.trim()
    }
    const exists = Boolean(draft.id && customTemplates.some((item) => item.id === draft.id))
    const nextCustom = exists
      ? customTemplates.map((item) => (item.id === draft.id ? nextItem : item))
      : [...customTemplates, nextItem]
    await persist(nextCustom, defaultId, exists ? '自定义模板已更新' : '自定义模板已创建')
    setDraft(null)
  }

  const handleDeleteCustom = (tpl: DirectoryTemplate): void => {
    const nextCustom = customTemplates.filter((item) => item.id !== tpl.id)
    const nextDef = defaultId === tpl.id ? 'builtin_original' : defaultId
    void persist(nextCustom, nextDef, `已删除模板「${tpl.name}」`)
  }

  return (
    <div className="settings-pane">
      <div className="apple-pane-header">
        <div className="apple-pane-header-row">
          <div className="apple-pane-title-line">
            <h2 className="apple-pane-title">目录结构模板</h2>
            <Tooltip title="在这里统一维护导出/存储目录模板；数据总览打包下载、个人手动任务与按需补数据均可直接下拉选用，且不影响本机原始底库扫描。">
              <InfoCircleOutlined className="apple-tip-icon" />
            </Tooltip>
            {loaded && (
              <span className="apple-status-pill">{builtinTemplates.length} 内置 · {customTemplates.length} 自定义</span>
            )}
          </div>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!loaded || saving}
            onClick={openCreate}
          >
            新建自定义模板
          </Button>
        </div>
      </div>

      {loadError && (
        <Alert
          type="error"
          showIcon
          message="目录模板库加载失败"
          description={loadError}
          action={<Button onClick={() => { void loadAll() }}>重试</Button>}
        />
      )}

      {/* 自定义模板 */}
      <section className="apple-section">
        <div className="apple-section-head">
          <span className="apple-section-title">自定义模板</span>
        </div>
        {loaded && customTemplates.length === 0 ? (
          <Card style={{ borderRadius: 12 }} styles={{ body: { padding: '12px 16px' } }}>
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description="暂无自定义模板"
            />
          </Card>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(280px, 1fr))', gap: 12 }}>
            {customTemplates.map((tpl) => {
              const isDef = defaultId === tpl.id
              return (
                <Card
                  key={tpl.id}
                  style={{
                    borderRadius: 12,
                    borderColor: isDef ? 'var(--app-primary, #1f5fff)' : undefined
                  }}
                  styles={{ body: { padding: 14 } }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                    <Space size={6} style={{ minWidth: 0 }}>
                      <FolderOutlined style={{ color: '#2563eb' }} />
                      <span style={{ fontWeight: 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {tpl.name}
                      </span>
                      {isDef && <Tag color="blue" bordered={false} style={{ margin: 0 }}>默认</Tag>}
                    </Space>
                    <Space size={2}>
                      <Tooltip title={isDef ? '当前默认模板' : '设为默认模板'}>
                        <Button
                          type="text"
                          size="small"
                          icon={isDef ? <StarFilled style={{ color: '#f59e0b' }} /> : <StarOutlined />}
                          disabled={isDef || saving}
                          onClick={() => handleSetDefault(tpl.id)}
                        />
                      </Tooltip>
                      <Tooltip title="编辑">
                        <Button type="text" size="small" icon={<EditOutlined />} onClick={() => openEdit(tpl)} />
                      </Tooltip>
                      <Popconfirm
                        title={`确定删除自定义模板「${tpl.name}」？`}
                        okText="删除"
                        cancelText="取消"
                        okButtonProps={{ danger: true }}
                        onConfirm={() => handleDeleteCustom(tpl)}
                      >
                        <Tooltip title="删除">
                          <Button type="text" size="small" danger icon={<DeleteOutlined />} />
                        </Tooltip>
                      </Popconfirm>
                    </Space>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--app-text-muted, #6b7280)', marginTop: 6 }}>
                    {tpl.description || summarizeStructure(tpl.customStructure || '')}
                  </div>
                </Card>
              )
            })}
          </div>
        )}
      </section>

      {/* 内置标准模板 */}
      <section className="apple-section">
        <div className="apple-section-head">
          <span className="apple-section-title">内置模板</span>
        </div>
        <div className="apple-group">
          {builtinTemplates.map((tpl) => {
            const isDef = defaultId === tpl.id
            return (
              <div key={tpl.id} className="apple-row">
                <div className="apple-row-label">
                  <span className="apple-row-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <span>{tpl.name}</span>
                    {isDef && (
                      <Tag color="blue" bordered={false} style={{ margin: 0, fontSize: 11 }}>
                        <CheckCircleFilled style={{ marginRight: 3 }} />默认
                      </Tag>
                    )}
                  </span>
                  {tpl.description && <span className="apple-row-desc">{tpl.description}</span>}
                </div>
                <div className="apple-row-control">
                  {!isDef && (
                    <Button size="small" disabled={saving} onClick={() => handleSetDefault(tpl.id)}>
                      设为默认
                    </Button>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      </section>

      <Modal
        open={draft !== null}
        title={draft?.id ? '编辑自定义目录模板' : '新建自定义目录模板'}
        onCancel={() => setDraft(null)}
        onOk={() => { void handleSaveDraft() }}
        okText="保存模板"
        confirmLoading={saving}
        maskClosable={false}
        destroyOnClose
        width={540}
      >
        {draft && (
          <Form layout="vertical" style={{ marginTop: 8 }}>
            <Form.Item label="模板名称" required>
              <Input
                value={draft.name}
                maxLength={64}
                placeholder="例如：给领导汇报结构 / 模型入库目录"
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </Form.Item>
            <Form.Item label="说明（选填）">
              <Input
                value={draft.description}
                maxLength={160}
                placeholder="例如：按场站与年月分目录，适合周报归档"
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
              />
            </Form.Item>
            <Form.Item label="文件夹结构树" required>
              <div
                style={{
                  border: '1px solid var(--app-border, #e5e7eb)',
                  borderRadius: 10,
                  padding: '10px 12px',
                  background: 'var(--app-surface-subtle, #f8fafc)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 10
                }}
              >
                <span style={{ fontSize: 12.5, color: draft.customStructure ? 'var(--app-text, #1f2937)' : '#9ca3af' }}>
                  {draft.customStructure ? summarizeStructure(draft.customStructure) : '尚未编排，点击右侧按钮打开拖拽设计器'}
                </span>
                <Button
                  type={draft.customStructure ? 'default' : 'primary'}
                  icon={<EditOutlined />}
                  onClick={() => setTreeModalOpen(true)}
                >
                  {draft.customStructure ? '修改结构' : '编排目录结构'}
                </Button>
              </div>
            </Form.Item>
          </Form>
        )}
      </Modal>

      {draft && (
        <StoragePathModal
          open={treeModalOpen}
          hideTemplateBar
          root={downloadRoot}
          structure={draft.customStructure}
          template=""
          folders={[]}
          indicators={allIndicatorNames}
          workflows={workflows}
          indicatorWindows={{}}
          rootHint="全局目录模板"
          onCancel={() => setTreeModalOpen(false)}
          onSave={(nextStructure) => {
            setDraft((prev) => (prev ? { ...prev, customStructure: nextStructure } : prev))
            setTreeModalOpen(false)
          }}
        />
      )}
    </div>
  )
}
