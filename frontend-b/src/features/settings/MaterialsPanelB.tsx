import { useState, useEffect, useMemo, useRef } from 'react';
import {
  Image as ImageIcon, Plus, Trash2, Loader2, Upload, Film, RefreshCw, Sparkles, X,
} from 'lucide-react';
import { useToast } from '../feedback/ToastContext';
import ConfirmDialogB from '../feedback/ConfirmDialogB';
import ModalPortal from '../feedback/ModalPortal';
import {
  UploadProgressModal,
  createInitialUploadProgressFromSize,
  toUploadProgressView,
  type UploadProgressView,
} from '../feedback/UploadProgress';
import {
  listMaterialLibraries, createMaterialLibrary, deleteMaterialLibrary, clearMaterialLibrary,
  listMaterialsWithStats, uploadMaterial, analyzeMaterialTask, deleteMaterial,
  getGeneralSettings, resolveMaterialFileUrl,
  type GeneralSettings, type MaterialItem, type MaterialLimits, type MaterialStats,
} from '../../api/settings';
import { getTaskResult } from '../../api/extract';
import {
  MATERIAL_LIBRARY_MAX_ITEMS,
  MATERIAL_VIDEO_MAX_SECONDS,
  isMaterialLibraryFull,
  materialLibraryCountLabel,
  materialUploadErrorMessage,
  validateMaterialUploadSelection,
} from './materialUploadValidation';

type ParsedMaterial = {
  id: string;
  filename: string;
  description: string;
  status: 'ready' | 'analyzing' | 'failed' | 'pending' | 'unknown';
  statusLabel: string;
  duration: string;
  resolution: string;
  uploadedAt: string;
  keywords: string[];
  textOcr: string;
  qualityCheck: string;
  analysisModel: string;
  error: string;
};

function parseKeywords(value: string | undefined): string[] {
  if (!value) return [];
  try {
    const parsed = JSON.parse(value);
    if (Array.isArray(parsed)) return parsed.map(String).filter(Boolean);
  } catch { /* fall through */ }
  return value.split(/[、,，]/).map(s => s.trim()).filter(Boolean);
}

function formatMaterialDuration(value: string | undefined): string {
  const duration = String(value || '').trim();
  if (!duration || duration === '0s') return '';
  return /s$/i.test(duration) ? duration : `${duration}s`;
}

function mapMaterial(m: MaterialItem): ParsedMaterial {
  const id = m.material_id || m.id || '';
  const filename = m.filename || m.file_name || m.title || '未命名素材';
  const description = m.visual_description || m.description || '';
  const rawAnalysisStatus = (m.analysis_status || '').toLowerCase();
  const rawStatus = (m.status || rawAnalysisStatus).toLowerCase();
  let status: ParsedMaterial['status'] = 'unknown';
  let statusLabel = m.status || '未知';
  if (rawAnalysisStatus === 'completed' || rawStatus.includes('成功') || rawStatus.includes('已识别') || rawStatus.includes('已完成') || rawStatus.includes('success') || rawStatus.includes('completed') || rawStatus.includes('ready')) {
    status = 'ready'; statusLabel = '已识别';
  } else if (rawAnalysisStatus === 'analyzing' || rawStatus.includes('识别中') || rawStatus.includes('analyz') || rawStatus.includes('processing') || rawStatus.includes('running')) {
    status = 'analyzing'; statusLabel = '识别中';
  } else if (rawAnalysisStatus === 'failed' || rawStatus.includes('失败') || rawStatus.includes('fail') || rawStatus.includes('error')) {
    status = 'failed'; statusLabel = '识别失败';
  } else if (rawAnalysisStatus === 'pending' || rawStatus.includes('pending') || rawStatus.includes('待')) {
    status = 'pending'; statusLabel = '待识别';
  }
  return {
    id,
    filename,
    description,
    status,
    statusLabel,
    duration: formatMaterialDuration(m.duration),
    resolution: m.resolution || '',
    uploadedAt: m.uploaded_at ? m.uploaded_at.replace('T', ' ').slice(0, 19) : '',
    keywords: parseKeywords(m.keywords),
    textOcr: (m.text_ocr && m.text_ocr !== 'null') ? m.text_ocr : '',
    qualityCheck: m.quality_check || '',
    analysisModel: m.analysis_model || '',
    error: m.analysis_error || m.analysis_last_error || '',
  };
}

const VISION_PLATFORM_OPTIONS = [
  { key: 'youyun', label: '优云 glm-5.3-flash' },
];

const SELECT_CHEVRON = {
  backgroundImage: "url(\"data:image/svg+xml;charset=UTF-8,%3csvg xmlns='http://www.w3.org/2000/svg' fill='none' viewBox='0 0 24 24' stroke='%2394a3b8' stroke-width='2'%3e%3cpath stroke-linecap='round' stroke-linejoin='round' d='M19 9l-7 7-7-7'/%3e%3c/svg%3e\")",
  backgroundRepeat: 'no-repeat',
  backgroundPosition: 'right 8px center',
  backgroundSize: '14px',
} as const;

