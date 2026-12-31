import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type ReactNode,
} from 'react'
import { createPortal } from 'react-dom'
import {
  AlertCircle,
  ArrowRight,
  Check,
  CheckCircle2,
  CircleAlert,
  Clock3,
  FileVideo2,
  Images,
  Info,
  Play,
  Plus,
  RotateCcw,
  Upload,
  UserRound,
  Video,
  X,
} from 'lucide-react'
import { Link, useSearchParams } from 'react-router-dom'

import {
  commitDigitalHumans,
  discardPreparedDigitalHumans,
  prepareDigitalHumans,
  resolvePreparedDigitalHumanThumbnailUrl,
  type PreparedDigitalHumanItem,
} from '../../api/digitalHuman'
import {
  ApiResponseError,
  SENSITIVE_CONSENT_ACCEPTED_EVENT,
  getApiUserId,
} from '../../api/client'
import type { TaskResult } from '../../api/tasks'
import {
  commitVideoGroup,
  prepareVideoGroup,
  resolveVideoGroupThumbnailUrl,
  type VideoGroupVideo,
} from '../../api/videoGroup'
import BusyOverlay from '../../features/feedback/BusyOverlay'
import ConfirmDialogB from '../../features/feedback/ConfirmDialogB'
import { useToast } from '../../features/feedback/ToastContext'
import {
  createInitialUploadProgress,
  formatUploadBytes,
  toUploadProcessingProgress,
  toUploadProgressView,
  UploadProgressModal,
  type UploadProgressView,
} from '../../features/feedback/UploadProgress'
import {
  MOBILE_RECOVERY_CONTEXT_VERSION,
  clearFeature,
  read,
  write,
  type MobileRecoveryFeature,
  type MobileRecoveryPhase,
} from '../../features/tasks/mobileRecoveryContext'
import {
  formatTaskPollErrorDetail,
  useTaskPolling,
} from '../../features/tasks/useTaskPolling'
import { sanitizeLegalReturnTo } from '../../features/auth/legalReturnTo'
import {
  IOS_COMPATIBILITY_COPY_WARNING,
  isLikelyIosCompatibilityCopy,
} from '../../features/media/iosCompatibilityCopy'
import {
  cameraPresentation,
  classifyAvatarVideoOrientation,
  classifyAvatarTaskStatus,
  defaultVideoGroupName,
  evaluateAvatarVideoDirections,
  normalizeAvatarUploadMode,
  validateAvatarFiles,
  type AvatarDirectionCheck,
  type AvatarUploadMode,
  type AvatarVideoMetadataStatus,
} from './mobileAvatarOnboardingModel'

type FlowStage =
  | 'select'
  | 'processing'
  | 'review'
  | 'committing'
  | 'completed'
  | 'interrupted'
  | 'failed'
  | 'expired'
  | 'commit_unknown'

type PreparedSingleDraft = PreparedDigitalHumanItem & {
  name: string
}

type PreparedMultiDraft = {
  tempGroupId: string
  groupName: string
  videos: VideoGroupVideo[]
}

type SinglePrepareResult = {
  success: boolean
  message: string
  items: PreparedDigitalHumanItem[]
}

type MultiPrepareResult = {
  success: boolean
  message: string
  temp_group_id: string
  videos: VideoGroupVideo[]
}

type ConfirmIntent = { kind: 'discard' }

type LocalVideoPreview = {
  file: File
  key: string
  url: string
  width: number | null
  height: number | null
  duration: number | null
  status: AvatarVideoMetadataStatus
}

type InterruptedUploadInfo = {
  fileName: string
  loaded: number
  total: number
  percent: number
}

const modeDetails: Record<AvatarUploadMode, {
  title: string
  recoveryFeature: MobileRecoveryFeature
}> = {
  single: {
    title: '添加单镜头分身',
    recoveryFeature: 'avatar_single',
  },
  multi: {
    title: '添加多镜头分身',
    recoveryFeature: 'avatar_multi',
  },
}

