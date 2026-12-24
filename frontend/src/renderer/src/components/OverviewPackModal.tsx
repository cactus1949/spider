import { useEffect, useMemo, useState } from 'react'
import { Alert, Button, Checkbox, Empty, Modal, Segmented, Select, Space, Spin, Tag, Tooltip } from 'antd'
import {
  DownOutlined,
  DownloadOutlined,
  EditOutlined,
  FileExcelOutlined,
  FilePdfOutlined,
  FileTextOutlined,
  FolderOpenOutlined,
  FolderOutlined,
  RightOutlined
} from '@ant-design/icons'
import dayjs from 'dayjs'
import {
  api,
  type DirectoryTemplate,
  type OverviewPackItemPayload,
  type OverviewPackLayout,
  type OverviewPackPreviewNode,
  type OverviewPackPreviewResult,
  type WorkflowInfo
} from '../services/api'
import StoragePathModal from './StoragePathModal'

const TEMPLATE_STORAGE_KEY = 'spider_overview_pack_template_id'
const CUSTOM_STRUCT_STORAGE_KEY = 'spider_overview_pack_custom_structure'

const FALLBACK_TEMPLATES: DirectoryTemplate[] = [
  {
    id: 'builtin_original',
    name: '原存储目录结构',
    description: '保持本机归档层级：公有数据/市场信息/202612/文件',
    builtin: true,
    layout: 'original',
    customStructure: ''
  },
  {
    id: 'builtin_station_indicator',
    name: '按归属 / 指标分目录',
    description: '公有数据/运行日报/文件 · 场站一/日前交易结果/文件',
    builtin: true,
    layout: 'station_indicator',
    customStructure: ''
  },
  {
    id: 'builtin_station_indicator_month',
    name: '按归属 / 指标 / 月份分目录',
    description: '场站一/日前交易结果/202612/文件',
    builtin: true,
    layout: 'station_indicator_month',
    customStructure: ''
  },
  {
    id: 'builtin_station_date',
    name: '按归属 / 日期分目录',
    description: '公有数据/2026-12-22/文件 · 场站一/2026-12-22/文件',
    builtin: true,
    layout: 'station_date',
    customStructure: ''
  },
  {
    id: 'builtin_date_station',
    name: '按日期 / 归属分目录',
    description: '2026-12-22/公有数据/文件 · 2026-12-22/场站一/文件',
    builtin: true,
    layout: 'date_station',
    customStructure: ''
  },
  {
    id: 'builtin_indicator_station',
    name: '按指标 / 归属分目录',
    description: '日前交易结果/场站一/文件 · 日前交易结果/场站二/文件',
    builtin: true,
    layout: 'indicator_station',
    customStructure: ''
  },
  {
    id: 'builtin_flat',
    name: '全部平铺在同一目录',
    description: '不建子文件夹，所有选中文件直接放在一层目录内',
    builtin: true,
    layout: 'flat',
    customStructure: ''
  }
]

const ADHOC_CUSTOM_ID = '__adhoc_custom__'

