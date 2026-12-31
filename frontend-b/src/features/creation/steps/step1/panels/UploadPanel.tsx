import { useEffect, useRef, useState, type DragEvent } from 'react';
import { AlertCircle, Film, Loader2, Music, RotateCw, UploadCloud, Video, Wand2 } from 'lucide-react';
import { useToast } from '../../../../feedback/ToastContext';
import { useBackendHealth } from '../../../../backend/BackendHealthContext';
import { listRewriteTemplateNames } from '../../../../../api/settings';
import { useCreation } from '../../../CreationContext';
import { useFileExtract } from '../hooks/useFileExtract';
import { useCreationManagementNav } from '../hooks/useCreationManagementNav';
import { UPLOAD_LIMIT_BYTES, assertFileWithinLimit } from '../../../../../api/uploadLimits';
import {
  REFERENCE_AUDIO_UPLOAD_ACCEPT,
  SERVER_CONVERSION_PREVIEW_MESSAGE,
  SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT,
  localAudioPreviewMode,
  validateAudioUploadFile,
} from '../../../../../api/audioUploadFormats';
import CopyEditor from '../shared/CopyEditor';
import SourceBar from '../shared/SourceBar';
import TemplateSelect from '../shared/TemplateSelect';
import {
  UploadProgressCard,
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../../../../feedback/UploadProgress';

type Props = {
  mode: 'video' | 'audio';
  onBusyChange?: (busy: boolean) => void;
};

const CONF = {
  video: {
    label: '视频',
    accept: 'video/*,.mp4,.mov,.m4v,.avi,.mkv,.webm',
    hint: '支持常见视频格式 · 自动提取语音并仿写',
    dropText: '拖入视频，或点击上传',
  },
  audio: {
    label: '音频',
    accept: REFERENCE_AUDIO_UPLOAD_ACCEPT,
    hint: `支持 ${SUPPORTED_REFERENCE_AUDIO_FORMATS_TEXT} · 自动转写并仿写`,
    dropText: '拖入音频，或点击上传',
  },
} as const;

export default function UploadPanel({ mode, onBusyChange }: Props) {
  const conf = CONF[mode];
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const { step1, updateStep1, updateDraft } = useCreation();
  const { navigateToManagement } = useCreationManagementNav();

  const [templateNames, setTemplateNames] = useState<string[]>([]);
  const [templateLoading, setTemplateLoading] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (backendReady !== true) return;
    let cancelled = false;
    setTemplateLoading(true);
    listRewriteTemplateNames()
      .then(names => {
        if (cancelled) return;
        setTemplateNames(names);
        if (!step1.selectedRewriteTemplateName && names.length > 0) updateStep1({ selectedRewriteTemplateName: names[0] });
      })
      .catch(err => { if (!cancelled) showError(`加载仿写模板失败: ${err.message}`); })
      .finally(() => { if (!cancelled) setTemplateLoading(false); });
    return () => { cancelled = true; };
  }, [backendReady]); // eslint-disable-line react-hooks/exhaustive-deps

  const { draft, launchExtract, launchRewriteOnly, isBusy, isTaskBusy, isUploading } = useFileExtract(mode, {
    showError,
    showSuccess,
    onUploadStart: (targetFile) => setUploadProgress(createInitialUploadProgressFromSize(targetFile.size)),
    onUploadProgress: (progress) => setUploadProgress(toUploadProgressView(progress)),
    onUploadFinished: () => setUploadProgress(null),
  });
  useEffect(() => { onBusyChange?.(isTaskBusy); }, [isTaskBusy, onBusyChange]);

  const fileName = mode === 'video' ? step1.videoFileName : step1.audioFileName;
  const hasResult = Boolean(draft.originalText.trim() || draft.rewriteText.trim());
  const hasEditorContext = hasResult || draft.extractStatus === 'success' || draft.rewriteStatus === 'success';
  const extracting = draft.extractStatus === 'processing';
  const rewriting = draft.rewriteStatus === 'processing';
  const extractFailed = draft.extractStatus === 'error' && !hasResult;

  function pickFile(f: File | null) {
    if (isBusy) return;
    if (!f) return;
    try {
      if (mode === 'audio') {
        const validation = validateAudioUploadFile(f, UPLOAD_LIMIT_BYTES.audio)
        if (validation) throw new Error(validation)
      }
      assertFileWithinLimit(
        f,
        mode === 'video' ? UPLOAD_LIMIT_BYTES.extractVideo : UPLOAD_LIMIT_BYTES.audio,
        mode === 'video' ? '文案提取视频' : '音频',
      );
    } catch (error) {
      showError(error instanceof Error ? error.message : '文件过大');
      return;
    }
    setFile(f);
    updateStep1(mode === 'video' ? { videoFileName: f.name } : { audioFileName: f.name });
  }

  function onDrop(e: DragEvent<HTMLDivElement>) {
    e.preventDefault();
    if (isBusy) return;
    pickFile(e.dataTransfer.files?.[0] ?? null);
  }

  const canSubmit = backendReady === true && !isBusy && Boolean(file);
  const needsServerConversion = Boolean(
    mode === 'audio'
    && file
    && localAudioPreviewMode(file) === 'server-conversion',
  );
  const uploadLocked = isUploading || Boolean(uploadProgress);
  const uploadProgressModal = (
    <UploadProgressModal
      open={Boolean(uploadProgress)}
      progress={uploadProgress}
      title={`${conf.label}\u4e0a\u4f20\u4e2d`}
      description="文件正在传输到服务器，请保持页面打开"
      processingTitle="上传完成，正在提交处理"
      processingDescription="正在交给后端处理，请稍候"
    />
  );

  // ===== 空态：上传 hero =====
  if (!hasEditorContext && !extracting && !rewriting && !extractFailed) {
    return (
      <>
        <div className="flex flex-1 min-h-0 flex-col items-center justify-center px-8">
          <div className="w-full max-w-[660px]">
            <input
              ref={inputRef}
              type="file"
              accept={conf.accept}
              disabled={isBusy}
              className="hidden"
              onChange={e => { pickFile(e.target.files?.[0] ?? null); e.target.value = ''; }}
            />
            <div
              onClick={() => {
                if (!isBusy) inputRef.current?.click();
              }}
              onDragOver={e => e.preventDefault()}
              onDrop={onDrop}
              className={`rounded-2xl border-2 border-dashed px-8 py-10 text-center transition ${
                uploadLocked
                  ? 'cursor-wait border-violet-200 bg-violet-50/30'
                  : 'cursor-pointer border-slate-300 bg-slate-50/40 hover:border-violet-300 hover:bg-violet-50/30'
              }`}
            >
              <div className="mx-auto mb-3 flex h-16 w-16 items-center justify-center rounded-2xl border border-violet-100 bg-violet-50 text-2xl text-violet-500">
                {file ? (mode === 'video' ? <Video size={26} /> : <Music size={26} />) : <UploadCloud size={26} />}
              </div>
              <h3 className="text-lg font-black text-slate-800">{file ? file.name : conf.dropText}</h3>
              <p className="mt-1.5 text-[13px] text-slate-400">
                {file
                  ? needsServerConversion
                    ? SERVER_CONVERSION_PREVIEW_MESSAGE
                    : '点击可重新选择文件'
                  : conf.hint}
              </p>
            </div>
            <div className="mt-3 flex items-center gap-2">
              <TemplateSelect
                value={step1.selectedRewriteTemplateName}
                options={templateNames}
                placeholder="不使用模板"
                onChange={v => updateStep1({ selectedRewriteTemplateName: v })}
                onManage={() => void navigateToManagement('/settings?section=templates&tab=rewrite')}
                manageLabel="模板库管理"
                disabled={isBusy}
                loading={templateLoading}
              />
              <div className="flex-1" />
              <button
                type="button"
                onClick={() => file && void launchExtract(file)}
                disabled={!canSubmit}
                className="flex h-11 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-7 text-[14px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:cursor-not-allowed disabled:from-slate-100 disabled:to-slate-100 disabled:text-slate-400 disabled:shadow-none disabled:hover:translate-y-0"
              >
                <Wand2 size={16} /> 提取并仿写
              </button>
            </div>
          </div>
        </div>
        {uploadProgressModal}
      </>
    );
  }

  // ===== 结果 / 处理中 / 失败 =====
  // 来源细条图标：视频=黑底缩略方块内含 Film；音频=紫底 Music + 迷你波形（纯装饰）
  const sourceIcon =
    mode === 'video' ? (
      <span className="flex h-9 w-12 items-center justify-center rounded-md bg-slate-800 text-white">
        <Film size={14} />
      </span>
    ) : (
      <span className="inline-flex items-center gap-2.5">
        <span className="flex h-9 w-9 items-center justify-center rounded-md bg-violet-100 text-violet-600">
          <Music size={14} />
        </span>
        <span aria-hidden className="flex h-4 items-end gap-[2px]">
          <span className="h-1.5 w-[2px] rounded-full bg-violet-300" />
          <span className="h-3 w-[2px] rounded-full bg-violet-400" />
          <span className="h-2 w-[2px] rounded-full bg-violet-300" />
          <span className="h-4 w-[2px] rounded-full bg-violet-500" />
          <span className="h-2.5 w-[2px] rounded-full bg-violet-300" />
          <span className="h-1.5 w-[2px] rounded-full bg-violet-300" />
          <span className="h-3 w-[2px] rounded-full bg-violet-400" />
        </span>
      </span>
    );

  return (
    <>
      <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
      <SourceBar
        className="mx-7 mt-4"
        icon={sourceIcon}
        label={conf.label}
        detail={fileName || '已上传文件'}
        meta={step1.selectedRewriteTemplateName ? `模板：${step1.selectedRewriteTemplateName}` : '不使用模板'}
        actions={
          <button
            type="button"
            onClick={() => { setFile(null); updateDraft(mode, { originalText: '', rewriteText: '', extractStatus: 'idle', rewriteStatus: 'idle', extractError: '', rewriteError: '' }); }}
            disabled={isBusy}
            className="flex h-8 shrink-0 items-center gap-1.5 rounded-lg px-3 text-[12px] font-bold text-slate-500 transition hover:bg-white hover:text-violet-600 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <RotateCw size={12} /> 重新上传
          </button>
        }
      />

      <div className="flex flex-1 min-h-0 px-7 py-4">
        {extracting || (rewriting && !draft.rewriteText.trim()) ? (
          <div className="flex flex-1 min-h-0 flex-col items-center justify-center rounded-2xl border border-violet-200 bg-white text-center ring-1 ring-violet-100">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-full border border-violet-100 bg-violet-50 text-violet-500">
              <Loader2 size={22} className="animate-spin" />
            </div>
            <div className="text-[14px] font-bold text-slate-700">{extracting ? `正在提取${conf.label}原文，请稍候…` : 'AI 正在仿写…'}</div>
            <div className="mt-1 text-[12px] text-slate-400">{extracting ? '提取完成后会自动按所选模板仿写' : '稍候即可在下方查看并编辑'}</div>
            {extracting ? (
              <UploadProgressCard
                progress={uploadProgress}
                title={`${conf.label}上传进度`}
                processingLabel="上传完成，正在提取原文"
                className="mt-5 w-full max-w-[520px]"
              />
            ) : null}
          </div>
        ) : extractFailed ? (
          <div className="flex flex-1 min-h-0 flex-col items-center justify-center rounded-2xl border border-rose-200 bg-rose-50/30 px-6 text-center">
            <div className="mb-3 flex h-14 w-14 items-center justify-center rounded-full border border-rose-200 bg-rose-50 text-rose-500">
              <AlertCircle size={22} />
            </div>
            <div className="text-[14px] font-black text-slate-800">提取失败</div>
            <div className="mt-1 max-w-[420px] text-[12px] text-slate-500">{draft.extractError || `${conf.label}转写失败，请重试或更换文件。`}</div>
            <button
              type="button"
              onClick={() => file && void launchExtract(file)}
              disabled={!file}
              className="mt-4 flex h-10 items-center gap-2 rounded-xl bg-gradient-to-r from-violet-500 to-purple-500 px-5 text-[13px] font-bold text-white shadow-lg shadow-violet-500/30 transition hover:-translate-y-0.5 disabled:opacity-50"
            >
              <RotateCw size={14} /> 重新提取
            </button>
          </div>
        ) : (
          <CopyEditor
            mode={mode}
            draft={draft}
            finalSource={step1.finalCopySource}
            busy={isBusy}
            onChangeOriginal={v => {
              updateDraft(mode, { originalText: v });
              updateStep1({ finalCopySource: `${mode}_original` });
            }}
            onChangeRewrite={v => {
              updateDraft(mode, { rewriteText: v });
              updateStep1({ finalCopySource: `${mode}_rewrite` });
            }}
            onSetFinal={source => updateStep1({ finalCopySource: source })}
            onRegenerate={() => void launchRewriteOnly()}
          />
        )}
      </div>
      </div>
      {uploadProgressModal}
    </>
  );
}