export default function MobileAvatarOnboarding({ userId: userIdProp = '' }: { userId?: string }) {
  const [searchParams] = useSearchParams()
  const mode = normalizeAvatarUploadMode(searchParams.get('mode'))
  const returnTo = sanitizeLegalReturnTo(searchParams.get('returnTo'), '/avatars')
  const details = modeDetails[mode]
  const storedUserId = useMemo(() => getApiUserId(), [])
  const userId = userIdProp.trim() || storedUserId
  const toast = useToast()
  const recoveryOriginRef = useRef(false)
  const locallyStartedTaskIdsRef = useRef(new Set<string>())
  const uploadProgressRef = useRef<UploadProgressView | null>(null)

  const [stage, setStage] = useState<FlowStage>('select')
  const [selectedFiles, setSelectedFiles] = useState<File[]>([])
  const [videoPreviews, setVideoPreviews] = useState<LocalVideoPreview[]>([])
  const [selectionError, setSelectionError] = useState('')
  const [operationError, setOperationError] = useState('')
  const [pollWarning, setPollWarning] = useState('')
  const [uploadOpen, setUploadOpen] = useState(false)
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null)
  const [taskId, setTaskId] = useState('')
  const [taskSnapshot, setTaskSnapshot] = useState<TaskResult<unknown> | null>(null)
  const [restoring, setRestoring] = useState(false)
  const [recoveredReady, setRecoveredReady] = useState(false)
  const [interruptedInfo, setInterruptedInfo] = useState<InterruptedUploadInfo | null>(null)
  const [singleDraft, setSingleDraft] = useState<PreparedSingleDraft[]>([])
  const [multiDraft, setMultiDraft] = useState<PreparedMultiDraft | null>(null)
  const [completedCount, setCompletedCount] = useState(0)
  const [confirmIntent, setConfirmIntent] = useState<ConfirmIntent | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)

  useEffect(() => {
    const handleSensitiveConsentAccepted = () => {
      setOperationError((current) => (
        current.includes('声音与肖像信息单独同意')
          ? '单独同意已保存，请重新点击上传；文件将从 0 开始传输。'
          : current
      ))
    }
    window.addEventListener(SENSITIVE_CONSENT_ACCEPTED_EVENT, handleSensitiveConsentAccepted)
    return () => {
      window.removeEventListener(SENSITIVE_CONSENT_ACCEPTED_EVENT, handleSensitiveConsentAccepted)
    }
  }, [])

  useEffect(() => {
    resetLocalState()
    recoveryOriginRef.current = false
    if (!userId) return

    const context = read(userId, details.recoveryFeature)
    if (!context) return

    if (context.phase === 'committing') {
      setStage('commit_unknown')
      return
    }
    if (!context.task_id) {
      setStage(context.phase === 'processing' ? 'interrupted' : 'expired')
      return
    }

    recoveryOriginRef.current = true
    setRestoring(true)
    setTaskId(context.task_id)
    setStage('processing')
  // The mode is the flow boundary. Local state must not reset on every query mutation.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [details.recoveryFeature, userId])

  useEffect(() => {
    const next = selectedFiles.map((file) => ({
      file,
      key: fileIdentity(file),
      url: URL.createObjectURL(file),
      width: null,
      height: null,
      duration: null,
      status: 'loading' as const,
    }))
    setVideoPreviews(next)
    return () => {
      next.forEach((item) => URL.revokeObjectURL(item.url))
    }
  }, [selectedFiles])

  useTaskPolling<SinglePrepareResult | MultiPrepareResult>({
    taskId,
    intervalMs: 1500,
    onTask: (task) => {
      setTaskSnapshot(task as TaskResult<unknown>)
      setPollWarning('')
      const taskStage = classifyAvatarTaskStatus(task.status)
      if (taskStage === 'processing') return

      setTaskId('')
      setRestoring(false)
      if (taskStage === 'failed') {
        setOperationError(task.error || (
          mode === 'multi' ? '多机位视频解析失败，请重新选择后上传。' : '视频解析失败，请重新选择后上传。'
        ))
        setStage('failed')
        return
      }

      if (mode === 'single') {
        const result = task.result as SinglePrepareResult | null | undefined
        const items = Array.isArray(result?.items) ? result.items : []
        if (!items.length) {
          setOperationError('服务器没有返回可确认的数字分身草稿，请重新上传。')
          setStage('failed')
          return
        }
        const draft = items.map((item) => ({
          ...item,
          name: String(item.suggested_name || item.original_name || '').trim(),
        }))
        setSingleDraft(draft)
        persistRecovery('ready_to_confirm', task.task_id, draft[0]?.temp_id)
      } else {
        const result = task.result as MultiPrepareResult | null | undefined
        const videos = Array.isArray(result?.videos) ? result.videos : []
        const tempGroupId = String(result?.temp_group_id || '').trim()
        if (!tempGroupId || videos.length < 2) {
          setOperationError('服务器没有返回完整的多机位草稿，请重新上传。')
          setStage('failed')
          return
        }
        setMultiDraft({
          tempGroupId,
          groupName: defaultVideoGroupName(),
          videos,
        })
        persistRecovery('ready_to_confirm', task.task_id, tempGroupId)
      }
      setRecoveredReady(
        recoveryOriginRef.current && !locallyStartedTaskIdsRef.current.has(task.task_id),
      )
      setStage('review')
    },
    onPollError: (error) => {
      if (error instanceof ApiResponseError && error.status === 404) {
        setTaskId('')
        setRestoring(false)
        setOperationError('服务器已找不到这条临时任务，请重新上传视频。')
        setStage('expired')
        if (userId) clearFeature(userId, details.recoveryFeature)
      }
    },
    onNoticeablePollError: (error) => {
      const message = `任务状态暂时无法刷新，仍会继续重试${formatTaskPollErrorDetail(error)}`
      setPollWarning(message)
      toast.showInfo('网络波动，正在继续恢复后台解析任务。')
    },
  })

  function resetLocalState() {
    setStage('select')
    setSelectedFiles([])
    setSelectionError('')
    setOperationError('')
    setPollWarning('')
    setUploadOpen(false)
    setUploadProgress(null)
    setTaskId('')
    setTaskSnapshot(null)
    setRestoring(false)
    setRecoveredReady(false)
    setInterruptedInfo(null)
    uploadProgressRef.current = null
    setSingleDraft([])
    setMultiDraft(null)
    setCompletedCount(0)
    setConfirmIntent(null)
    setConfirmBusy(false)
  }

  function persistRecovery(
    phase: MobileRecoveryPhase,
    nextTaskId?: string,
    draftId?: string,
  ) {
    if (!userId) return
    const context = {
      version: MOBILE_RECOVERY_CONTEXT_VERSION,
      user_id: userId,
      feature: details.recoveryFeature,
      phase,
      updated_at: new Date().toISOString(),
      ...(nextTaskId ? { task_id: nextTaskId } : {}),
      ...(draftId ? { draft_id: draftId } : {}),
      step_key: mode === 'single' ? 'avatar-single-upload' : 'avatar-multi-upload',
    }
    write(context)
  }

  function handleFileSelection(event: ChangeEvent<HTMLInputElement>) {
    const files = Array.from(event.currentTarget.files ?? [])
    event.currentTarget.value = ''
    setSelectedFiles((current) => {
      const seen = new Set(current.map(fileIdentity))
      const next = [...current]
      files.forEach((file) => {
        const key = fileIdentity(file)
        if (!seen.has(key)) {
          seen.add(key)
          next.push(file)
        }
      })
      setSelectionError(validateAvatarFiles(mode, next) || '')
      return next
    })
    setOperationError('')
    if (stage !== 'select') setStage('select')
  }

  function updateVideoMetadata(
    key: string,
    patch: Pick<LocalVideoPreview, 'width' | 'height' | 'duration' | 'status'>,
  ) {
    setVideoPreviews((current) => current.map((item) => (
      item.key === key ? { ...item, ...patch } : item
    )))
  }

  function removeSelectedFile(index: number) {
    setSelectedFiles((current) => {
      const next = current.filter((_, itemIndex) => itemIndex !== index)
      setSelectionError(validateAvatarFiles(mode, next) || '')
      return next
    })
    setOperationError('')
  }

  async function startUpload() {
    const validation = validateAvatarFiles(mode, selectedFiles)
    if (validation) {
      setSelectionError(validation)
      return
    }
    const direction = evaluateAvatarVideoDirections(mode, videoPreviews)
    if (direction.status !== 'valid') {
      if (direction.status === 'invalid') setSelectionError(direction.message)
      return
    }

    setSelectionError('')
    setOperationError('')
    setPollWarning('')
    setTaskSnapshot(null)
    const initialProgress = createInitialUploadProgress(selectedFiles)
    uploadProgressRef.current = initialProgress
    setUploadProgress(initialProgress)
    setUploadOpen(true)
    // A processing pointer without a task id is deliberately the interrupted-upload marker.
    // Files are never persisted, so refresh during browser transfer must restart from zero.
    persistRecovery('processing')

    try {
      const task = mode === 'single'
        ? await prepareDigitalHumans(selectedFiles, {
            onUploadProgress: (progress) => {
              const next = toUploadProgressView(progress)
              const view = progress.percent >= 1
                ? toUploadProcessingProgress(next)
                : next
              uploadProgressRef.current = view
              setUploadProgress(view)
            },
          })
        : await prepareVideoGroup(selectedFiles, {
            onUploadProgress: (progress) => {
              const next = toUploadProgressView(progress)
              const view = progress.percent >= 1
                ? toUploadProcessingProgress(next)
                : next
              uploadProgressRef.current = view
              setUploadProgress(view)
            },
          })

      recoveryOriginRef.current = false
      locallyStartedTaskIdsRef.current.add(task.task_id)
      setTaskId(task.task_id)
      persistRecovery('processing', task.task_id)
      setStage('processing')
    } catch (error) {
      const message = operationErrorMessage(
        error,
        mode === 'single' ? '视频上传失败，请重新尝试。' : '多机位视频上传失败，请重新尝试。',
      )
      setOperationError(message)
      if (isSensitiveConsentRequired(error)) {
        // The API client has already dispatched the global 428 gate event.
        // Keep the no-task recovery marker because this upload cannot be resumed.
        toast.showInfo('完成声音与肖像信息单独同意后，请重新上传。')
      }
      if (!(error instanceof ApiResponseError)) {
        const current = uploadProgressRef.current
        const total = current?.total || selectedFiles.reduce((sum, file) => sum + file.size, 0)
        const loaded = Math.min(current?.loaded || 0, total)
        setInterruptedInfo({
          fileName: selectedFiles.length === 1
            ? selectedFiles[0]?.name || '所选视频'
            : `${selectedFiles.length} 个视频`,
          loaded,
          total,
          percent: total > 0 ? Math.min(1, Math.max(0, loaded / total)) : 0,
        })
        setStage('interrupted')
      } else if (userId && !isSensitiveConsentRequired(error)) {
        clearFeature(userId, details.recoveryFeature)
      }
    } finally {
      setUploadOpen(false)
      setUploadProgress(null)
      uploadProgressRef.current = null
    }
  }

  function updateSingleName(tempId: string, name: string) {
    setSingleDraft((current) => current.map((item) => (
      item.temp_id === tempId ? { ...item, name } : item
    )))
    setOperationError('')
  }

  async function commitSingleDraft() {
    const emptyItem = singleDraft.find((item) => !item.name.trim())
    if (emptyItem) {
      setOperationError(`请为“${emptyItem.original_name}”填写数字分身名称。`)
      return
    }

    const draftId = singleDraft[0]?.temp_id
    setOperationError('')
    setStage('committing')
    persistRecovery('committing', taskSnapshot?.task_id, draftId)
    try {
      const response = await commitDigitalHumans(singleDraft.map((item) => ({
        temp_id: item.temp_id,
        name: item.name.trim(),
        tags: [],
      })))
      if (userId) clearFeature(userId, details.recoveryFeature)
      setCompletedCount(response.total)
      setStage('completed')
      toast.showSuccess(`已添加 ${response.total} 个单镜头数字分身。`)
    } catch (error) {
      handleCommitFailure(error, draftId)
    }
  }

  async function commitMultiDraft() {
    if (!multiDraft?.groupName.trim()) {
      setOperationError('请填写多机位数字分身名称。')
      return
    }
    if (multiDraft.videos.length < 2 || multiDraft.videos.length > 5) {
      setOperationError('多机位数字分身必须保留 2–5 个视频。')
      return
    }

    setOperationError('')
    setStage('committing')
    persistRecovery('committing', taskSnapshot?.task_id, multiDraft.tempGroupId)
    try {
      const response = await commitVideoGroup({
        temp_group_id: multiDraft.tempGroupId,
        group_name: multiDraft.groupName.trim(),
        keep_indices: multiDraft.videos.map((video) => video.index),
      })
      if (!response.data) {
        throw new Error('服务器未返回已创建的多机位数字分身。')
      }
      if (userId) clearFeature(userId, details.recoveryFeature)
      setCompletedCount(response.data.video_count)
      setStage('completed')
      toast.showSuccess('多机位数字分身已创建。')
    } catch (error) {
      handleCommitFailure(error, multiDraft.tempGroupId)
    }
  }

  function handleCommitFailure(error: unknown, draftId?: string) {
    const message = isSensitiveConsentRequired(error)
      ? '请先完成声音与肖像信息单独同意，然后再次确认保存。'
      : operationErrorMessage(error, '保存状态暂时无法确认。')
    setOperationError(message)

    if (error instanceof ApiResponseError && error.status < 500) {
      setStage('review')
      persistRecovery('ready_to_confirm', taskSnapshot?.task_id, draftId)
      if (isSensitiveConsentRequired(error)) {
        toast.showInfo('完成声音与肖像信息单独同意后，可以再次确认保存。')
      }
      return
    }

    // A timeout/network failure can happen after the server committed the draft.
    // Do not retry automatically because that could create a duplicate asset.
    setStage('commit_unknown')
    toast.showError('保存结果暂时无法确认，请先到数字分身中心核验。')
  }

  function requestDiscard() {
    setConfirmIntent({ kind: 'discard' })
  }

  async function confirmDiscard() {
    if (!confirmIntent) return
    setConfirmBusy(true)
    try {
      if (mode === 'single' && singleDraft.length > 0) {
        await discardPreparedDigitalHumans(singleDraft.map((item) => item.temp_id))
      }
      if (userId) clearFeature(userId, details.recoveryFeature)
      resetLocalState()
    } catch (error) {
      const message = operationErrorMessage(error, '临时草稿暂时无法清理，请稍后重试。')
      setOperationError(message)
      setConfirmIntent(null)
      toast.showError(message)
    } finally {
      setConfirmBusy(false)
    }
  }

  function restartFromZero() {
    if (userId) clearFeature(userId, details.recoveryFeature)
    resetLocalState()
  }

  const directionCheck = evaluateAvatarVideoDirections(mode, videoPreviews)
  const effectiveSelectionError = selectionError || (
    directionCheck.status === 'invalid' ? directionCheck.message : ''
  )

  return (
    <>
      <WizardHeaderOverlay
        title={stage === 'review'
          ? recoveredReady && mode === 'single'
            ? '确认数字分身'
            : mode === 'single'
              ? '确认单镜头分身'
              : '确认多镜头分身'
          : details.title}
        cancelTo={recoveredReady ? undefined : returnTo}
      />

      <div data-mobile-onboarding="true" className="mx-auto w-full max-w-[430px] px-5 pb-32 pt-3">
        {!recoveredReady && (stage === 'select' || stage === 'review') && (
          <StepRail currentStep={stage === 'review' ? 1 : 0} />
        )}

        <section
          className={
            recoveredReady && stage === 'review'
              ? ''
              : stage === 'review' && mode === 'single'
                ? 'mt-5'
                : stage === 'select'
                  ? 'mt-7'
                  : 'mt-8'
          }
          aria-busy={uploadOpen || stage === 'processing' || stage === 'committing'}
        >
          {stage === 'select' && (
            <SelectFilesStage
              mode={mode}
              previews={videoPreviews}
              directionCheck={directionCheck}
              selectionError={effectiveSelectionError}
              operationError={operationError}
              onSelect={handleFileSelection}
              onRemove={removeSelectedFile}
              onMetadata={updateVideoMetadata}
              onUpload={() => void startUpload()}
            />
          )}

          {stage === 'processing' && (
            <ProcessingPlaceholder
              taskId={taskId || taskSnapshot?.task_id || ''}
              pollWarning={pollWarning}
            />
          )}

          {stage === 'review' && mode === 'single' && (
            <SingleReviewStage
              items={singleDraft}
              error={operationError}
              recovered={recoveredReady}
              onName={updateSingleName}
              onCommit={() => void commitSingleDraft()}
              onDiscard={requestDiscard}
            />
          )}

          {stage === 'review' && mode === 'multi' && multiDraft && (
            <MultiReviewStage
              draft={multiDraft}
              error={operationError}
              recovered={recoveredReady}
              onName={(groupName) => {
                setMultiDraft((current) => current ? { ...current, groupName } : current)
                setOperationError('')
              }}
              onCommit={() => void commitMultiDraft()}
              onDiscard={requestDiscard}
            />
          )}

          {stage === 'completed' && (
            <CompletedStage
              mode={mode}
              count={completedCount}
              returnTo={returnTo}
              onAgain={restartFromZero}
            />
          )}

          {stage === 'interrupted' && (
            <UploadInterruptedDialog
              info={interruptedInfo}
              canRetry={selectedFiles.length > 0}
              onCancel={restartFromZero}
              onRetry={() => {
                if (!selectedFiles.length) {
                  restartFromZero()
                  return
                }
                setStage('select')
                void startUpload()
              }}
            />
          )}

          {stage === 'failed' && (
            <RecoveryState
              icon={<CircleAlert size={25} aria-hidden="true" />}
              tone="rose"
              title="服务器未能完成解析"
              description={operationError || '请检查视频后重新上传。'}
              primaryLabel="重新选择视频"
              onPrimary={restartFromZero}
            />
          )}

          {stage === 'expired' && (
            <RecoveryState
              icon={<Clock3 size={25} aria-hidden="true" />}
              tone="amber"
              title="临时草稿已过期"
              description={operationError || '服务器已找不到这条临时任务，请重新上传。'}
              primaryLabel="重新上传"
              onPrimary={restartFromZero}
            />
          )}

          {stage === 'commit_unknown' && (
            <RecoveryState
              icon={<Info size={25} aria-hidden="true" />}
              tone="slate"
              title="保存结果需要核验"
              description="请求可能已在服务器完成。为避免重复创建，请先到数字分身中心检查结果。"
              primaryLabel="核验后重新开始"
              onPrimary={requestDiscard}
              secondary={(
                <Link
                  to="/avatars"
                  className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
                >
                  查看数字分身中心
                  <ArrowRight size={17} aria-hidden="true" />
                </Link>
              )}
            />
          )}
        </section>
      </div>

      <UploadProgressModal
        open={uploadOpen}
        progress={uploadProgress}
        title={mode === 'single' ? '正在上传数字分身视频' : '正在上传多机位视频'}
        description="文件正在传输到服务器，请保持页面打开。"
        fileLabel={selectedFiles.length === 1 ? selectedFiles[0]?.name || '所选视频' : `${selectedFiles.length} 个视频`}
        processingTitle="上传完成，等待任务创建"
        processingDescription="任务创建后会转入后台解析；此阶段不显示虚假百分比。"
        accent="purple"
      />

      {stage === 'processing' && (
        <BusyOverlay
          title={restoring ? '正在恢复解析任务' : '正在解析视频'}
          detail="上传已完成，服务器正在提取缩略图与元数据；离开此页不会取消任务。"
          message={taskSnapshot?.message}
          nextMessage={taskSnapshot?.next_message}
          progressVisible={false}
          className="fixed inset-0 z-[150] px-4"
          action={(
            <Link
              to={taskId ? `/tasks/${encodeURIComponent(taskId)}` : '/tasks'}
              className="inline-flex min-h-11 items-center gap-2 rounded-xl border border-violet-200 bg-violet-50 px-4 text-sm font-semibold text-violet-700 transition active:scale-[0.98]"
            >
              稍后到任务页查看
              <ArrowRight size={16} aria-hidden="true" />
            </Link>
          )}
        />
      )}

      {stage === 'committing' && (
        <BusyOverlay
          title="正在保存数字分身"
          detail="正在提交已确认的名称与素材，请不要重复操作。"
          progressVisible={false}
          className="fixed inset-0 z-[150] px-4"
        />
      )}

      <ConfirmDialogB
        open={Boolean(confirmIntent)}
        title="放弃这份临时草稿？"
        description={(
          <p>
            {mode === 'single'
              ? '放弃后会清理这批尚未保存的单镜头草稿，已上传文件需要重新开始。'
              : '放弃后将不再在手机上继续这份草稿；临时文件会由服务器按期清理。'}
          </p>
        )}
        confirmLabel="放弃草稿"
        busyLabel="正在处理..."
        cancelLabel="继续编辑"
        tone="danger"
        busy={confirmBusy}
        zIndexClassName="z-[190]"
        onConfirm={confirmDiscard}
        onCancel={() => {
          if (!confirmBusy) setConfirmIntent(null)
        }}
      />
    </>
  )
}

function WizardHeaderOverlay({ title, cancelTo }: { title: string; cancelTo?: string }) {
  if (typeof document === 'undefined') return null
  return createPortal((
    <div className="pointer-events-none fixed inset-x-0 top-[env(safe-area-inset-top)] z-30 mx-auto h-14 max-w-[1023px]">
      <div className="pointer-events-none absolute inset-y-0 left-14 right-16 flex items-center justify-center bg-white">
        <span className="mobile-onboarding-topbar-title truncate text-slate-950">{title}</span>
      </div>
      {cancelTo && (
        <Link
          to={cancelTo}
          className="mobile-onboarding-header-action pointer-events-auto absolute inset-y-0 right-3 flex min-h-11 min-w-11 items-center justify-center px-2 text-slate-500 transition active:text-violet-700"
        >
          取消
        </Link>
      )}
    </div>
  ), document.body)
}

function StepRail({ currentStep }: { currentStep: 0 | 1 }) {
  const labels = ['选择视频', '命名确认']
  return (
    <ol className="mx-auto flex max-w-[270px] items-center" aria-label="添加进度">
      {labels.map((label, index) => {
        const complete = index < currentStep
        const active = index === currentStep
        return (
          <li
            key={label}
            aria-current={active ? 'step' : undefined}
            className={`flex items-center ${index === 0 ? 'flex-1' : ''}`}
          >
            <span className={`mobile-onboarding-step-number flex h-6 w-6 shrink-0 items-center justify-center rounded-full border ${
              active
                ? 'border-violet-600 bg-violet-600 text-white'
                : complete
                  ? 'border-violet-400 bg-white text-violet-600'
                  : 'border-slate-300 bg-white text-slate-400'
            }`}>
              {complete ? <Check size={14} strokeWidth={2.5} aria-label={`${label}已完成`} /> : index + 1}
            </span>
            <span className={`mobile-onboarding-step-label ml-2 whitespace-nowrap ${
              active || complete ? 'font-semibold text-violet-600' : 'font-normal text-slate-400'
            }`}>
              {label}
            </span>
            {index === 0 && <span className="mx-4 h-px min-w-8 flex-1 bg-slate-200" aria-hidden="true" />}
          </li>
        )
      })}
    </ol>
  )
}

function SelectFilesStage({
  mode,
  previews,
  directionCheck,
  selectionError,
  operationError,
  onSelect,
  onRemove,
  onMetadata,
  onUpload,
}: {
  mode: AvatarUploadMode
  previews: LocalVideoPreview[]
  directionCheck: AvatarDirectionCheck
  selectionError: string
  operationError: string
  onSelect: (event: ChangeEvent<HTMLInputElement>) => void
  onRemove: (index: number) => void
  onMetadata: (
    key: string,
    patch: Pick<LocalVideoPreview, 'width' | 'height' | 'duration' | 'status'>,
  ) => void
  onUpload: () => void
}) {
  const firstOrientation = classifyAvatarVideoOrientation(
    previews[0]?.width,
    previews[0]?.height,
  )
  const disabled = (
    previews.length === 0
    || Boolean(selectionError)
    || directionCheck.status !== 'valid'
  )
  const issueCount = directionCheck.status === 'invalid' ? directionCheck.issueCount : 0
  const compatibilityCopyDetected = previews.some((item) => (
    isLikelyIosCompatibilityCopy(item.file.name, item.width, item.height)
  ))
  return (
    <section>
      <h2 className="mobile-onboarding-page-title text-slate-950">
        {mode === 'single' ? '选择单镜头视频' : '选择同方向视频'}
      </h2>
      <p className="mobile-onboarding-body mt-2 text-slate-500">
        {mode === 'single'
          ? '一次可上传 1–5 个真人视频，每个不超过 500 MB。'
          : '上传 2–5 个同方向视频，每个不超过 500 MB；第一个文件将作为主机位。'}
      </p>

      <label className={`mobile-onboarding-dropzone ${mode === 'multi' && previews.length > 0 ? 'mt-3' : 'mt-5'} flex cursor-pointer items-center justify-center border border-dashed border-violet-300 bg-white text-center transition active:bg-violet-50 focus-within:ring-4 focus-within:ring-violet-100 ${
        mode === 'multi' && previews.length > 0
          ? 'min-h-14 px-4'
          : 'min-h-[260px] flex-col px-6 py-8'
      }`}>
        <input
          type="file"
          accept="video/*"
          multiple
          onChange={onSelect}
          className="sr-only"
        />
        <span className={`flex items-center justify-center rounded-lg bg-gradient-to-br from-violet-600 to-indigo-600 text-white shadow-sm ${
          mode === 'multi' && previews.length > 0 ? 'h-7 w-9' : 'h-11 w-14'
        }`}>
          <Plus size={mode === 'multi' && previews.length > 0 ? 16 : 23} strokeWidth={2.6} aria-hidden="true" />
          <Video size={mode === 'multi' && previews.length > 0 ? 15 : 21} fill="currentColor" aria-hidden="true" />
        </span>
        <span className={`mobile-onboarding-card-title ${mode === 'multi' && previews.length > 0 ? 'ml-3' : 'mt-4'} text-violet-600`}>
          {mode === 'multi' && previews.length > 0 ? '继续选择视频' : '选择视频'}
        </span>
        {!(mode === 'multi' && previews.length > 0) && (
          <span className="mobile-onboarding-meta mt-2 text-slate-400">支持常用视频格式；建议从“文件”App选择原始视频</span>
        )}
      </label>

      {previews.length > 0 && (
        <div className={mode === 'multi' ? 'mt-3' : ''}>
          <ul className="divide-y divide-slate-100">
            {previews.map((item, index) => {
              const orientation = classifyAvatarVideoOrientation(item.width, item.height)
              const mismatch = (
                mode === 'multi'
                && item.status === 'ready'
                && index > 0
                && firstOrientation !== 'unknown'
                && orientation !== firstOrientation
              )
              const camera = cameraPresentation(index)
              return (
              <li key={item.key} className="flex items-center gap-3 py-2">
                <div className={`mobile-onboarding-card relative shrink-0 overflow-hidden bg-slate-100 ${
                  mode === 'multi' ? 'h-[106px] w-[90px]' : 'h-20 w-[106px]'
                }`}>
                  <video
                    src={item.url}
                    muted
                    playsInline
                    preload="metadata"
                    onLoadedMetadata={(event) => {
                      const target = event.currentTarget
                      onMetadata(item.key, {
                        width: target.videoWidth || null,
                        height: target.videoHeight || null,
                        duration: Number.isFinite(target.duration) ? target.duration : null,
                        status: 'ready',
                      })
                    }}
                    onError={() => onMetadata(item.key, {
                      width: null,
                      height: null,
                      duration: null,
                      status: 'failed',
                    })}
                    className="h-full w-full object-cover"
                  />
                  <span className="absolute bottom-2 left-2 flex h-7 w-7 items-center justify-center rounded-full bg-slate-950/70 text-white">
                    <Play size={12} className="ml-0.5" fill="currentColor" aria-hidden="true" />
                  </span>
                </div>
                <div className="min-w-0 flex-1">
                  <div className="mobile-onboarding-card-title truncate text-slate-900">{item.file.name}</div>
                  {mode === 'multi' && (
                    <span className={`mobile-onboarding-status mt-2 inline-flex rounded-md border px-2 py-1 ${
                      index === 0
                        ? 'border-violet-300 text-violet-600'
                        : 'border-slate-200 text-slate-500'
                    }`}>
                      {camera.label}
                    </span>
                  )}
                  <div className="mobile-onboarding-meta mt-2 text-slate-500">
                    {formatUploadBytes(item.file.size)} · {orientationLabel(orientation)}
                    {item.width && item.height ? ` · ${item.width}×${item.height}` : ''}
                  </div>
                  <div className={`mobile-onboarding-status mt-1 ${
                    mismatch || item.status === 'failed'
                      ? 'text-rose-500'
                      : item.status === 'ready'
                        ? 'text-emerald-600'
                        : 'text-slate-400'
                  }`}>
                    {mismatch
                      ? '方向不一致，请移除后重新选择'
                      : item.status === 'failed'
                        ? '无法读取视频信息'
                        : item.status === 'ready'
                          ? '已通过预检'
                          : '正在读取视频信息…'}
                  </div>
                </div>
                <button
                  type="button"
                  aria-label={`移除 ${item.file.name}`}
                  onClick={() => onRemove(index)}
                  className="flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-slate-100 text-slate-500 transition active:bg-rose-50 active:text-rose-600 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300"
                >
                  <X size={17} aria-hidden="true" />
                </button>
              </li>
            )})}
          </ul>
        </div>
      )}

      {compatibilityCopyDetected && (
        <div
          role="status"
          aria-live="polite"
          className="mobile-onboarding-status mt-4 flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-3.5 py-3 text-amber-800"
        >
          <Info size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
          <span>{IOS_COMPATIBILITY_COPY_WARNING}</span>
        </div>
      )}

      <div className={`mobile-onboarding-field-label ${mode === 'multi' ? 'mt-6' : 'mt-3'} text-slate-700`}>
        已选择 {previews.length} / 5
      </div>
      {selectionError && <InlineError message={selectionError} />}
      {operationError && <InlineError message={operationError} />}
      {directionCheck.status === 'pending' && !selectionError && (
        <p className="mt-3 text-xs font-normal text-slate-400">{directionCheck.message}</p>
      )}
      {mode === 'single' && (
        <p className="mobile-onboarding-meta mt-5 flex items-start gap-2 text-slate-400">
          <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
          大文件建议使用 Windows 或 macOS 客户端上传。
        </p>
      )}

      <WizardBottomBar>
        <button
          type="button"
          onClick={onUpload}
          disabled={disabled}
          className="mobile-onboarding-cta inline-flex min-h-[52px] w-full items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-5 text-white shadow-sm transition active:scale-[0.99] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200 disabled:cursor-not-allowed disabled:bg-none disabled:bg-slate-300 disabled:text-slate-500"
        >
          {issueCount > 0
            ? `请先处理 ${issueCount} 个问题`
            : directionCheck.status === 'pending'
              ? '正在检查视频信息'
              : `上传并解析 ${previews.length} 个视频`}
        </button>
      </WizardBottomBar>
    </section>
  )
}

function ProcessingPlaceholder({
  taskId,
  pollWarning,
}: {
  taskId: string
  pollWarning: string
}) {
  return (
    <section className="min-h-[52dvh] pt-4 text-center">
      <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-violet-100 text-violet-700">
        <Video size={25} aria-hidden="true" />
      </span>
      <h3 className="mt-4 text-lg font-semibold text-slate-950">视频正在后台解析</h3>
      <p className="mt-2 text-sm font-normal leading-6 text-slate-500">
        页面刷新或离开不会取消已经创建的后台任务。
      </p>
      {taskId && (
        <p className="mt-3 break-all font-mono text-[11px] text-slate-400">
          任务 {taskId}
        </p>
      )}
      {pollWarning && <InlineError message={pollWarning} tone="amber" />}
    </section>
  )
}

function SingleReviewStage({
  items,
  error,
  recovered,
  onName,
  onCommit,
  onDiscard,
}: {
  items: PreparedSingleDraft[]
  error: string
  recovered: boolean
  onName: (tempId: string, name: string) => void
  onCommit: () => void
  onDiscard: () => void
}) {
  const recoveredItem = recovered && items.length === 1 ? items[0] : null
  if (recoveredItem) {
    return (
      <section>
        <RecoveryReadyBanner />
        <article className="mobile-onboarding-card mt-4 overflow-hidden border border-slate-200 bg-white">
          <div className="relative aspect-[1.16] overflow-hidden bg-slate-100">
            <PreparedThumbnail
              src={resolvePreparedDigitalHumanThumbnailUrl(recoveredItem.temp_id)}
              alt={`${recoveredItem.original_name}解析缩略图`}
              className="h-full w-full rounded-none"
              showPlay
              landscape
            />
          </div>
          <div className="flex items-center justify-between gap-3 px-3 py-3">
            <span className="mobile-onboarding-meta text-slate-500">
              {formatDuration(recoveredItem.duration)} · {recoveredItem.resolution || '分辨率未知'}
            </span>
            <span className="mobile-onboarding-status rounded-full bg-violet-50 px-2.5 py-1 text-violet-600">
              待确认
            </span>
          </div>
        </article>

        <h2 className="mobile-onboarding-section-title mt-6 text-slate-950">完善素材信息</h2>
        <label className="mt-3 block">
          <span className="mobile-onboarding-field-label text-slate-500">素材名称</span>
          <input
            type="text"
            value={recoveredItem.name}
            maxLength={100}
            onChange={(event) => onName(recoveredItem.temp_id, event.target.value)}
            className="mobile-onboarding-input mt-2 h-12 w-full border border-slate-200 bg-white text-slate-900 outline-none transition focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
            placeholder="输入数字分身名称"
          />
        </label>
        <p className="mobile-onboarding-meta mt-3 text-slate-400">确认后将保存到数字分身中心。</p>
        {error && <InlineError message={error} />}

        <WizardBottomBar columns>
          <Link
            to="/avatars"
            className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center border border-violet-500 bg-white px-4 text-violet-600 transition active:bg-violet-50"
          >
            稍后处理
          </Link>
          <button
            type="button"
            onClick={onCommit}
            className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-4 text-white transition active:scale-[0.99]"
          >
            确认保存
          </button>
        </WizardBottomBar>
      </section>
    )
  }

  return (
    <section>
      <div className="mobile-onboarding-status flex items-center gap-2 rounded-md bg-emerald-50 px-3 py-3 text-emerald-700">
        <CheckCircle2 size={16} aria-hidden="true" />
        {items.length} 个视频解析完成，请确认名称后保存。
      </div>

      <div className="mt-1 divide-y divide-slate-200">
        {items.map((item, index) => (
          <article key={item.temp_id} className="grid grid-cols-[118px_minmax(0,1fr)] gap-4 py-4">
            <PreparedThumbnail
              src={resolvePreparedDigitalHumanThumbnailUrl(item.temp_id)}
              alt={`${item.original_name}解析缩略图`}
              className="h-[150px] w-[118px]"
              showPlay
            />
            <div className="min-w-0 pt-1">
              <div className="mobile-onboarding-card-title truncate text-slate-900">{item.original_name}</div>
              <div className="mobile-onboarding-meta mt-1 text-slate-500">
                {formatDuration(item.duration)} · {item.resolution || '分辨率未知'} · {formatNullableBytes(item.file_size)}
              </div>
              <label className="mt-5 block">
                <span className="mobile-onboarding-field-label text-slate-600">
                  分身名称 <span className="text-rose-500">*</span>
                </span>
                <input
                  type="text"
                  value={item.name}
                  maxLength={100}
                  onChange={(event) => onName(item.temp_id, event.target.value)}
                  className="mobile-onboarding-input mt-2 h-11 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
                  placeholder={`素材 ${index + 1} 名称`}
                />
              </label>
            </div>
          </article>
        ))}
      </div>

      <p className="mobile-onboarding-meta mt-4 flex items-start gap-2 text-slate-400">
        <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
        保存后可在数字分身中心继续重命名或删除。
      </p>
      {error && <InlineError message={error} />}
      <WizardBottomBar columns>
        <button
          type="button"
          onClick={onDiscard}
          className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center border border-violet-500 bg-white px-4 text-violet-600 transition active:bg-violet-50"
        >
          返回重选
        </button>
        <button
          type="button"
          onClick={onCommit}
          className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-4 text-white transition active:scale-[0.99]"
        >
          确认入库 {items.length} 个
        </button>
      </WizardBottomBar>
    </section>
  )
}

function MultiReviewStage({
  draft,
  error,
  recovered,
  onName,
  onCommit,
  onDiscard,
}: {
  draft: PreparedMultiDraft
  error: string
  recovered: boolean
  onName: (name: string) => void
  onCommit: () => void
  onDiscard: () => void
}) {
  return (
    <section>
      {recovered ? (
        <RecoveryReadyBanner />
      ) : (
        <div className="mobile-onboarding-status flex items-center gap-2 rounded-md bg-emerald-50 px-3 py-3 text-emerald-700">
          <CheckCircle2 size={16} aria-hidden="true" />
          {draft.videos.length} 个机位解析完成，请确认组合名称。
        </div>
      )}

      <label className="mt-5 block">
        <span className="mobile-onboarding-field-label text-slate-700">
          组合名称 <span className="text-rose-500">*</span>
        </span>
        <input
          type="text"
          value={draft.groupName}
          maxLength={100}
          onChange={(event) => onName(event.target.value)}
          className="mobile-onboarding-input mt-2 h-14 w-full border border-slate-200 bg-white text-slate-900 outline-none transition placeholder:text-slate-400 focus:border-violet-400 focus:ring-4 focus:ring-violet-500/10"
          placeholder="例如：知性讲师 · 三机位"
        />
      </label>

      <div className="mt-4 flex items-center justify-between">
        <h2 className="mobile-onboarding-section-title text-slate-950">机位预览</h2>
        <span className="mobile-onboarding-field-label font-normal text-slate-500">{draft.videos.length} 个</span>
      </div>
      <div className="divide-y divide-slate-200">
        {draft.videos.map((video, position) => {
          const camera = cameraPresentation(position)
          return (
            <article
              key={`${video.index}_${video.filename}`}
              className="grid grid-cols-[108px_minmax(0,1fr)] gap-4 py-2.5"
            >
              <PreparedThumbnail
                src={resolveVideoGroupThumbnailUrl(video.thumbnail_url)}
                alt={`${camera.label}解析缩略图`}
                className="h-[106px] w-[108px]"
                showPlay
                landscape
              />
              <div className="min-w-0 pt-2">
                <div className="mobile-onboarding-card-title truncate text-slate-900">{video.filename}</div>
                <span className={`mobile-onboarding-status mt-3 inline-flex rounded-md border px-2.5 py-1.5 ${
                  position === 0
                    ? 'border-violet-300 text-violet-600'
                    : 'border-slate-200 text-slate-500'
                }`}>
                  {camera.label}
                </span>
                <div className="mobile-onboarding-meta mt-3 text-slate-500">
                  {formatDuration(video.duration)} · {video.resolution || '分辨率未知'}
                </div>
              </div>
            </article>
          )
        })}
      </div>

      <p className="mobile-onboarding-meta mt-4 flex items-start gap-2 text-slate-400">
        <Info size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
        第一个视频已设为主机位，保存后不可在手机端调整机位顺序。
      </p>
      {error && <InlineError message={error} />}
      <WizardBottomBar columns>
        {recovered ? (
          <Link
            to="/avatars"
            className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center border border-slate-300 bg-white px-4 text-slate-800 transition active:bg-slate-50"
          >
            稍后处理
          </Link>
        ) : (
          <button
            type="button"
            onClick={onDiscard}
            className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center border border-slate-300 bg-white px-4 text-slate-800 transition active:bg-slate-50"
          >
            返回重选
          </button>
        )}
        <button
          type="button"
          onClick={onCommit}
          className="mobile-onboarding-cta inline-flex min-h-[52px] items-center justify-center bg-gradient-to-r from-violet-600 to-indigo-600 px-4 text-white transition active:scale-[0.99]"
        >
          确认入库
        </button>
      </WizardBottomBar>
    </section>
  )
}

function RecoveryReadyBanner() {
  return (
    <div className="mobile-onboarding-card flex items-center gap-3 border border-emerald-200 bg-emerald-50/80 px-3 py-3">
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-emerald-600 text-white">
        <Check size={17} strokeWidth={2.5} aria-hidden="true" />
      </span>
      <div>
        <div className="mobile-onboarding-card-title text-emerald-800">后台处理已完成</div>
        <div className="mobile-onboarding-meta mt-0.5 text-slate-500">已恢复未保存的数字分身草稿。</div>
      </div>
    </div>
  )
}

function WizardBottomBar({
  children,
  columns = false,
}: {
  children: ReactNode
  columns?: boolean
}) {
  return (
    <div className="fixed inset-x-0 bottom-0 z-30 mx-auto max-w-[1023px] border-t border-slate-200 bg-white pb-[max(18px,env(safe-area-inset-bottom))] pt-3">
      <div className={`mx-auto w-full max-w-[430px] px-5 ${columns ? 'grid grid-cols-2 gap-3' : ''}`}>
        {children}
      </div>
    </div>
  )
}

function CompletedStage({
  mode,
  count,
  returnTo,
  onAgain,
}: {
  mode: AvatarUploadMode
  count: number
  returnTo: string
  onAgain: () => void
}) {
  const returningToCreation = returnTo.startsWith('/creation')
  return (
    <section className="flex min-h-[54dvh] flex-col justify-center text-center">
      <span className="mx-auto flex h-16 w-16 items-center justify-center rounded-[24px] bg-emerald-100 text-emerald-700">
        <CheckCircle2 size={30} aria-hidden="true" />
      </span>
      <h3 className="mt-5 text-2xl font-bold text-slate-950">数字分身已保存</h3>
      <p className="mt-2 text-sm font-normal leading-6 text-slate-500">
        {mode === 'single'
          ? `本次已添加 ${count} 个单镜头数字分身。`
          : `多机位素材组已保存，共 ${count} 个机位。`}
      </p>
      <div className="mt-8 grid gap-3">
        <Link
          to={returnTo}
          className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl bg-violet-600 px-5 text-sm font-semibold text-white shadow-lg shadow-violet-200 transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-violet-200"
        >
          {returningToCreation ? '返回创作' : '查看数字分身'}
          <ArrowRight size={17} aria-hidden="true" />
        </Link>
        <button
          type="button"
          onClick={onAgain}
          className="inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl border border-slate-200 bg-white px-5 text-sm font-semibold text-slate-700 transition active:bg-slate-50 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-slate-200"
        >
          <Upload size={17} aria-hidden="true" />
          继续添加
        </button>
      </div>
    </section>
  )
}

function UploadInterruptedDialog({
  info,
  canRetry,
  onCancel,
  onRetry,
}: {
  info: InterruptedUploadInfo | null
  canRetry: boolean
  onCancel: () => void
  onRetry: () => void
}) {
  const percent = Math.round(Math.min(1, Math.max(0, info?.percent || 0)) * 100)
  return createPortal((
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="avatar-upload-interrupted-title"
      className="fixed inset-0 z-[140] flex items-center justify-center bg-slate-950/50 px-5 py-8"
    >
      <div className="w-full max-w-[310px] -translate-y-1.5 rounded-xl bg-white px-5 pb-4 pt-9 text-center shadow-2xl">
        <span className="relative mx-auto flex h-[52px] w-[52px] items-center justify-center rounded-lg bg-rose-500 text-white">
          <FileVideo2 size={26} aria-hidden="true" />
          <span className="absolute -bottom-1 -right-1 flex h-6 w-6 items-center justify-center rounded-full border-2 border-white bg-rose-500">
            <X size={14} strokeWidth={3} aria-hidden="true" />
          </span>
        </span>
        <h2 id="avatar-upload-interrupted-title" className="mt-5 text-xl font-semibold text-slate-950">
          上传已中断
        </h2>
        <p className="mt-1 text-sm font-normal text-slate-500">文件未完整传输到服务器。</p>

        {info ? (
          <>
            <div className="mt-5 flex h-14 items-center gap-3 rounded-lg bg-slate-50 px-3 text-left">
              <FileVideo2 size={18} className="shrink-0 text-slate-500" aria-hidden="true" />
              <div className="min-w-0">
                <div className="truncate text-xs font-semibold text-slate-700">{info.fileName}</div>
                <div className="mt-1 text-xs text-slate-400">
                  已上传 {formatUploadBytes(info.loaded)} / {formatUploadBytes(info.total)}
                </div>
              </div>
            </div>
            <div className="mt-3 text-lg font-black leading-6 text-violet-600">{percent}%</div>
            <div
              className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-slate-200"
              role="progressbar"
              aria-label={`中断前已上传 ${percent}%`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={percent}
            >
              <div className="h-full rounded-full bg-violet-600" style={{ width: `${percent}%` }} />
            </div>
          </>
        ) : (
          <div className="mt-5 rounded-lg bg-slate-50 px-3 py-3 text-xs font-normal leading-5 text-slate-500">
            页面刷新后无法保留本地文件，请重新选择原视频。
          </div>
        )}

        <div className="mt-7 flex h-[34px] items-center gap-1.5 rounded-lg bg-rose-50 px-2.5 text-left text-[11px] font-semibold leading-4 text-rose-600">
          <AlertCircle size={15} className="shrink-0" aria-hidden="true" />
          <span className="whitespace-nowrap">重新上传将从 0% 开始，不支持断点续传。</span>
        </div>
        <div className="mt-[17px] grid grid-cols-2 gap-3">
          <Link
            to="/avatars"
            onClick={onCancel}
            className="relative inline-flex h-11 items-center justify-center text-sm font-semibold text-slate-700 before:absolute before:inset-x-0 before:inset-y-1 before:rounded-lg before:border before:border-slate-300"
          >
            <span className="relative">取消</span>
          </Link>
          <button
            type="button"
            onClick={onRetry}
            className="relative inline-flex h-11 items-center justify-center px-3 text-sm font-semibold text-white before:absolute before:inset-x-0 before:inset-y-1 before:rounded-lg before:bg-gradient-to-r before:from-violet-600 before:to-indigo-600"
          >
            <span className="relative">{canRetry ? '重新上传' : '重新选择'}</span>
          </button>
        </div>
      </div>
    </div>
  ), document.body)
}

function RecoveryState({
  icon,
  tone,
  title,
  description,
  primaryLabel,
  onPrimary,
  secondary,
}: {
  icon: ReactNode
  tone: 'amber' | 'rose' | 'slate'
  title: string
  description: string
  primaryLabel: string
  onPrimary: () => void
  secondary?: ReactNode
}) {
  const toneClass = tone === 'rose'
    ? 'bg-rose-100 text-rose-700'
    : tone === 'amber'
      ? 'bg-amber-100 text-amber-700'
      : 'bg-slate-200 text-slate-700'
  return (
    <section className="flex min-h-[54dvh] flex-col justify-center text-center">
      <span className={`mx-auto flex h-16 w-16 items-center justify-center rounded-[24px] ${toneClass}`}>
        {icon}
      </span>
      <h3 className="mt-5 text-xl font-semibold text-slate-950">{title}</h3>
      <p className="mt-3 text-sm font-normal leading-6 text-slate-500">{description}</p>
      <div className="mt-7 grid gap-3">
        {secondary}
        <button
          type="button"
          onClick={onPrimary}
          className={`inline-flex min-h-12 items-center justify-center gap-2 rounded-2xl px-5 text-sm font-semibold transition active:scale-[0.985] focus-visible:outline-none focus-visible:ring-4 ${
            secondary
              ? 'border border-slate-200 bg-white text-slate-700 focus-visible:ring-slate-200'
              : 'bg-violet-600 text-white shadow-lg shadow-violet-200 focus-visible:ring-violet-200'
          }`}
        >
          <RotateCcw size={17} aria-hidden="true" />
          {primaryLabel}
        </button>
      </div>
    </section>
  )
}

function PreparedThumbnail({
  src,
  alt,
  landscape = false,
  showPlay = false,
  className = '',
}: {
  src: string
  alt: string
  landscape?: boolean
  showPlay?: boolean
  className?: string
}) {
  const [failed, setFailed] = useState(false)
  useEffect(() => setFailed(false), [src])
  const Icon = landscape ? Images : UserRound

  return (
    <div className={`mobile-onboarding-card relative overflow-hidden bg-slate-100 ${
      className || (landscape ? 'aspect-[4/3]' : 'aspect-[4/5]')
    }`}>
      {!src || failed ? (
        <div className="flex h-full w-full items-center justify-center text-slate-300">
          <Icon size={27} aria-hidden="true" />
        </div>
      ) : (
        <img
          src={src}
          alt={alt}
          loading="lazy"
          onError={() => setFailed(true)}
          className="h-full w-full object-cover object-top"
        />
      )}
      {showPlay && (
        <span className="pointer-events-none absolute bottom-3 left-3 flex h-9 w-9 items-center justify-center rounded-full bg-slate-950/70 text-white">
          <Play size={15} className="ml-0.5" fill="currentColor" aria-hidden="true" />
        </span>
      )}
    </div>
  )
}

function InlineError({
  message,
  tone = 'rose',
}: {
  message: string
  tone?: 'rose' | 'amber'
}) {
  const classes = tone === 'amber'
    ? 'border-amber-200 bg-amber-50 text-amber-800'
    : 'border-rose-200 bg-rose-50 text-rose-700'
  return (
    <div
      role="alert"
      aria-live="assertive"
      className={`mobile-onboarding-status mt-4 flex items-start gap-2 rounded-md border px-3.5 py-2 ${classes}`}
    >
      <AlertCircle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
      <span>{message}</span>
    </div>
  )
}

function operationErrorMessage(error: unknown, fallback: string) {
  if (isSensitiveConsentRequired(error)) {
    return '请先完成声音与肖像信息单独同意，然后从头重新上传。'
  }
  return error instanceof Error && error.message.trim() ? error.message : fallback
}

function isSensitiveConsentRequired(error: unknown) {
  return error instanceof ApiResponseError
    && error.status === 428
    && error.code === 'sensitive_consent_required'
}

function formatDuration(seconds: number | null | undefined) {
  const value = Number(seconds)
  if (!Number.isFinite(value) || value < 0) return '--:--'
  const rounded = Math.floor(value)
  const minutes = Math.floor(rounded / 60)
  const rest = rounded % 60
  return `${String(minutes).padStart(2, '0')}:${String(rest).padStart(2, '0')}`
}

function formatNullableBytes(value: number | null | undefined) {
  return value != null && Number.isFinite(Number(value))
    ? formatUploadBytes(Number(value))
    : '文件大小未知'
}

function orientationLabel(value: string | null | undefined) {
  const normalized = String(value || '').trim().toLowerCase()
  if (['portrait', 'vertical'].includes(normalized)) return '竖屏'
  if (['landscape', 'horizontal'].includes(normalized)) return '横屏'
  if (normalized === 'square') return '方形'
  return normalized ? `方向 ${normalized}` : '方向已校验'
}

function fileIdentity(file: File) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`
}
