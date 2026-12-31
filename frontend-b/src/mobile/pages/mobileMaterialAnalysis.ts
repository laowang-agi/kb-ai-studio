import type { MaterialItem } from '../../api/settings'
import type { MobileMaterialStatus } from './mobileSettingsPresentation'

export type MobileMaterialAnalysisState =
  | 'no_result'
  | 'processing'
  | 'completed'
  | 'failed'

export type MobileMaterialAnalysisPresentation = {
  state: MobileMaterialAnalysisState
  displayStatus: MobileMaterialStatus
  statusLabel: string
  actionLabel: string
  actionDisabled: boolean
}

export function presentMobileMaterialAnalysis({
  status,
  taskActive = false,
  submitting = false,
}: {
  status: MobileMaterialStatus
  taskActive?: boolean
  submitting?: boolean
}): MobileMaterialAnalysisPresentation {
  if (taskActive || submitting || status === 'analyzing') {
    return {
      state: 'processing',
      displayStatus: 'analyzing',
      statusLabel: submitting && !taskActive ? '正在提交' : '识别中',
      actionLabel: submitting && !taskActive ? '正在提交' : '后台解析中',
      actionDisabled: true,
    }
  }

  if (status === 'ready') {
    return {
      state: 'completed',
      displayStatus: 'ready',
      statusLabel: '已就绪',
      actionLabel: '重新解析',
      actionDisabled: false,
    }
  }

  if (status === 'failed') {
    return {
      state: 'failed',
      displayStatus: 'failed',
      statusLabel: '解析失败',
      actionLabel: '重新解析',
      actionDisabled: false,
    }
  }

  return {
    state: 'no_result',
    displayStatus: 'pending',
    statusLabel: '待解析',
    actionLabel: '开始解析',
    actionDisabled: false,
  }
}

export function getUploadedMaterialId(material?: MaterialItem | null) {
  return String(material?.material_id || material?.id || '').trim()
}

export type MobileMaterialRecoveryTarget = {
  libraryName: string
  materialId: string
}

export function buildMaterialRecoveryDraftId(
  libraryName: string,
  materialId: string,
) {
  return JSON.stringify([libraryName.trim(), materialId.trim()])
}

export function parseMaterialRecoveryDraftId(
  value: string | null | undefined,
): MobileMaterialRecoveryTarget | null {
  const raw = String(value || '').trim()
  if (!raw) return null

  try {
    const parsed: unknown = JSON.parse(raw)
    if (
      Array.isArray(parsed)
      && parsed.length === 2
      && parsed.every((item) => typeof item === 'string' && item.trim())
    ) {
      return {
        libraryName: parsed[0].trim(),
        materialId: parsed[1].trim(),
      }
    }
  } catch {
    // Older mobile builds stored the target as "library::material".
  }

  const separator = raw.indexOf('::')
  if (separator <= 0 || separator >= raw.length - 2) return null
  const libraryName = raw.slice(0, separator).trim()
  const materialId = raw.slice(separator + 2).trim()
  return libraryName && materialId ? { libraryName, materialId } : null
}

export function visibleTaskProgressPercent(
  progress: number | null | undefined,
  progressVisible: boolean | null | undefined,
) {
  if (!progressVisible || !Number.isFinite(progress)) return null
  return Math.round(Math.max(0, Math.min(1, Number(progress))) * 100)
}
