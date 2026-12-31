import { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Save, Globe, Cpu, Key, Link as LinkIcon, Loader2, Server, Sliders, Eye, EyeOff, RefreshCw,
} from 'lucide-react';
import {
  getGeneralSettings,
  saveGeneralSettings,
  testTextConnection,
  testVisionConnection,
  type GeneralSettings,
} from '../../api/settings';
import { useBackendHealth } from '../backend/BackendHealthContext';
import { useToast } from '../feedback/ToastContext';
import BackendDataUnavailable from './BackendDataUnavailable';

type Props = {
  onDirtyChange?: (dirty: boolean) => void;
};

export default function GeneralSettingsPanelB({ onDirtyChange }: Props) {
  const { showSuccess, showError } = useToast();
  const { backendReady } = useBackendHealth();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testingText, setTestingText] = useState(false);
  const [testingVision, setTestingVision] = useState(false);
  const [showTextApiKey, setShowTextApiKey] = useState(false);
  const [showVisionApiKey, setShowVisionApiKey] = useState(false);
  const [config, setConfig] = useState<GeneralSettings | null>(null);
  const [savedSnapshot, setSavedSnapshot] = useState<string>('');
  const [loadError, setLoadError] = useState('');

  const dirty = useMemo(() => {
    if (!config) return false;
    return JSON.stringify(config) !== savedSnapshot;
  }, [config, savedSnapshot]);

  useEffect(() => { onDirtyChange?.(dirty); }, [dirty, onDirtyChange]);

  const loadSettings = useCallback(async () => {
    if (backendReady !== true) {
      setLoading(false);
      return;
    }

    try {
      setLoading(true);
      setLoadError('');
      const data = await getGeneralSettings();
      setConfig(data);
      setSavedSnapshot(JSON.stringify(data));
    } catch (error: any) {
      const message = error.message || '加载配置失败';
      setLoadError(message);
      showError(message);
    } finally {
      setLoading(false);
    }
  }, [backendReady, showError]);

  useEffect(() => {
    void loadSettings();
  }, [loadSettings]);

  const handleSave = async () => {
    if (!config) return;
    try {
      setSaving(true);
      await saveGeneralSettings(config);
      setSavedSnapshot(JSON.stringify(config));
      showSuccess('全局配置已保存');
    } catch (error: any) {
      showError(error.message || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleTestText = async () => {
    if (!config) return;
    const currentPlatform = config.text_platform;
    const currentConfig = config.text_configs[currentPlatform];
    if (!currentConfig) {
      showError('尚未配置该平台的参数');
      return;
    }
    try {
      setTestingText(true);
      const res = await testTextConnection({
        platform: currentPlatform,
        api_key: currentConfig.api_key,
        base_url: currentConfig.base_url,
      });
      if (res.success) showSuccess(res.message || '文本大模型连接测试成功');
      else showError(res.message || '测试失败');
    } catch (error: any) {
      showError(error.message || '测试出错');
    } finally {
      setTestingText(false);
    }
  };

  const handleTestVision = async () => {
    if (!config) return;
    const currentPlatform = config.vision_platform;
    const currentConfig = config.vision_configs[currentPlatform];
    if (!currentConfig) {
      showError('尚未配置该平台的参数');
      return;
    }
    try {
      setTestingVision(true);
      const res = await testVisionConnection({
        platform: currentPlatform,
        api_key: currentConfig.api_key,
        base_url: currentConfig.base_url,
        model: currentConfig.model,
      });
      if (res.success) showSuccess(res.message || '视觉大模型连接测试成功');
      else showError(res.message || '测试失败');
    } catch (error: any) {
      showError(error.message || '测试出错');
    } finally {
      setTestingVision(false);
    }
  };

  const updateTextConfig = (field: string, value: string) => {
    if (!config) return;
    const platform = config.text_platform;
    setConfig({
      ...config,
      text_configs: {
        ...config.text_configs,
        [platform]: {
          ...(config.text_configs[platform] || { api_key: '', base_url: '', default_model: '' }),
          [field]: value,
        },
      },
    });
  };

  const updateVisionConfig = (field: string, value: string) => {
    if (!config) return;
    const platform = config.vision_platform;
    setConfig({
      ...config,
      vision_configs: {
        ...config.vision_configs,
        [platform]: {
          ...(config.vision_configs[platform] || { api_key: '', base_url: '', model: '' }),
          [field]: value,
        },
      },
    });
  };

  if (loading) {
    return (
      <div className="h-full flex items-center justify-center w-full min-h-[400px]">
        <div className="flex flex-col items-center">
          <Loader2 size={40} className="animate-spin text-violet-500 mb-4" />
          <p className="text-slate-500 font-bold tracking-wide">正在加载全局配置参数...</p>
        </div>
      </div>
    );
  }

  if (backendReady === false && !config) {
    return <BackendDataUnavailable sectionLabel="核心模型设置" />;
  }

  if (backendReady !== true && !config) {
    return (
      <div className="h-full flex items-center justify-center w-full min-h-[400px]">
        <div className="flex flex-col items-center">
          <Loader2 size={40} className="animate-spin text-violet-500 mb-4" />
          <p className="text-slate-500 font-bold tracking-wide">正在检测后端状态...</p>
        </div>
      </div>
    );
  }

  if (!config) {
    return (
      <div className="h-full flex items-center justify-center w-full min-h-[400px] px-6">
        <div className="max-w-md rounded-3xl border border-rose-100 bg-white px-8 py-10 text-center shadow-sm">
          <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-rose-50 text-rose-500">
            <i className="fa-solid fa-circle-exclamation text-xl"></i>
          </div>
          <h3 className="mt-5 text-lg font-black text-slate-900">全局配置加载失败</h3>
          <p className="mt-3 text-sm leading-6 text-slate-500">
            {loadError || '暂时无法读取核心模型参数，请确认后端已启动后重新加载。'}
          </p>
          <button
            type="button"
            onClick={() => void loadSettings()}
            disabled={backendReady !== true}
            className="mt-6 inline-flex h-10 items-center gap-2 rounded-lg bg-violet-600 px-4 text-sm font-extrabold text-white transition hover:bg-violet-700 disabled:cursor-not-allowed disabled:bg-slate-200 disabled:text-slate-500"
          >
            <RefreshCw size={15} />
            重新加载
          </button>
        </div>
      </div>
    );
  }

  const inputClass = "w-full bg-white rounded-lg border border-slate-200 px-3.5 py-2.5 text-sm font-medium text-slate-800 outline-none focus:border-violet-400 focus:ring-2 focus:ring-violet-100 transition";
  const labelClass = "block text-xs font-bold text-slate-500 mb-2";
  const selectChevron = {
    backgroundImage: "url(\"data:image/svg+xml;charset=UTF-8,%3csvg xmlns='http://www.w3.org/2000/svg' fill='none' viewBox='0 0 24 24' stroke='%2394a3b8' stroke-width='2'%3e%3cpath stroke-linecap='round' stroke-linejoin='round' d='M19 9l-7 7-7-7'/%3e%3c/svg%3e\")",
    backgroundRepeat: 'no-repeat',
    backgroundPosition: 'right 10px center',
    backgroundSize: '16px',
  } as const;

  const activeText = config.text_configs[config.text_platform] ?? { api_key: '', base_url: '', default_model: '' };
  const activeVision = config.vision_configs[config.vision_platform] ?? { api_key: '', base_url: '', model: '' };

  return (
    <div className="flex-1 min-h-0 flex flex-col animate-fade-in-up">
      {/* Section header — B 风格：标题 + 顶部右上角保存按钮 */}
      <div className="flex shrink-0 justify-between items-start mb-6 pb-4 border-b border-slate-200">
        <div>
          <h3 className="text-xl font-extrabold text-slate-800 tracking-tight flex items-center">
            <Sliders size={20} className="mr-2.5 text-violet-600" /> 核心模型设置
            {dirty && <span className="ml-3 inline-flex items-center text-[10px] font-bold text-rose-600 bg-rose-50 border border-rose-200 px-2 py-0.5 rounded-full">未保存</span>}
          </h3>
          <p className="text-xs font-medium text-slate-500 mt-1.5 ml-7">配置文本大模型与视觉分析模型</p>
        </div>
        <button
          onClick={handleSave}
          disabled={saving || !dirty}
          className="px-5 py-2 rounded-xl font-bold text-xs text-white bg-gradient-to-br from-violet-500 to-indigo-600 hover:opacity-90 transition shadow-sm flex items-center disabled:opacity-50"
        >
          {saving ? <Loader2 size={14} className="animate-spin mr-1.5" /> : <Save size={14} className="mr-1.5" />}
          {saving ? '保存中...' : '保存设置'}
        </button>
      </div>

      <div className="flex-1 min-h-0 space-y-6 overflow-y-auto pr-2 pb-6 custom-scrollbar">
        {/* 大语言模型配置 */}
        <section className="bg-slate-50/70 rounded-2xl border border-slate-200/70 p-6">
          <div className="flex justify-between items-center mb-5 pb-4 border-b border-slate-200/70">
            <h4 className="text-sm font-bold flex items-center text-slate-800">
              <Cpu size={16} className="mr-2 text-violet-600" /> 大语言模型 (Text Models)
            </h4>
            <button
              onClick={handleTestText}
              disabled={testingText}
              className="px-3 py-1.5 rounded-lg font-semibold text-xs bg-white border border-slate-200 hover:border-slate-300 text-slate-700 transition flex items-center disabled:opacity-50"
            >
              {testingText ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Server size={12} className="mr-1.5" />}
              {testingText ? '测试中' : '测试连接'}
            </button>
          </div>
          <div className="grid grid-cols-2 gap-5">
            <div>
              <label className={labelClass}>模型提供商 (Provider)</label>
              <select
                value={config.text_platform}
                onChange={e => setConfig({ ...config, text_platform: e.target.value })}
                className={`${inputClass} appearance-none cursor-pointer pr-8`}
                style={selectChevron}
              >
                {config.text_platforms.map(p => (
                  <option key={p.key} value={p.key}>{p.label}</option>
                ))}
              </select>
            </div>

            <div>
              <label className={labelClass}>默认模型</label>
              <input
                type="text"
                value={activeText.default_model}
                onChange={e => updateTextConfig('default_model', e.target.value)}
                placeholder="例如：deepseek-v4-pro"
                className={inputClass}
              />
            </div>

            <div>
              <label className={`${labelClass} flex items-center`}>
                <LinkIcon size={12} className="mr-1.5" /> Base URL
              </label>
              <input
                type="text"
                value={activeText.base_url}
                onChange={e => updateTextConfig('base_url', e.target.value)}
                placeholder="https://api.example.com/v1"
                className={inputClass}
              />
            </div>

            <div>
              <label className={`${labelClass} flex items-center`}>
                <Key size={12} className="mr-1.5" /> API Key
              </label>
              <div className="relative">
                <input
                  type={showTextApiKey ? 'text' : 'password'}
                  value={activeText.api_key}
                  onChange={e => updateTextConfig('api_key', e.target.value)}
                  placeholder="留空则使用服务端内置 Key"
                  className={`${inputClass} pr-11`}
                />
                <button
                  type="button"
                  onClick={() => setShowTextApiKey((value) => !value)}
                  className="absolute inset-y-0 right-2 flex w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-violet-600"
                  aria-label={showTextApiKey ? '隐藏文本模型 API Key' : '显示文本模型 API Key'}
                  title={showTextApiKey ? '隐藏密钥' : '显示密钥'}
                >
                  {showTextApiKey ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
              <p className="mt-1.5 text-[11px] font-medium text-slate-400">
                未填写时使用服务端内置 DeepSeek Key；填写后优先使用当前账号自己的 Key。
              </p>
            </div>
          </div>
        </section>

        {/* 视觉多模态模型配置 */}
        <section className="bg-slate-50/70 rounded-2xl border border-slate-200/70 p-6">
          <div className="flex justify-between items-center mb-5 pb-4 border-b border-slate-200/70">
            <h4 className="text-sm font-bold flex items-center text-slate-800">
              <Globe size={16} className="mr-2 text-pink-500" /> 视觉多模态模型 (Vision Models)
            </h4>
            <button
              onClick={handleTestVision}
              disabled={testingVision}
              className="px-3 py-1.5 rounded-lg font-semibold text-xs bg-white border border-slate-200 hover:border-slate-300 text-slate-700 transition flex items-center disabled:opacity-50"
            >
              {testingVision ? <Loader2 size={12} className="animate-spin mr-1.5" /> : <Server size={12} className="mr-1.5" />}
              {testingVision ? '测试中' : '测试连接'}
            </button>
          </div>

          <div className="grid grid-cols-2 gap-5">
            <div>
              <label className={labelClass}>模型提供商 (Provider)</label>
              <select
                value={config.vision_platform}
                onChange={e => setConfig({ ...config, vision_platform: e.target.value })}
                className={`${inputClass} appearance-none cursor-pointer pr-8`}
                style={selectChevron}
              >
                {config.vision_platforms.map(p => (
                  <option key={p.key} value={p.key}>{p.label}</option>
                ))}
              </select>
            </div>

            <div>
              <label className={labelClass}>视觉解析模型</label>
              <input
                type="text"
                value={activeVision.model}
                onChange={e => updateVisionConfig('model', e.target.value)}
                placeholder="例如：glm-5.3-flash"
                className={inputClass}
              />
            </div>

            <div>
              <label className={`${labelClass} flex items-center`}>
                <LinkIcon size={12} className="mr-1.5" /> Base URL
              </label>
              <input
                type="text"
                value={activeVision.base_url}
                onChange={e => updateVisionConfig('base_url', e.target.value)}
                placeholder="https://api.example.com/v1"
                className={inputClass}
              />
            </div>

            <div>
              <label className={`${labelClass} flex items-center`}>
                <Key size={12} className="mr-1.5" /> API Key
              </label>
              <div className="relative">
                <input
                  type={showVisionApiKey ? 'text' : 'password'}
                  value={activeVision.api_key}
                  onChange={e => updateVisionConfig('api_key', e.target.value)}
                  placeholder="留空则使用服务端内置 Key"
                  className={`${inputClass} pr-11`}
                />
                <button
                  type="button"
                  onClick={() => setShowVisionApiKey((value) => !value)}
                  className="absolute inset-y-0 right-2 flex w-8 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-violet-600"
                  aria-label={showVisionApiKey ? '隐藏视觉模型 API Key' : '显示视觉模型 API Key'}
                  title={showVisionApiKey ? '隐藏密钥' : '显示密钥'}
                >
                  {showVisionApiKey ? <EyeOff size={16} /> : <Eye size={16} />}
                </button>
              </div>
              <p className="mt-1.5 text-[11px] font-medium text-slate-400">
                未填写时使用服务端内置优云智算 Key；填写后优先使用当前账号自己的 Key。
              </p>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}
