import type { CoverTemplate } from '../../api/coverTemplate'
import type { UploadProgressInfo } from '../../api/client'
import {
  toUploadProcessingProgress,
  toUploadProgressView,
  type UploadProgressView,
} from '../feedback/UploadProgress'

export type CoverTemplateImageUploadResult = {
  success: boolean
  message: string
  path: string
}

type PersistCoverTemplateThenUploadImageOptions = {
  template: CoverTemplate
  alreadyPersisted: boolean
  createTemplate: (template: CoverTemplate) => Promise<CoverTemplate>
  updateTemplate: (template: CoverTemplate) => Promise<CoverTemplate>
  uploadImage: (templateId: string) => Promise<CoverTemplateImageUploadResult>
  onPersisted?: (template: CoverTemplate, created: boolean) => void | Promise<void>
}

export function toCoverTemplateUploadProgress(
  progress: UploadProgressInfo,
): UploadProgressView {
  const current = toUploadProgressView(progress)
  return progress.percent >= 1
    ? toUploadProcessingProgress(current)
    : current
}

export async function persistCoverTemplateThenUploadImage({
  template,
  alreadyPersisted,
  createTemplate,
  updateTemplate,
  uploadImage,
  onPersisted,
}: PersistCoverTemplateThenUploadImageOptions) {
  const persistedTemplate = alreadyPersisted
    ? await updateTemplate(template)
    : await createTemplate(template)
  await onPersisted?.(persistedTemplate, !alreadyPersisted)
  const upload = await uploadImage(persistedTemplate.id)
  return {
    template: persistedTemplate,
    created: !alreadyPersisted,
    upload,
  }
}