function loadSavedTemplateId(): string {
  try {
    return localStorage.getItem(TEMPLATE_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function loadSavedCustomStructure(): string {
  try {
    return localStorage.getItem(CUSTOM_STRUCT_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function formatBytes(size?: number): string {
  if (!size || size <= 0) return ''
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function collectAllDirPaths(nodes: OverviewPackPreviewNode[]): string[] {
  const out: string[] = []
  const walk = (list: OverviewPackPreviewNode[]): void => {
    for (const node of list) {
      if (node.kind === 'dir') {
        out.push(node.path)
        if (node.children?.length) walk(node.children)
      }
    }
  }
  walk(nodes)
  return out
}

function fileIcon(name: string): JSX.Element {
  const low = name.toLowerCase()
  if (low.endsWith('.xlsx') || low.endsWith('.xls') || low.endsWith('.csv')) {
    return <FileExcelOutlined style={{ color: '#16a34a', flexShrink: 0 }} />
  }
  if (low.endsWith('.pdf')) {
    return <FilePdfOutlined style={{ color: '#dc2626', flexShrink: 0 }} />
  }
  return <FileTextOutlined style={{ color: '#64748b', flexShrink: 0 }} />
}

export interface OverviewPackModalProps {
  open: boolean
  initialMode: 'zip' | 'folder'
  items: OverviewPackItemPayload[]
  selectedCellCount: number
  missingCellCount: number
  hasPrivate: boolean
  privateStationCount: number
  applyAllStations: boolean
  onApplyAllStationsChange: (checked: boolean) => void
  downloadRoot: string
  packing: boolean
  onCancel: () => void
  onConfirm: (opts: {
    mode: 'zip' | 'folder'
    layout: OverviewPackLayout
    customStructure: string
  }) => void
}

export default function OverviewPackModal({
  open,
  initialMode,
  items,
  selectedCellCount,
  missingCellCount,
  hasPrivate,
  privateStationCount,
  applyAllStations,
  onApplyAllStationsChange,
  downloadRoot,
  packing,
  onCancel,
  onConfirm
}: OverviewPackModalProps): JSX.Element {
  const [mode, setMode] = useState<'zip' | 'folder'>(initialMode)
  const [templates, setTemplates] = useState<DirectoryTemplate[]>(FALLBACK_TEMPLATES)
  const [selectedTemplateId, setSelectedTemplateId] = useState<string>(loadSavedTemplateId() || 'builtin_original')
  const [customStructure, setCustomStructure] = useState<string>(loadSavedCustomStructure)
  const [structureEditorOpen, setStructureEditorOpen] = useState(false)
  const [workflows, setWorkflows] = useState<WorkflowInfo[]>([])
  const [preview, setPreview] = useState<OverviewPackPreviewResult | null>(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const [expandedDirs, setExpandedDirs] = useState<Set<string>>(new Set())

  useEffect(() => {
    if (open) setMode(initialMode)
  }, [open, initialMode])

  useEffect(() => {
    if (!open) return
    let cancelled = false
    void api.listDirectoryTemplates().then((res) => {
      if (cancelled) return
      const list = res.templates?.length ? res.templates : FALLBACK_TEMPLATES
      setTemplates(list)
      setSelectedTemplateId((prev) => {
        if (prev === ADHOC_CUSTOM_ID) return prev
        if (prev && list.some((t) => t.id === prev)) return prev
        return res.defaultId && list.some((t) => t.id === res.defaultId)
          ? res.defaultId
          : list[0].id
      })
    }).catch(() => {})
    return () => { cancelled = true }
  }, [open])

  const activeTemplate = useMemo(
    () => templates.find((t) => t.id === selectedTemplateId) || null,
    [templates, selectedTemplateId]
  )

  const layout: OverviewPackLayout =
    selectedTemplateId === ADHOC_CUSTOM_ID
      ? 'custom_structure'
      : (activeTemplate?.layout || 'original')

  const selectedIndicators = useMemo(() => {
    const seen = new Set<string>()
    const out: string[] = []
    for (const it of items) {
      const k = (it.indicator_id || it.indicator || '').trim()
      if (k && !seen.has(k)) {
        seen.add(k)
        out.push(k)
      }
    }
    return out
  }, [items])

  // 默认生成一份清晰的起始自定义结构（仅在用户尚未保存自定义结构且选了临时自定义模式时）
  const defaultCustomStructure = useMemo(() => {
    if (selectedIndicators.length === 0) return ''
    const lines = ['- {YYYYMM}']
    for (const ind of selectedIndicators) {
      lines.push(`  - ${ind.replace(/[/\\[\]]/g, '-')}`)
      lines.push(`    - [${ind}]`)
    }
    return lines.join('\n')
  }, [selectedIndicators])

  const effectiveCustomStructure =
    selectedTemplateId === ADHOC_CUSTOM_ID
      ? (customStructure.trim() || defaultCustomStructure)
      : (activeTemplate?.customStructure || '').trim()

  useEffect(() => {
    if (!open || !structureEditorOpen || workflows.length > 0) return
    void api.listWorkflows().then(setWorkflows).catch(() => {})
  }, [open, structureEditorOpen, workflows.length])

  useEffect(() => {
    if (!open) return
    if (items.length === 0) {
      setPreview({
        ok: true,
        error: '',
        layout,
        total_files: 0,
        total_size: 0,
        missing_count: missingCellCount,
        tree: [],
        sample_paths: []
      })
      return
    }
    let cancelled = false
    setPreviewLoading(true)
    void api
      .previewOverviewPack({
        items,
        layout,
        custom_structure: layout === 'custom_structure' ? effectiveCustomStructure : ''
      })
      .then((res) => {
        if (cancelled) return
        setPreview(res)
        const dirs = collectAllDirPaths(res.tree || [])
        // 默认展开前 24 个目录，结构一目了然又不刷屏
        setExpandedDirs(new Set(dirs.slice(0, 24)))
      })
      .catch((err) => {
        if (cancelled) return
        setPreview({
          ok: false,
          error: err instanceof Error ? err.message : '目录预览生成失败',
          layout,
          total_files: 0,
          total_size: 0,
          missing_count: missingCellCount,
          tree: [],
          sample_paths: []
        })
      })
      .finally(() => {
        if (!cancelled) setPreviewLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [open, items, layout, effectiveCustomStructure, missingCellCount])

  const handleTemplateChange = (nextId: string): void => {
    setSelectedTemplateId(nextId)
    try {
      localStorage.setItem(TEMPLATE_STORAGE_KEY, nextId)
    } catch { /* ignore */ }
    if (nextId === ADHOC_CUSTOM_ID && !customStructure.trim() && defaultCustomStructure) {
      setCustomStructure(defaultCustomStructure)
    }
  }

  const allDirs = useMemo(() => collectAllDirPaths(preview?.tree || []), [preview])

  const toggleDir = (dirPath: string): void => {
    setExpandedDirs((prev) => {
      const next = new Set(prev)
      if (next.has(dirPath)) next.delete(dirPath)
      else next.add(dirPath)
      return next
    })
  }

  const rootLabel = useMemo(() => {
    const base = `电力数据取数包_${dayjs().format('YYYYMMDD_HHmm')}`
    return mode === 'zip' ? `${base}.zip` : `${base}/`
  }, [mode, open])

  const renderTreeNodes = (nodes: OverviewPackPreviewNode[], depth = 0): JSX.Element[] => {
    const MAX_FILES_PER_DIR = 12
    const dirs = nodes.filter((n) => n.kind === 'dir')
    const files = nodes.filter((n) => n.kind === 'file')
    const out: JSX.Element[] = []

    for (const d of dirs) {
      const isExpanded = expandedDirs.has(d.path)
      out.push(
        <div key={`dir:${d.path}`}>
          <button
            type="button"
            className="overview-pack-tree-row is-dir"
            style={{ paddingLeft: 10 + depth * 18 }}
            onClick={() => toggleDir(d.path)}
          >
            <span className="overview-pack-tree-arrow">
              {isExpanded ? <DownOutlined /> : <RightOutlined />}
            </span>
            {isExpanded ? (
              <FolderOpenOutlined style={{ color: '#d97706', flexShrink: 0 }} />
            ) : (
              <FolderOutlined style={{ color: '#d97706', flexShrink: 0 }} />
            )}
            <span className="overview-pack-tree-name">{d.name}</span>
            <span className="overview-pack-tree-badge">{d.file_count ?? 0} 文件</span>
          </button>
          {isExpanded && d.children && renderTreeNodes(d.children, depth + 1)}
        </div>
      )
    }

    const visibleFiles = files.slice(0, MAX_FILES_PER_DIR)
    for (const f of visibleFiles) {
      out.push(
        <div
          key={`file:${f.path}`}
          className="overview-pack-tree-row is-file"
          style={{ paddingLeft: 26 + depth * 18 }}
          title={f.path}
        >
          {fileIcon(f.name)}
          <span className="overview-pack-tree-name">{f.name}</span>
          {f.size ? <span className="overview-pack-tree-size">{formatBytes(f.size)}</span> : null}
        </div>
      )
    }
    if (files.length > MAX_FILES_PER_DIR) {
      out.push(
        <div
          key={`more:${depth}:${files[0]?.path || 'x'}`}
          className="overview-pack-tree-more"
          style={{ paddingLeft: 26 + depth * 18 }}
        >
          … 其余 {files.length - MAX_FILES_PER_DIR} 个文件（导出时全部包含）
        </div>
      )
    }
    return out
  }

  const canExport = Boolean(preview?.ok && (preview?.total_files || 0) > 0 && !previewLoading)

  return (
    <>
      <Modal
        open={open}
        title={
          <Space size={8}>
            <span>打包导出数据</span>
            <Tag color="blue" style={{ margin: 0, fontWeight: 500 }}>
              已选 {selectedCellCount} 格
            </Tag>
            {preview?.ok && (
              <Tag color="green" style={{ margin: 0, fontWeight: 500 }}>
                共 {preview.total_files} 份文件
                {preview.total_size > 0 ? ` · ${formatBytes(preview.total_size)}` : ''}
              </Tag>
            )}
          </Space>
        }
        width={680}
        destroyOnClose={false}
        onCancel={onCancel}
        footer={[
          <Button key="cancel" onClick={onCancel} disabled={packing}>
            取消
          </Button>,
          <Button
            key="export"
            type="primary"
            icon={mode === 'zip' ? <DownloadOutlined /> : <FolderOpenOutlined />}
            loading={packing}
            disabled={!canExport}
            onClick={() =>
              onConfirm({
                mode,
                layout,
                customStructure: layout === 'custom_structure' ? effectiveCustomStructure : ''
              })
            }
          >
            {mode === 'zip'
              ? `选择位置并打包 ZIP（${preview?.total_files ?? 0} 份）`
              : `选择位置并导出文件夹（${preview?.total_files ?? 0} 份）`}
          </Button>
        ]}
      >
        <div className="overview-pack-modal-body">
          {/* 第一行：导出形式 + 目录结构下拉 */}
          <div className="overview-pack-controls">
            <div className="overview-pack-field">
              <div className="overview-pack-label">导出形式</div>
              <Segmented
                value={mode}
                onChange={(v) => setMode(v as 'zip' | 'folder')}
                options={[
                  { label: 'ZIP 压缩包', value: 'zip' },
                  { label: '导出文件夹', value: 'folder' }
                ]}
              />
            </div>

            <div className="overview-pack-field is-grow">
              <div className="overview-pack-label">导出目录结构（来自全局目录模板库）</div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <Select<string>
                  style={{ flex: 1, minWidth: 220 }}
                  value={selectedTemplateId}
                  onChange={handleTemplateChange}
                  optionLabelProp="label"
                  options={[
                    ...templates.map((tpl) => ({
                      value: tpl.id,
                      label: tpl.builtin ? tpl.name : `${tpl.name}（自定义模板）`,
                      desc: tpl.description || (tpl.builtin ? '' : '自定义拖拽目录树模板')
                    })),
                    {
                      value: ADHOC_CUSTOM_ID,
                      label: '临时自定义编排树',
                      desc: '现场拖拽调整文件夹层级，支持另存为全局模板'
                    }
                  ]}
                  optionRender={(opt) => (
                    <div style={{ padding: '2px 0' }}>
                      <div style={{ fontWeight: 500, fontSize: 13 }}>{opt.data.label}</div>
                      {opt.data.desc && (
                        <div style={{ fontSize: 11.5, color: '#6b7280', marginTop: 1 }}>{opt.data.desc}</div>
                      )}
                    </div>
                  )}
                />
                {selectedTemplateId === ADHOC_CUSTOM_ID && (
                  <Tooltip title="打开可视化拖拽目录编排器自定义层级">
                    <Button
                      icon={<EditOutlined />}
                      onClick={() => setStructureEditorOpen(true)}
                    >
                      编排结构
                    </Button>
                  </Tooltip>
                )}
              </div>
            </div>
          </div>

          {hasPrivate && privateStationCount > 1 && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <Checkbox
                checked={applyAllStations}
                onChange={(e) => onApplyAllStationsChange(e.target.checked)}
              >
                <span style={{ fontSize: 12.5 }}>
                  同步导出全部 {privateStationCount} 个场站相同日期区间
                </span>
              </Checkbox>
            </div>
          )}

          {missingCellCount > 0 && (
            <Alert
              type="warning"
              showIcon
              banner
              style={{ borderRadius: 8, fontSize: 12.5 }}
              message={`选中的格子里有 ${missingCellCount} 个本地暂无文件，导出时将自动跳过`}
            />
          )}

          {preview && !preview.ok && preview.error && (
            <Alert
              type="error"
              showIcon
              style={{ borderRadius: 8 }}
              message="目录结构配置有误"
              description={preview.error}
              action={
                layout === 'custom_structure' ? (
                  <Button size="small" onClick={() => setStructureEditorOpen(true)}>
                    去修改
                  </Button>
                ) : undefined
              }
            />
          )}

          {/* 实时目录结构预览框 */}
          <div className="overview-pack-preview-box">
            <div className="overview-pack-preview-head">
              <Space size={6}>
                <FolderOpenOutlined style={{ color: '#1f5fff' }} />
                <strong style={{ fontSize: 12.5 }}>{rootLabel}</strong>
                <span style={{ fontSize: 11.5, color: '#6b7280' }}>
                  实时预览（与导出结果一致）
                </span>
              </Space>
              {allDirs.length > 0 && (
                <Space size={4}>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: '0 4px', fontSize: 12 }}
                    onClick={() => setExpandedDirs(new Set(allDirs))}
                  >
                    全部展开
                  </Button>
                  <Button
                    type="link"
                    size="small"
                    style={{ padding: '0 4px', fontSize: 12 }}
                    onClick={() => setExpandedDirs(new Set())}
                  >
                    全部折叠
                  </Button>
                </Space>
              )}
            </div>
            <div className="overview-pack-preview-tree">
              {previewLoading ? (
                <div style={{ padding: '32px 0', textAlign: 'center' }}>
                  <Spin size="small" tip="正在生成目录结构预览…" />
                </div>
              ) : !preview || preview.total_files === 0 ? (
                <Empty
                  image={Empty.PRESENTED_IMAGE_SIMPLE}
                  description="当前所选格子里暂无可导出的本地文件"
                  style={{ margin: '18px 0' }}
                />
              ) : (
                renderTreeNodes(preview.tree)
              )}
            </div>
          </div>
        </div>
      </Modal>

      <StoragePathModal
        open={structureEditorOpen}
        root={downloadRoot || '导出根目录'}
        rootHint="仅用于本次及后续总览打包导出，不影响采集落盘目录"
        structure={effectiveCustomStructure}
        template=""
        folders={[]}
        indicators={selectedIndicators}
        workflows={workflows}
        indicatorWindows={{}}
        onCancel={() => setStructureEditorOpen(false)}
        onSave={(nextStruct) => {
          setCustomStructure(nextStruct)
          try {
            localStorage.setItem(CUSTOM_STRUCT_STORAGE_KEY, nextStruct)
          } catch { /* ignore */ }
          setStructureEditorOpen(false)
        }}
      />
    </>
  )
}