function statusBadgeClass(status: ParsedMaterial['status']): string {
  if (status === 'ready') return 'bg-emerald-50 text-emerald-700 border-emerald-200';
  if (status === 'analyzing') return 'bg-blue-50 text-blue-700 border-blue-200';
  if (status === 'failed') return 'bg-rose-50 text-rose-700 border-rose-200';
  if (status === 'pending') return 'bg-amber-50 text-amber-700 border-amber-200';
  return 'bg-slate-100 text-slate-600 border-slate-200';
}

type MaterialsPanelBProps = {
  onBusyChange?: (busy: boolean, detail?: string) => void;
};

export default function MaterialsPanelB({ onBusyChange }: MaterialsPanelBProps) {
  const { showSuccess, showError } = useToast();
  const [loadingLibs, setLoadingLibs] = useState(true);
  const [libs, setLibs] = useState<string[]>([]);
  const [activeLib, setActiveLib] = useState<string>('');
  const [newLibName, setNewLibName] = useState('');
  const [creatingLib, setCreatingLib] = useState(false);

  const [materials, setMaterials] = useState<MaterialItem[]>([]);
  const [materialsLib, setMaterialsLib] = useState<string>('');
  const [serverMaterialStats, setServerMaterialStats] = useState<MaterialStats | null>(null);
  const [serverMaterialLimits, setServerMaterialLimits] = useState<MaterialLimits | null>(null);
  const [loadingMats, setLoadingMats] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<UploadProgressView | null>(null);
  const [busyId, setBusyId] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);
  const loadMaterialsSeqRef = useRef(0);

  const [analyzingTasks, setAnalyzingTasks] = useState<Record<string, string>>({});
  const [visionPlatform, setVisionPlatform] = useState<string>('');
  const [generalConfig, setGeneralConfig] = useState<GeneralSettings | null>(null);

  // 当前视觉平台对应的 api_key + model（用于 analyze 调用）
  const activeVisionConfig = generalConfig?.vision_configs?.[visionPlatform];
  const activeVisionLabel = VISION_PLATFORM_OPTIONS.find(o => o.key === visionPlatform)?.label || visionPlatform;

  const [pendingDeleteLib, setPendingDeleteLib] = useState<string | null>(null);
  const [pendingDeleteMat, setPendingDeleteMat] = useState<string | null>(null);
  const [pendingClearLib, setPendingClearLib] = useState<string | null>(null);
  const [previewMaterial, setPreviewMaterial] = useState<ParsedMaterial | null>(null);

  const currentMaterials = materialsLib === activeLib ? materials : [];
  const currentServerStats = materialsLib === activeLib ? serverMaterialStats : null;
  const currentServerLimits = materialsLib === activeLib ? serverMaterialLimits : null;
  const parsedMaterials = useMemo(() => currentMaterials.map(mapMaterial), [currentMaterials]);
  const analyzingCount = useMemo(() => Object.keys(analyzingTasks).length, [analyzingTasks]);
  const materialStats = useMemo(() => ({
    total: currentServerStats?.total ?? parsedMaterials.length,
    ready: currentServerStats?.completed ?? parsedMaterials.filter(m => m.status === 'ready').length,
    failed: currentServerStats?.failed ?? parsedMaterials.filter(m => m.status === 'failed').length,
  }), [currentServerStats, parsedMaterials]);
  const materialLimit = currentServerLimits?.maxCount ?? MATERIAL_LIBRARY_MAX_ITEMS;
  const currentMaterialCount = currentServerLimits?.currentCount ?? materialStats.total;
  const materialDurationLimit = currentServerLimits?.maxDurationSeconds ?? MATERIAL_VIDEO_MAX_SECONDS;
  const materialLibraryFull = isMaterialLibraryFull(currentMaterialCount, materialLimit);

  useEffect(() => {
    void loadLibraries();
    void loadVisionDefault();
  }, []);

  useEffect(() => {
    setPreviewMaterial(null);
    if (activeLib) {
      setMaterials([]);
      setMaterialsLib('');
      setServerMaterialStats(null);
      setServerMaterialLimits(null);
      void loadMaterials(activeLib);
    }
    else {
      loadMaterialsSeqRef.current += 1;
      setLoadingMats(false);
      setMaterials([]);
      setMaterialsLib('');
      setServerMaterialStats(null);
      setServerMaterialLimits(null);
    }
  }, [activeLib]);

  useEffect(() => {
    if (!previewMaterial) return;
    const handleKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setPreviewMaterial(null);
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [previewMaterial]);

  useEffect(() => {
    const busy = uploading || analyzingCount > 0 || !!busyId;
    const detail = uploading
      ? '正在上传素材并提交识别任务，请稍候...'
      : analyzingCount > 0
        ? `正在识别 ${analyzingCount} 个画中画素材，请稍候...`
        : busyId
          ? '正在处理素材，请稍候...'
          : '正在处理画中画素材，请稍候...';
    onBusyChange?.(busy, detail);
  }, [analyzingCount, busyId, onBusyChange, uploading]);

  const loadLibraries = async () => {
    setLoadingLibs(true);
    try {
      const data = await listMaterialLibraries();
      setLibs(data);
      if (data.length > 0 && !activeLib) {
        setActiveLib(data[0]);
      } else if (activeLib && !data.includes(activeLib)) {
        setActiveLib(data[0] ?? '');
      }
    } catch (error: any) {
      showError(`加载素材库失败: ${error.message}`);
    } finally {
      setLoadingLibs(false);
    }
  };

  const loadVisionDefault = async () => {
    try {
      const settings = await getGeneralSettings();
      setGeneralConfig(settings);
      setVisionPlatform(settings.vision_platform || 'youyun');
    } catch {
      setVisionPlatform('youyun');
    }
  };

  const loadMaterials = async (libName: string) => {
    const seq = ++loadMaterialsSeqRef.current;
    setLoadingMats(true);
    try {
      const data = await listMaterialsWithStats(libName);
      if (seq !== loadMaterialsSeqRef.current) return;
      setMaterials(data.materials);
      setMaterialsLib(libName);
      setServerMaterialStats(data.stats);
      setServerMaterialLimits(data.limits);
    } catch (error: any) {
      if (seq !== loadMaterialsSeqRef.current) return;
      showError(`加载素材失败: ${error.message}`);
    } finally {
      if (seq === loadMaterialsSeqRef.current) {
        setLoadingMats(false);
      }
    }
  };

  const handleCreateLibrary = async () => {
    if (!newLibName.trim()) return;
    setCreatingLib(true);
    try {
      await createMaterialLibrary(newLibName);
      showSuccess('素材库创建成功');
      const name = newLibName;
      setNewLibName('');
      await loadLibraries();
      setActiveLib(name);
    } catch (error: any) {
      showError(`创建失败: ${error.message}`);
    } finally {
      setCreatingLib(false);
    }
  };

  const requestDeleteLibrary = (name: string) => setPendingDeleteLib(name);
  const confirmDeleteLibrary = async () => {
    const name = pendingDeleteLib;
    if (!name) return;
    try {
      await deleteMaterialLibrary(name);
      showSuccess('删除成功');
      await loadLibraries();
      if (activeLib === name) setActiveLib('');
    } catch (error: any) {
      showError(`删除失败: ${error.message}`);
    } finally {
      setPendingDeleteLib(null);
    }
  };

  const requestClearLibrary = () => {
    if (activeLib) setPendingClearLib(activeLib);
  };
  const confirmClearLibrary = async () => {
    const name = pendingClearLib;
    if (!name) return;
    try {
      await clearMaterialLibrary(name);
      showSuccess('已清空当前库');
      setPreviewMaterial(null);
      setAnalyzingTasks({});
      await loadMaterials(name);
    } catch (error: any) {
      showError(`清空失败: ${error.message}`);
    } finally {
      setPendingClearLib(null);
    }
  };

  const handleUploadClick = () => {
    if (!activeLib) {
      showError('请先选择或新建素材库');
      return;
    }
    if (materialLibraryFull) {
      showError(`当前素材库已有 ${currentMaterialCount} 个视频，已达到 ${materialLimit} 个上限。请先删除不需要的素材后再上传。`);
      return;
    }
    fileInputRef.current?.click();
  };

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    if (!e.target.files?.length || !activeLib) return;
    const files = Array.from(e.target.files);
    setUploading(true);
    let uploaded = 0;
    let analyzed = 0;
    const failedItems: string[] = [];
    const nextTasks: Record<string, string> = {};
    try {
      const validation = await validateMaterialUploadSelection(files, currentMaterialCount, {
        maxCount: materialLimit,
        maxDurationSeconds: materialDurationLimit,
      });
      if (!validation.ok) {
        showError(validation.message);
        return;
      }
      for (const file of files) {
        try {
          // 1. 上传
          setUploadProgress(createInitialUploadProgressFromSize(file.size));
          const result = await uploadMaterial(activeLib, file, {
            onUploadProgress: (progress) => setUploadProgress(toUploadProgressView(progress)),
            silentError: true,
          });
          const matId = String(result.material?.material_id ?? result.material?.id ?? '').trim();
          if (!matId) continue;
          uploaded += 1;
          // 2. 上传后提交异步识别任务，避免长时间阻塞页面请求
          try {
            const task = await analyzeMaterialTask(activeLib, matId, {
              platform: visionPlatform,
              api_key: activeVisionConfig?.api_key,
              model: activeVisionConfig?.model,
            });
            nextTasks[matId] = task.task_id;
            analyzed += 1;
          } catch (err: any) {
            failedItems.push(`${file.name}: ${err.message || '识别失败'}`);
          }
        } catch (err: unknown) {
          failedItems.push(`${file.name}: ${materialUploadErrorMessage(err, '上传失败')}`);
        }
      }
      if (failedItems.length && uploaded === 0) {
        showError(`上传失败 ${failedItems.length} 个：${failedItems.join('；')}`);
      } else if (failedItems.length) {
        showError(`成功上传 ${uploaded} 个素材，并通过 ${activeVisionLabel} 自动识别 ${analyzed} 个。失败 ${failedItems.length} 个：${failedItems.join('；')}`);
      } else {
        showSuccess(`成功上传 ${uploaded} 个素材，并通过 ${activeVisionLabel} 自动识别 ${analyzed} 个。识别任务已提交，完成后会自动刷新。`);
      }
      if (Object.keys(nextTasks).length) {
        setAnalyzingTasks(cur => ({ ...cur, ...nextTasks }));
      }
      await loadMaterials(activeLib);
    } finally {
      setUploading(false);
      setUploadProgress(null);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  const handleAnalyze = async (materialId: string) => {
    if (!activeLib) return;
    try {
      const res = await analyzeMaterialTask(activeLib, materialId, {
        platform: visionPlatform,
        api_key: activeVisionConfig?.api_key,
        model: activeVisionConfig?.model,
      });
      setAnalyzingTasks(cur => ({ ...cur, [materialId]: res.task_id }));
      showSuccess('开始重新解析');
    } catch (error: any) {
      showError(`触发解析失败: ${error.message}`);
    }
  };

  // 轮询 analyzing tasks
  useEffect(() => {
    const ids = Object.entries(analyzingTasks);
    if (!ids.length) return;
    let cancelled = false;
    const timer = setInterval(async () => {
      for (const [matId, taskId] of ids) {
        try {
          const task = await getTaskResult<{ success: boolean; message?: string }>(taskId);
          if (cancelled) return;
          if (task.status === 'pending' || task.status === 'running') continue;
          setAnalyzingTasks(cur => {
            const { [matId]: _, ...rest } = cur;
            return rest;
          });
          if (task.status === 'completed') showSuccess('解析完成');
          else showError(`解析失败: ${task.error || '未知错误'}`);
          if (activeLib) await loadMaterials(activeLib);
        } catch {
          /* ignore */
        }
      }
    }, 2500);
    return () => { cancelled = true; clearInterval(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [analyzingTasks, activeLib]);

  const requestDeleteMaterial = (id: string) => setPendingDeleteMat(id);
  const confirmDeleteMaterial = async () => {
    const id = pendingDeleteMat;
    if (!id || !activeLib) return;
    const deletedMaterial = materials.find(m => (m.material_id ?? m.id) === id);
    const deletedStatus = deletedMaterial ? mapMaterial(deletedMaterial).status : 'unknown';
    setBusyId(id);
    try {
      await deleteMaterial(activeLib, id);
      showSuccess('删除素材成功');
      setMaterials(cur => cur.filter(m => (m.material_id ?? m.id) !== id));
      setServerMaterialLimits(cur => cur ? {
        ...cur,
        currentCount: Math.max(0, cur.currentCount - 1),
        remaining: Math.min(cur.maxCount, cur.remaining + 1),
      } : cur);
      setServerMaterialStats(cur => {
        if (!cur) return cur;
        const next = { ...cur, total: Math.max(0, cur.total - 1) };
        if (deletedStatus === 'ready') next.completed = Math.max(0, next.completed - 1);
        else if (deletedStatus === 'failed') next.failed = Math.max(0, next.failed - 1);
        else if (deletedStatus === 'pending') next.pending = Math.max(0, next.pending - 1);
        else if (deletedStatus === 'analyzing') next.analyzing = Math.max(0, next.analyzing - 1);
        else next.unknown = Math.max(0, next.unknown - 1);
        return next;
      });
    } catch (error: any) {
      showError(`删除素材失败: ${error.message}`);
    } finally {
      setBusyId('');
      setPendingDeleteMat(null);
    }
  };

  return (
    <div className="flex-1 min-h-0 flex flex-col animate-fade-in-up">
      {/* Section header */}
      <div className="flex shrink-0 justify-between items-start mb-6 pb-4 border-b border-slate-200">
        <div>
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <Film size={20} className="mr-2.5 text-violet-600" /> 画中画素材库
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">
            每个库最多 {materialLimit} 个视频；单个 MP4/MOV 不超过 {materialDurationLimit} 秒、200MB
          </p>
        </div>
      </div>

      <input
        type="file"
        ref={fileInputRef}
        className="hidden"
        accept="video/mp4,video/quicktime,.mp4,.mov"
        multiple
        onChange={handleFileChange}
      />

      <div className="flex flex-1 gap-5 min-h-0 overflow-hidden">
        {/* 左：素材库列表（B 风格） */}
        <div className="w-60 min-h-0 shrink-0 flex flex-col bg-slate-50/70 rounded-2xl border border-slate-200/70 p-4">
          <div className="flex items-center justify-between mb-3">
            <h4 className="text-xs font-bold text-slate-500 uppercase tracking-wider">素材库</h4>
          </div>
          <div className="flex gap-2 mb-4">
            <input
              type="text"
              value={newLibName}
              onChange={e => setNewLibName(e.target.value)}
              placeholder="新建库名称"
              className="flex-1 bg-white border border-slate-200 rounded-lg px-3 py-2 text-xs text-slate-700 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition"
              onKeyDown={e => e.key === 'Enter' && handleCreateLibrary()}
            />
            <button
              onClick={handleCreateLibrary}
              disabled={creatingLib || !newLibName.trim()}
              className="shrink-0 flex items-center justify-center w-9 h-9 rounded-lg bg-violet-50 text-violet-600 hover:bg-violet-100 transition disabled:opacity-50"
              title="新建库"
            >
              {creatingLib ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />}
            </button>
          </div>

          <div className="flex-1 min-h-0 overflow-y-auto space-y-1 custom-scrollbar pr-1.5">
            {loadingLibs ? (
              <div className="flex justify-center py-4"><Loader2 size={18} className="animate-spin text-violet-400" /></div>
            ) : libs.length === 0 ? (
              <div className="text-xs text-slate-400 text-center py-6">暂无素材库</div>
            ) : libs.map(lib => (
              <div key={lib} className="group relative">
                <button
                  onClick={() => setActiveLib(lib)}
                  className={`w-full text-left px-3 py-2.5 rounded-lg text-xs font-bold transition border ${
                    activeLib === lib
                      ? 'bg-white border-violet-300 text-violet-700 shadow-sm'
                      : 'bg-white/60 border-transparent text-slate-600 hover:bg-white hover:border-slate-200'
                  }`}
                >
                  {lib}
                </button>
                <button
                  onClick={(e) => { e.stopPropagation(); requestDeleteLibrary(lib); }}
                  className="absolute right-2 top-1/2 -translate-y-1/2 p-1 rounded text-rose-400 hover:text-rose-600 hover:bg-rose-50 opacity-0 group-hover:opacity-100 transition"
                  title="删除库"
                >
                  <Trash2 size={12} />
                </button>
              </div>
            ))}
          </div>
          {activeLib && (
            <div className="mt-4 border-t border-slate-200/70 pt-3">
              <div className="mb-2 grid grid-cols-3 gap-1 text-center">
                <div className="rounded-lg bg-white px-2 py-1.5 border border-slate-100">
                  <div className={`text-sm font-black ${materialLibraryFull ? 'text-rose-600' : 'text-slate-700'}`}>
                    {materialLibraryCountLabel(currentMaterialCount, materialLimit)}
                  </div>
                  <div className="text-[10px] text-slate-400">素材容量</div>
                </div>
                <div className="rounded-lg bg-white px-2 py-1.5 border border-emerald-100">
                  <div className="text-sm font-black text-emerald-600">{materialStats.ready}</div>
                  <div className="text-[10px] text-slate-400">已识别</div>
                </div>
                <div className="rounded-lg bg-white px-2 py-1.5 border border-rose-100">
                  <div className="text-sm font-black text-rose-500">{materialStats.failed}</div>
                  <div className="text-[10px] text-slate-400">失败</div>
                </div>
              </div>
              <button
                onClick={requestClearLibrary}
                disabled={!libs.includes(activeLib) || materialStats.total === 0}
                className="w-full rounded-lg border border-transparent px-3 py-2 text-xs font-bold text-rose-500 transition hover:border-rose-100 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-40"
              >
                清空当前库
              </button>
            </div>
          )}
        </div>

        {/* 右：素材网格（B 风格） */}
        <div className="flex-1 min-h-0 flex flex-col overflow-hidden bg-slate-50/70 rounded-2xl border border-slate-200/70 p-5 min-w-0">
          <div className="flex shrink-0 justify-between items-center mb-4 gap-2">
            <h4 className="text-sm font-bold text-slate-800 truncate">
              {activeLib ? (
                <>
                  素材列表 <span className="ml-1.5 text-slate-400 font-mono text-xs">[{activeLib}]</span>
                  <span className={`ml-2 text-xs font-mono ${materialLibraryFull ? 'text-rose-500' : 'text-slate-400'}`}>
                    {materialLibraryCountLabel(currentMaterialCount, materialLimit)}
                  </span>
                </>
              ) : '请选择素材库'}
            </h4>
            <div className="flex gap-2 shrink-0 items-center">
              {/* 识别平台（B 风格紧凑 select，不是 A 的粉紫渐变 pill 条） */}
              <select
                value={visionPlatform}
                onChange={e => setVisionPlatform(e.target.value)}
                title="识别平台"
                className="bg-white border border-slate-200 rounded-lg px-2.5 py-1.5 text-xs font-semibold text-slate-600 outline-none focus:border-violet-400 transition appearance-none cursor-pointer pr-7"
                style={SELECT_CHEVRON}
              >
                {VISION_PLATFORM_OPTIONS.map(opt => (
                  <option key={opt.key} value={opt.key}>识别平台：{opt.label}</option>
                ))}
              </select>
              <button
                onClick={() => activeLib && loadMaterials(activeLib)}
                disabled={!activeLib || loadingMats}
                title="刷新列表"
                className="px-3 py-1.5 rounded-lg text-xs font-bold bg-white border border-slate-200 hover:border-slate-300 text-slate-600 transition flex items-center disabled:opacity-50"
              >
                <RefreshCw size={12} className={`mr-1.5 ${loadingMats ? 'animate-spin' : ''}`} />
                刷新
              </button>
              <button
                onClick={handleUploadClick}
                disabled={!activeLib || uploading || materialLibraryFull}
                title={materialLibraryFull ? `当前素材库已达到 ${materialLimit} 个上限` : '上传素材'}
                className="px-4 py-1.5 rounded-lg text-xs font-bold text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 shadow-sm transition flex items-center disabled:opacity-50"
              >
                {uploading ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Upload size={12} className="mr-1.5" />}
                {uploading ? '上传中' : materialLibraryFull ? '容量已满' : '上传素材'}
              </button>
            </div>
          </div>

          <div className={`${parsedMaterials.length > 0 ? 'flex-1 min-h-0' : 'h-[360px]'} overflow-y-auto custom-scrollbar pr-2`}>
            {!activeLib ? (
              <div className="flex flex-col items-center justify-center h-full text-slate-400">
                <Film size={40} className="mb-3 opacity-40" />
                <p className="text-sm">请先在左侧选择或新建素材库</p>
              </div>
            ) : loadingMats ? (
              <div className="flex flex-col items-center justify-center h-full text-slate-400">
                <Loader2 size={28} className="animate-spin mb-3 text-violet-500" />
                <p className="text-sm">正在加载...</p>
              </div>
            ) : parsedMaterials.length === 0 ? (
              <div className="flex flex-col items-center justify-center h-full text-slate-400">
                <ImageIcon size={40} className="mb-3 opacity-40" />
                <p className="text-sm">当前素材库为空，请上传视频素材</p>
                <p className="text-xs mt-1 text-slate-400">支持 MP4 / MOV，可一次选多个</p>
              </div>
            ) : (
              <div className="grid grid-cols-1 xl:grid-cols-2 gap-4">
                {parsedMaterials.map(m => (
                  <div key={m.id} className="bg-white rounded-xl overflow-hidden border border-slate-200 hover:border-violet-200 hover:shadow-sm transition group relative">
                    <div className="relative aspect-video bg-slate-100">
                      <div className="absolute inset-0 z-0 flex items-center justify-center text-slate-300">
                        <ImageIcon size={32} />
                      </div>
                      <video
                        src={resolveMaterialFileUrl(activeLib, m.id)}
                        muted
                        playsInline
                        preload="metadata"
                        className="relative z-10 h-full w-full object-cover"
                        onMouseEnter={e => { void e.currentTarget.play().catch(() => undefined); }}
                        onMouseLeave={e => {
                          e.currentTarget.pause();
                          try {
                            e.currentTarget.currentTime = 0;
                          } catch {
                            /* ignore media seek edge cases */
                          }
                        }}
                      />
                      <div className="pointer-events-none absolute inset-0 z-20 bg-gradient-to-t from-slate-950/45 via-transparent to-transparent" />
                      <span className={`pointer-events-none absolute left-3 top-3 z-30 inline-flex items-center text-[10px] px-2 py-0.5 rounded-full border font-bold shadow-sm ${statusBadgeClass(m.status)}`}>
                        {m.statusLabel}
                      </span>
                      <button
                        type="button"
                        onClick={() => setPreviewMaterial(m)}
                        className="absolute bottom-3 right-3 z-30 rounded-lg bg-white/90 px-2.5 py-1 text-xs font-bold text-slate-700 opacity-0 shadow-sm transition hover:bg-white group-hover:opacity-100"
                      >
                        预览
                      </button>
                    </div>
                    <div className="p-4 flex flex-col gap-3">
                      <div>
                        <div className="truncate font-bold text-sm text-slate-800" title={m.filename}>
                          {m.filename}
                        </div>
                        {m.uploadedAt && <div className="mt-1 text-[10px] text-slate-400">{m.uploadedAt}</div>}
                      </div>

                      <div className="flex flex-wrap gap-1.5 text-xs text-slate-500">
                        {m.duration && <span className="rounded-full bg-slate-100 px-2 py-0.5">{m.duration}</span>}
                        {m.resolution && <span className="rounded-full bg-slate-100 px-2 py-0.5">{m.resolution}</span>}
                        {m.analysisModel && <span className="rounded-full border border-blue-100 bg-blue-50 px-2 py-0.5 text-blue-600">模型：{m.analysisModel}</span>}
                        {m.qualityCheck && <span className="rounded-full border border-emerald-100 bg-emerald-50 px-2 py-0.5 text-emerald-600">质量：{m.qualityCheck}</span>}
                      </div>

                      <div>
                        <div className="mb-1.5 text-[10px] font-bold text-slate-500">关键词</div>
                        {m.keywords.length > 0 ? (
                          <div className="flex flex-wrap gap-1">
                            {m.keywords.slice(0, 8).map(k => (
                              <span key={k} className="rounded bg-violet-50 px-1.5 py-0.5 text-[10px] text-violet-600 border border-violet-100">{k}</span>
                            ))}
                          </div>
                        ) : (
                          <div className="text-xs text-slate-400">
                            {m.status === 'analyzing' ? '识别完成后会生成关键词' : '暂无关键词'}
                          </div>
                        )}
                      </div>

                      <details className="rounded-lg border border-slate-100 bg-slate-50/80 px-3 py-2 text-xs text-slate-600 open:bg-white">
                        <summary className="cursor-pointer select-none font-bold text-slate-500">识别详情</summary>
                        <div className="mt-2 space-y-2">
                          <div>
                            <div className="mb-1 text-[10px] font-bold text-slate-400">画面描述</div>
                            <div className="leading-5 text-slate-600">
                              {m.description || <span className="text-slate-400 italic">{m.status === 'analyzing' ? '视觉模型正在解析画面...' : '暂无画面描述'}</span>}
                            </div>
                          </div>
                          {m.textOcr && (
                            <div>
                              <div className="mb-1 text-[10px] font-bold text-slate-400">画面文字</div>
                              <div className="leading-5 text-slate-600">{m.textOcr}</div>
                            </div>
                          )}
                          {m.error && (
                            <div>
                              <div className="mb-1 text-[10px] font-bold text-rose-600">失败原因</div>
                              <div className="break-words leading-5 text-rose-600">{m.error}</div>
                            </div>
                          )}
                        </div>
                      </details>

                      <div className="flex items-center justify-end gap-1.5 border-t border-slate-100 pt-3">
                        <button
                          onClick={() => void handleAnalyze(m.id)}
                          disabled={!!analyzingTasks[m.id]}
                          className="flex items-center rounded-lg bg-violet-50 px-2.5 py-1 text-xs font-bold text-violet-600 transition hover:bg-violet-100 disabled:opacity-50"
                        >
                          {analyzingTasks[m.id]
                            ? <><Loader2 size={11} className="animate-spin mr-1" />识别中</>
                            : <><Sparkles size={11} className="mr-1" />重新解析</>}
                        </button>
                        <button
                          onClick={() => requestDeleteMaterial(m.id)}
                          disabled={busyId === m.id}
                          className="rounded-lg p-1.5 text-rose-400 transition hover:bg-rose-50 hover:text-rose-600 disabled:opacity-50"
                          title="删除素材"
                        >
                          {busyId === m.id ? <Loader2 size={12} className="animate-spin" /> : <Trash2 size={12} />}
                        </button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {previewMaterial && activeLib && (
        <ModalPortal>
          <div
            className="fixed inset-0 z-[120] flex items-center justify-center bg-black/45 px-4 py-6 backdrop-blur-sm"
            onClick={() => setPreviewMaterial(null)}
          >
            <div
              className="flex max-h-[92vh] w-full max-w-[920px] flex-col overflow-hidden rounded-[2rem] border border-white/60 bg-white text-slate-900 shadow-2xl"
              onClick={(event) => event.stopPropagation()}
            >
              <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-6 py-5">
                <div className="min-w-0">
                  <div className="flex items-center gap-2">
                    <h3 className="truncate text-lg font-extrabold tracking-tight text-slate-900" title={previewMaterial.filename}>
                      {previewMaterial.filename}
                    </h3>
                    <span className={`shrink-0 inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] font-bold ${statusBadgeClass(previewMaterial.status)}`}>
                      {previewMaterial.statusLabel}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-slate-500">
                    {previewMaterial.duration && <span className="rounded-full bg-slate-100 px-2 py-0.5">{previewMaterial.duration}</span>}
                    {previewMaterial.resolution && <span className="rounded-full bg-slate-100 px-2 py-0.5">{previewMaterial.resolution}</span>}
                    {previewMaterial.analysisModel && <span className="rounded-full border border-blue-100 bg-blue-50 px-2 py-0.5 text-blue-600">模型：{previewMaterial.analysisModel}</span>}
                    {previewMaterial.uploadedAt && <span className="rounded-full bg-slate-100 px-2 py-0.5">{previewMaterial.uploadedAt}</span>}
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setPreviewMaterial(null)}
                  className="shrink-0 rounded-xl border border-slate-200 bg-white p-2 text-slate-500 transition hover:border-slate-300 hover:bg-slate-50 hover:text-slate-800"
                  title="关闭预览"
                >
                  <X size={16} />
                </button>
              </div>

              <div className="bg-slate-950 px-5 py-5">
                <video
                  src={resolveMaterialFileUrl(activeLib, previewMaterial.id)}
                  controls
                  autoPlay
                  playsInline
                  className="mx-auto max-h-[58vh] w-full rounded-2xl bg-black object-contain shadow-2xl"
                />
              </div>

              <div className="flex flex-col gap-3 border-t border-slate-100 px-6 py-5 md:flex-row md:items-center md:justify-between">
                <div className="min-w-0 text-xs text-slate-500">
                  {previewMaterial.keywords.length > 0 ? (
                    <div className="flex flex-wrap gap-1">
                      {previewMaterial.keywords.slice(0, 8).map(k => (
                        <span key={k} className="rounded bg-violet-50 px-1.5 py-0.5 text-[10px] text-violet-600 border border-violet-100">{k}</span>
                      ))}
                    </div>
                  ) : (
                    <span>暂无关键词</span>
                  )}
                </div>
                <div className="flex shrink-0 items-center justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => {
                      const id = previewMaterial.id;
                      setPreviewMaterial(null);
                      void handleAnalyze(id);
                    }}
                    disabled={!!analyzingTasks[previewMaterial.id]}
                    className="inline-flex items-center rounded-xl bg-violet-50 px-3 py-2 text-xs font-bold text-violet-600 transition hover:bg-violet-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {analyzingTasks[previewMaterial.id]
                      ? <><Loader2 size={13} className="mr-1.5 animate-spin" />识别中</>
                      : <><Sparkles size={13} className="mr-1.5" />重新解析</>}
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      const id = previewMaterial.id;
                      setPreviewMaterial(null);
                      requestDeleteMaterial(id);
                    }}
                    disabled={busyId === previewMaterial.id}
                    className="inline-flex items-center rounded-xl bg-rose-50 px-3 py-2 text-xs font-bold text-rose-500 transition hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    {busyId === previewMaterial.id ? <Loader2 size={13} className="mr-1.5 animate-spin" /> : <Trash2 size={13} className="mr-1.5" />}
                    删除
                  </button>
                </div>
              </div>
            </div>
          </div>
        </ModalPortal>
      )}

      <ConfirmDialogB
        open={pendingDeleteLib !== null}
        title="删除素材库"
        description={
          <>
            确定要删除素材库 <span className="font-bold text-slate-700">"{pendingDeleteLib}"</span> 吗？
            <br />
            该操作不可恢复，库内所有素材都会被一并清除。
          </>
        }
        confirmLabel="删除"
        tone="danger"
        onConfirm={confirmDeleteLibrary}
        onCancel={() => setPendingDeleteLib(null)}
      />

      <ConfirmDialogB
        open={pendingClearLib !== null}
        title="清空当前库"
        description={
          <>
            确定清空 <span className="font-bold text-slate-700">"{pendingClearLib}"</span> 吗？
            <br />
            库内素材和识别结果都会一起删除，不可恢复。
          </>
        }
        confirmLabel="确认清空"
        tone="danger"
        onConfirm={confirmClearLibrary}
        onCancel={() => setPendingClearLib(null)}
      />

      <ConfirmDialogB
        open={pendingDeleteMat !== null}
        title="删除素材"
        description="确定删除该素材吗？该操作不可恢复。"
        confirmLabel="删除"
        tone="danger"
        onConfirm={confirmDeleteMaterial}
        onCancel={() => setPendingDeleteMat(null)}
      />
      <UploadProgressModal
        open={Boolean(uploadProgress)}
        progress={uploadProgress}
        title="正在上传素材"
        description="素材正在传输到服务器，请保持页面打开。"
        processingTitle="正在保存素材"
        processingDescription="上传完成，后端正在保存并准备分析。"
      />
    </div>
  );
}
