import type { MaterialItem } from '../../api/settings'
import { addWorkflowReturnTo } from '../../features/navigation/workflowReturn'

export type MobileTemplateCategoryKey =
  | 'benchmark'
  | 'style'
  | 'rewrite'
  | 'title'
  | 'forbidden'
  | 'dictionary'

export type MobileTemplateCategory = {
  key: MobileTemplateCategoryKey
  label: string
  description: string
  countUnit: '条' | '个'
  mobileScope: string
}

export const MOBILE_TEMPLATE_CATEGORIES: readonly MobileTemplateCategory[] = [
  {
    key: 'benchmark',
    label: '选题对标库',
    description: '解析主页并维护选题库',
    countUnit: '个',
    mobileScope: '支持主页或作品分享智能解析',
  },
  {
    key: 'style',
    label: '文案风格模板',
    description: '解析视频并维护风格提示词',
    countUnit: '个',
    mobileScope: '手机支持单条视频智能解析',
  },
  {
    key: 'rewrite',
    label: '仿写模板',
    description: '约束仿写时的表达方式',
    countUnit: '个',
    mobileScope: '手机支持新建、编辑与删除',
  },
  {
    key: 'title',
    label: '标题话题模板',
    description: '维护标题生成提示词',
    countUnit: '个',
    mobileScope: '手机支持编辑当前系统模板',
  },
  {
    key: 'forbidden',
    label: '违禁词检测模板',
    description: '维护检测规则提示词',
    countUnit: '个',
    mobileScope: '手机支持编辑当前系统模板',
  },
  {
    key: 'dictionary',
    label: '违禁词库',
    description: '一行一个词，保存时自动去重',
    countUnit: '条',
    mobileScope: '手机支持整库校对与保存',
  },
] as const

export function getMobileTemplateCategory(
  value: string | null | undefined,
): MobileTemplateCategory | null {
  return MOBILE_TEMPLATE_CATEGORIES.find((category) => category.key === value) ?? null
}

export function buildMobileTemplateEditorPath(
  category: MobileTemplateCategoryKey,
  templateId?: string,
  returnTo?: string,
) {
  const base = `/settings/templates/${category}`
  const path = templateId ? `${base}/${encodeURIComponent(templateId)}` : base
  return returnTo ? addWorkflowReturnTo(path, returnTo) : path
}

export function normalizeBenchmarkTitle(value: string) {
  return value
    .replace(/(?:\s*#[^\s#]*)+\s*$/g, '')
    .replace(/\s+/g, ' ')
    .trim()
}

export function parseDictionaryWords(text: string) {
  const seen = new Set<string>()
  const words: string[] = []
  for (const raw of text.split(/\r?\n/)) {
    let cleaned = raw.trim()
    while (cleaned && '-*•·—'.includes(cleaned[0])) {
      cleaned = cleaned.slice(1).trim()
    }
    if (!cleaned || seen.has(cleaned)) continue
    seen.add(cleaned)
    words.push(cleaned)
  }
  return words
}

export type MobileMaterialStatus =
  | 'ready'
  | 'analyzing'
  | 'failed'
  | 'pending'
  | 'unknown'

export type MobileMaterialView = {
  id: string
  name: string
  description: string
  status: MobileMaterialStatus
  statusLabel: string
  duration: string
  resolution: string
  fileSize: string
  uploadedAt: string
  keywords: string[]
  textOcr: string
  qualityCheck: string
  analysisModel: string
  error: string
}

export function parseMaterialKeywords(value: string | undefined) {
  if (!value) return []
  try {
    const parsed: unknown = JSON.parse(value)
    if (Array.isArray(parsed)) {
      return parsed.map(String).map((item) => item.trim()).filter(Boolean)
    }
  } catch {
    // Legacy rows store a Chinese-comma separated string.
  }
  return value
    .split(/[、,，]/)
    .map((item) => item.trim())
    .filter(Boolean)
}

export function formatMaterialDuration(value: string | undefined) {
  const duration = String(value || '').trim()
  if (!duration || duration === '0s') return ''
  return /s$/i.test(duration) ? duration : `${duration}s`
}

export function formatMaterialDisplayName(value: string | undefined) {
  return String(value || '')
    .trim()
    .replace(/^[0-9a-f]{32}_/i, '')
}

export function presentMobileMaterial(material: MaterialItem): MobileMaterialView {
  const id = String(material.material_id || material.id || '').trim()
  const name = formatMaterialDisplayName(String(
    material.filename || material.file_name || material.title || '',
  ))
  const description = String(
    material.visual_description || material.description || '',
  ).trim()
  const rawAnalysisStatus = String(material.analysis_status || '').toLowerCase()
  const rawStatus = String(material.status || rawAnalysisStatus).toLowerCase()

  let status: MobileMaterialStatus = 'unknown'
  let statusLabel = '状态未知'
  if (
    rawAnalysisStatus === 'completed'
    || rawStatus.includes('成功')
    || rawStatus.includes('已识别')
    || rawStatus.includes('已完成')
    || rawStatus.includes('success')
    || rawStatus.includes('completed')
    || rawStatus.includes('ready')
  ) {
    status = 'ready'
    statusLabel = '已就绪'
  } else if (
    rawAnalysisStatus === 'analyzing'
    || rawStatus.includes('识别中')
    || rawStatus.includes('analyz')
    || rawStatus.includes('processing')
    || rawStatus.includes('running')
  ) {
    status = 'analyzing'
    statusLabel = '识别中'
  } else if (
    rawAnalysisStatus === 'failed'
    || rawStatus.includes('失败')
    || rawStatus.includes('fail')
    || rawStatus.includes('error')
  ) {
    status = 'failed'
    statusLabel = '解析失败'
  } else if (
    rawAnalysisStatus === 'pending'
    || rawStatus.includes('pending')
    || rawStatus.includes('待')
  ) {
    status = 'pending'
    statusLabel = '待解析'
  }

  return {
    id,
    name: name || '未命名素材',
    description,
    status,
    statusLabel,
    duration: formatMaterialDuration(material.duration),
    resolution: String(material.resolution || '').trim(),
    fileSize: String(material.file_size || '').trim(),
    uploadedAt: material.uploaded_at
      ? String(material.uploaded_at).replace('T', ' ').slice(0, 19)
      : '',
    keywords: parseMaterialKeywords(material.keywords),
    textOcr: material.text_ocr && material.text_ocr !== 'null'
      ? String(material.text_ocr).trim()
      : '',
    qualityCheck: String(material.quality_check || '').trim(),
    analysisModel: String(material.analysis_model || '').trim(),
    error: String(
      material.analysis_error || material.analysis_last_error || '',
    ).trim(),
  }
}

export function findMaterialById(materials: MaterialItem[], materialId: string) {
  return materials.find((material) => {
    const id = String(material.material_id || material.id || '').trim()
    return id === materialId
  }) ?? null
}

export function buildMobileMaterialDetailPath(
  libraryName: string,
  materialId: string,
) {
  const query = new URLSearchParams({ library: libraryName })
  return `/settings/materials/${encodeURIComponent(materialId)}?${query.toString()}`
}
