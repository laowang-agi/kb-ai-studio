import React, { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { 
  Home, Users, Mic2, Settings, Plus, Play, MoreVertical, Upload, Wand2, Type, Video, Scissors, Type as TypeIcon, Music, Hash, Send, Search, Bell, Globe, User, Crown, CheckCircle, Loader2, PlayCircle, ArrowRight, Sparkles, LayoutTemplate, ExternalLink
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { formatVideoDuration, getProjectsSummary, hasPlayableProjectVideo, resolveProjectCoverUrl, resolveProjectFinalVideoUrl, type ProjectSummary } from '../api/works';
import { listDigitalHumans, resolveDigitalHumanThumbnailUrl, resolveDigitalHumanVideoUrl, type DigitalHumanItem } from '../api/digitalHuman';
import { listVoiceLibraryItems, resolveVoiceLibraryAudioUrl, type VoiceLibraryItem } from '../api/voiceLibrary';
import LazyThumb from '../components/common/LazyThumb';
import { useBranding } from '../features/branding/BrandingContext';
import { isWorkflowManagedProject } from '../features/workflows/workflowProjectAccess';

// --- 模块 0：默认大厅首页 (全息聚能控制舱 & 资产矩阵) ---
export default function HomeB({
  setWorkflowStep,
  canLoadUserAssets = true,
}: {
  setWorkflowStep: any
  canLoadUserAssets?: boolean
}) {
  const navigate = useNavigate();
  const { productBrand } = useBranding();
  const [activeStepId, setActiveStepId] = useState(1);
  const [isHovered, setIsHovered] = useState(false);
  const [recentWorks, setRecentWorks] = useState<ProjectSummary[]>([]);
  const [worksLoading, setWorksLoading] = useState(false);
  const [worksError, setWorksError] = useState('');
  const [previewItem, setPreviewItem] = useState<ProjectSummary | null>(null);
  const [digitalHumans, setDigitalHumans] = useState<DigitalHumanItem[]>([]);
  const [digitalHumansLoading, setDigitalHumansLoading] = useState(false);
  const [digitalHumansError, setDigitalHumansError] = useState('');
  const [previewDigitalHuman, setPreviewDigitalHuman] = useState<DigitalHumanItem | null>(null);
  const [voiceItems, setVoiceItems] = useState<VoiceLibraryItem[]>([]);
  const [voicesLoading, setVoicesLoading] = useState(false);
  const [voicesError, setVoicesError] = useState('');
  const [voicePreviewPlayingId, setVoicePreviewPlayingId] = useState('');
  const voicePreviewAudioRef = useRef<HTMLAudioElement | null>(null);

  // W型精准坐标映射
  const steps = [
    { id: 1, title: '一键启动', icon: Upload, desc: '打破创作门槛，极简入口一键启航。为您开启从灵感爆发到矩阵变现的全链路 AI 创作之旅。', color: 'from-blue-500 to-cyan-400', left: '10%', top: '20%' },
    { id: 2, title: '创意文案', icon: Wand2, desc: '你的金牌策划师。一键解析全网链接与文档，深度融合 AI 爆款逻辑，自动规避违禁词，10秒生成高转化脚本。', color: 'from-indigo-500 to-blue-400', left: '20%', top: '50%' },
    { id: 3, title: '真人配音', icon: Mic2, desc: '告别机器音，注入灵魂原声。海量情绪商用音色随心切换，支持极速声音克隆，让每一次表达都极具穿透力。', color: 'from-violet-500 to-purple-400', left: '30%', top: '80%' },
    { id: 4, title: '人像口播', icon: Video, desc: '你的专属超级分身。搭载前沿数字人引擎，实现像素级唇形同步与微表情还原，零拍摄成本打造广播级出镜大片。', color: 'from-fuchsia-500 to-pink-400', left: '40%', top: '50%' },
    { id: 5, title: '智能剪辑', icon: Scissors, desc: '大师级视觉魔法。AI 智能剔除冗余气口，毫秒级精准卡点，全自动匹配高燃画中画素材，让视频完播率倍增。', color: 'from-rose-500 to-red-400', left: '50%', top: '20%' },
    { id: 6, title: '动态字幕', icon: TypeIcon, desc: '牢牢抓住观众眼球。极速高精度语音识别，一键套用海量爆款网红/综艺风花字模板，视觉张力瞬间跃然屏上。', color: 'from-orange-500 to-amber-400', left: '60%', top: '50%' },
    { id: 7, title: '情绪配乐', icon: Music, desc: '氛围感轻松拉满。一键为成片添加专属背景音乐，快速提升视频质感，用声音让内容表达更具感染力。', color: 'from-emerald-500 to-teal-400', left: '70%', top: '80%' },
    { id: 8, title: '爆款封面', icon: LayoutTemplate, desc: '拒绝被划走，一眼即吸睛。提供多款高点击率网感封面模板，支持视频截帧与自定义上传，用吸睛封面拦截每一波自然流量。', color: 'from-cyan-500 to-blue-400', left: '80%', top: '50%' },
    { id: 9, title: '自动发布', icon: Send, desc: '坐收全网公域流量。AI 智能生成网感标题与热门打标，多平台矩阵一键全自动分发，让作品轻松触达千万级流量池。', color: 'from-blue-600 to-indigo-500', left: '90%', top: '20%' },
  ];

  useEffect(() => {
    if (!canLoadUserAssets) {
      setRecentWorks([]);
      setWorksLoading(false);
      setWorksError('');
      return;
    }
    let cancelled = false;
    setWorksLoading(true);
    setWorksError('');
    getProjectsSummary()
      .then((items) => {
        if (cancelled) return;
        const sorted = items
          .filter((item) => !isWorkflowManagedProject(item))
          .sort((a, b) => {
            const aTime = new Date(a.updated_at || a.created_at || 0).getTime();
            const bTime = new Date(b.updated_at || b.created_at || 0).getTime();
            return bTime - aTime;
          });
        setRecentWorks(sorted.slice(0, 3));
      })
      .catch((error) => {
        if (cancelled) return;
        setWorksError(error instanceof Error ? error.message : '最近作品加载失败');
      })
      .finally(() => {
        if (!cancelled) setWorksLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [canLoadUserAssets]);

  useEffect(() => {
    if (!canLoadUserAssets) {
      setDigitalHumans([]);
      setDigitalHumansLoading(false);
      setDigitalHumansError('');
      return;
    }
    let cancelled = false;
    setDigitalHumansLoading(true);
    setDigitalHumansError('');
    listDigitalHumans()
      .then((items) => {
        if (cancelled) return;
        const sorted = [...items].sort((a, b) => {
          const aTime = new Date(a.updated_at || a.created_at || 0).getTime();
          const bTime = new Date(b.updated_at || b.created_at || 0).getTime();
          return bTime - aTime;
        });
        setDigitalHumans(sorted.slice(0, 3));
      })
      .catch((error) => {
        if (cancelled) return;
        setDigitalHumansError(error instanceof Error ? error.message : '数字人加载失败');
      })
      .finally(() => {
        if (!cancelled) setDigitalHumansLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [canLoadUserAssets]);

  useEffect(() => {
    if (!canLoadUserAssets) {
      setVoiceItems([]);
      setVoicesLoading(false);
      setVoicesError('');
      return;
    }
    let cancelled = false;
    setVoicesLoading(true);
    setVoicesError('');
    listVoiceLibraryItems()
      .then((items) => {
        if (cancelled) return;
        const sorted = [...items].sort((a, b) => {
          const aTime = new Date(a.updatedAt || a.createdAt || 0).getTime();
          const bTime = new Date(b.updatedAt || b.createdAt || 0).getTime();
          return bTime - aTime;
        });
        setVoiceItems(sorted.slice(0, 3));
      })
      .catch((error) => {
        if (cancelled) return;
        setVoicesError(error instanceof Error ? error.message : '音色加载失败');
      })
      .finally(() => {
        if (!cancelled) setVoicesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [canLoadUserAssets]);

  useEffect(() => {
    return () => {
      voicePreviewAudioRef.current?.pause();
      voicePreviewAudioRef.current = null;
    };
  }, []);

  const toggleVoicePreview = (item: VoiceLibraryItem) => {
    if (voicePreviewPlayingId === item.id) {
      voicePreviewAudioRef.current?.pause();
      voicePreviewAudioRef.current = null;
      setVoicePreviewPlayingId('');
      return;
    }

    voicePreviewAudioRef.current?.pause();
    const audio = new Audio(resolveVoiceLibraryAudioUrl(item.audioUrl));
    voicePreviewAudioRef.current = audio;
    setVoicePreviewPlayingId(item.id);
    audio.onended = () => setVoicePreviewPlayingId('');
    audio.onerror = () => setVoicePreviewPlayingId('');
    void audio.play().catch(() => undefined);
  };

  // 自动轮播引擎
  useEffect(() => {
    if (isHovered) return;
    const timer = setInterval(() => {
      setActiveStepId(prev => prev >= steps.length ? 1 : prev + 1);
    }, 3000);
    return () => clearInterval(timer);
  }, [isHovered, steps.length]);

  const activeStep = steps.find(s => s.id === activeStepId) || steps[0];

  return (
    <>
    <div className="flex flex-col items-center w-full pb-10">
      
      {/* 巨型英雄宣告区域 */}
      <div className="text-center mb-6 pt-6 animate-fade-in-up">
        <a
          href="https://www.laowang.wang/?from=kb_local"
          target="_blank"
          rel="noopener noreferrer"
          title="访问老王讲AI官方网站 (https://www.laowang.wang)"
          className="inline-flex items-center justify-center gap-1.5 px-4 py-1.5 rounded-full bg-violet-100 border border-violet-200 text-violet-700 text-sm font-bold mb-6 shadow-sm transition hover:bg-violet-200/75 hover:border-violet-300"
        >
          <Sparkles size={16} className="mr-0.5" />
          <span>老王讲AI · AI实战圈</span>
          <span className="text-violet-400" aria-hidden="true">·</span>
          <span className="underline decoration-violet-400/75 underline-offset-2">laowang.wang</span>
          <ExternalLink size={13} aria-hidden="true" />
        </a>
        <h1 className="text-[64px] md:text-[80px] font-extrabold mb-6 tracking-tight text-slate-900 leading-[1.1] drop-shadow-sm">
          一句话生成<br/><span className="gradient-text">专属爆款口播</span>
        </h1>
        <p className="text-xl md:text-2xl font-bold text-slate-500 max-w-2xl mx-auto leading-relaxed">
          创意、文案、数字人、配音、剪辑，极简入场，一站式全息智能工作流。
        </p>
      </div>

      {/* 极具冲击力的 W 脉冲链路 (W-Pulse Pipeline) */}
      <div 
        className="w-full max-w-[1000px] relative h-[400px] mt-10 animate-fade-in-up mx-auto" 
        onMouseEnter={() => setIsHovered(true)} 
        onMouseLeave={() => setIsHovered(false)}
        style={{ animationDelay: '100ms' }}
      >
        <div 
          className={`absolute w-64 h-64 rounded-full blur-[80px] opacity-30 transition-all duration-1000 bg-gradient-to-br ${activeStep.color} pointer-events-none z-0`} 
          style={{ left: `calc(${activeStep.left} - 8rem)`, top: `calc(${activeStep.top} - 8rem)` }}
        ></div>

        <svg viewBox="0 0 1000 400" className="absolute inset-0 w-full h-full pointer-events-none z-0 overflow-visible">
          <defs>
            <linearGradient id="wGradient" x1="0%" y1="0%" x2="100%" y2="0%">
               <stop offset="0%" stopColor="#3b82f6" />
               <stop offset="25%" stopColor="#8b5cf6" />
               <stop offset="50%" stopColor="#ec4899" />
               <stop offset="75%" stopColor="#f59e0b" />
               <stop offset="100%" stopColor="#10b981" />
            </linearGradient>
            <filter id="glowW" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="8" result="blur" />
              <feComposite in="SourceGraphic" in2="blur" operator="over" />
            </filter>
          </defs>
          <path d="M 100 80 L 300 320 L 500 80 L 700 320 L 900 80" fill="none" stroke="#f1f5f9" strokeWidth="14" strokeLinecap="round" strokeLinejoin="round" />
          <path d="M 100 80 L 300 320 L 500 80 L 700 320 L 900 80" fill="none" stroke="url(#wGradient)" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" className="animate-dash-flow opacity-90" filter="url(#glowW)" />
        </svg>

        {steps.map(step => {
          const isActive = step.id === activeStepId;
          const labelPosition = step.top === '80%' ? 'bottom-[55px]' : 'top-[55px]';

          return (
            <div 
              key={step.id} 
              className="absolute transform -translate-x-1/2 -translate-y-1/2 flex flex-col items-center group cursor-pointer z-10" 
              style={{ left: step.left, top: step.top }}
              onClick={() => { navigate('/creation'); setWorkflowStep(1); }}
              onMouseEnter={() => setActiveStepId(step.id)}
            >
              {isActive && (
                <>
                  <div className="absolute inset-[-18px] rounded-full border-[1.5px] border-dashed border-slate-300/80 animate-spin-slow pointer-events-none"></div>
                  <div className="absolute inset-[-10px] rounded-full border border-slate-200/60 animate-spin-reverse-slow pointer-events-none"></div>
                </>
              )}

              <div className={`flex items-center justify-center transition-all duration-700 rounded-full relative z-10 p-[5px] ${isActive ? 'w-[72px] h-[72px] bg-white shadow-[0_12px_40px_rgba(0,0,0,0.15)] scale-110' : 'w-[54px] h-[54px] bg-white/60 backdrop-blur-md border border-white shadow-lg group-hover:scale-110 group-hover:bg-white/90'}`}>
                <div className={`w-full h-full rounded-full flex items-center justify-center transition-all duration-500 overflow-hidden relative ${isActive ? 'shadow-inner' : 'bg-slate-50 border border-slate-100'}`}>
                   <div className={`absolute inset-0 transition-opacity duration-500 bg-gradient-to-br ${step.color} ${isActive ? 'opacity-100' : 'opacity-0 group-hover:opacity-10'}`}></div>
                   <step.icon size={isActive ? 26 : 20} className={`relative z-10 transition-colors duration-500 ${isActive ? 'text-white drop-shadow-md' : 'text-slate-400 group-hover:text-violet-600'}`} />
                </div>
              </div>

              <div className={`absolute ${labelPosition} px-4 py-1.5 rounded-full backdrop-blur-md transition-all duration-500 whitespace-nowrap border pointer-events-none flex items-center ${isActive ? 'opacity-100 translate-y-0 bg-white/95 text-slate-900 border-violet-200 shadow-[0_10px_20px_rgba(124,58,237,0.15)] font-extrabold scale-110 z-20' : 'opacity-0 translate-y-3 bg-white/50 text-slate-500 border-white/50 scale-95 z-0'}`}>
                <span className={`w-2 h-2 rounded-full mr-2 bg-gradient-to-br ${step.color} shadow-sm`}></span>
                {step.title}
              </div>
            </div>
          );
        })}
      </div>

      {/* 全息聚能控制舱 */}
      <div className="w-full max-w-[1000px] relative mt-4 mb-28 group animate-fade-in-up" style={{ animationDelay: '150ms' }}>
        <div className={`absolute -inset-2 bg-gradient-to-r ${activeStep.color} rounded-[3rem] blur-2xl opacity-15 transition-all duration-1000 group-hover:opacity-25 pointer-events-none`}></div>
        <div className="relative bg-white/60 backdrop-blur-3xl border border-white/80 rounded-[3rem] p-3 flex flex-col md:flex-row items-center shadow-[0_20px_60px_rgba(0,0,0,0.05)] transition-all duration-500 hover:shadow-[0_25px_60px_rgba(124,58,237,0.1)]">
          <div className="flex items-center w-full md:w-auto pl-6 pr-8 py-4 md:border-r border-slate-200/60 z-10 shrink-0">
            <div className="relative w-16 h-16 flex items-center justify-center shrink-0 mr-6">
              <div className={`absolute inset-0 bg-gradient-to-br ${activeStep.color} opacity-20 rounded-[1.25rem] animate-pulse`}></div>
              <div className={`absolute inset-1 bg-gradient-to-br ${activeStep.color} rounded-[1rem] flex items-center justify-center text-white shadow-[0_8px_20px_rgba(0,0,0,0.1)] transition-transform duration-500 group-hover:scale-110`}>
                <activeStep.icon size={26} />
              </div>
            </div>
            <div className="flex flex-col">
              <span className={`text-[12px] font-black tracking-widest uppercase mb-1.5 bg-gradient-to-r ${activeStep.color} text-transparent bg-clip-text`}>NODE_0{activeStep.id}</span>
              <h3 className="text-[26px] font-extrabold text-slate-800 tracking-tight whitespace-nowrap">{activeStep.title}</h3>
            </div>
          </div>
          <div className="flex-1 px-8 py-4 z-10 text-center md:text-left">
            <p className="text-slate-500 font-medium text-[15px] leading-relaxed">{activeStep.desc}</p>
          </div>
          <div className="pr-2 pb-2 md:pb-0 w-full md:w-auto z-10 shrink-0">
            <button onClick={() => { navigate('/creation'); setWorkflowStep(1); }} className={`w-full md:w-auto h-[68px] px-8 rounded-[2.5rem] flex items-center justify-center font-bold text-[16px] text-white bg-gradient-to-r ${activeStep.color} shadow-[0_10px_20px_rgba(0,0,0,0.1)] transition-all duration-300 hover:scale-[1.03] hover:shadow-[0_15px_30px_rgba(0,0,0,0.15)] group/btn`}>
              启动此工作流 
              <span className="ml-3 bg-white/20 rounded-full p-1.5 group-hover/btn:translate-x-1.5 transition-transform"><ArrowRight size={18} className="text-white" /></span>
            </button>
          </div>
        </div>
      </div>

      {/* 历史作品展示 */}
      <div className="w-full max-w-5xl mb-24 animate-fade-in-up" style={{ animationDelay: '200ms' }}>
        <h3 className="text-[26px] font-extrabold text-slate-800 mb-8 flex items-center">
           <PlayCircle className="mr-3 text-violet-500" size={28} /> 历史作品
        </h3>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-6">
          <button
            type="button"
            onClick={() => { setWorkflowStep(1); navigate('/creation?step=1&new=1'); }}
            className="glass-card aspect-[3/4] flex flex-col items-center justify-center border-2 border-dashed border-slate-300 hover:border-violet-400 hover:bg-white transition-all duration-300 group relative w-full rounded-3xl"
          >
            <div className="flex flex-col items-center justify-center p-6 text-center absolute inset-0">
              <div className="w-16 h-16 rounded-full bg-violet-100 flex items-center justify-center mb-4 text-violet-500 group-hover:bg-violet-500 group-hover:text-white group-hover:scale-110 transition-all duration-300 group-hover:shadow-[0_0_20px_rgba(139,92,246,0.35)]">
                <Plus size={30} />
              </div>
              <span className="font-extrabold text-lg text-slate-700 group-hover:text-violet-700 transition-colors">新建口播项目</span>
              <span className="text-xs text-violet-500/80 mt-3 bg-violet-100/70 px-3 py-1 rounded border border-violet-200">9 步极速出片</span>
            </div>
          </button>

          {worksLoading ? (
            [1, 2, 3].map((i) => (
              <div key={i} className="glass-card aspect-[3/4] rounded-3xl flex items-center justify-center">
                <Loader2 size={26} className="animate-spin text-violet-400" />
              </div>
            ))
          ) : recentWorks.length > 0 ? (
            <>
            {recentWorks.map((item) => (
              <RecentWorkCard
                key={item.project_name}
                item={item}
                onPlay={() => {
                  if (hasPlayableProjectVideo(item)) setPreviewItem(item);
                }}
                onContinue={() => {
                  const targetStep = Math.min(8, Math.max(1, item.current_step || 1));
                  setWorkflowStep(targetStep);
                  navigate(`/creation?project=${encodeURIComponent(item.project_name)}&step=${targetStep}`);
                }}
              />
            ))}
            {Array.from({ length: Math.max(0, 3 - recentWorks.length) }).map((_, index) => (
              <EmptyRecentWorkCard key={`empty-${index}`} />
            ))}
            </>
          ) : (
            [1, 2, 3].map((i) => (
              <EmptyRecentWorkCard key={i} message={i === 1 ? worksError : ''} />
            ))
          )}
        </div>
      </div>

      {/* 我的数字人展示 */}
      <div className="w-full max-w-5xl mb-24 animate-fade-in-up" style={{ animationDelay: '300ms' }}>
        <h3 className="text-[26px] font-extrabold text-slate-800 mb-8 flex items-center">
           <Users className="mr-3 text-pink-500" size={28} /> 我的数字人
        </h3>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-6">
           <div className="aspect-[3/4] rounded-3xl border-2 border-dashed border-slate-300 bg-white/50 hover:bg-white hover:border-pink-400 transition-all flex flex-col items-center justify-center cursor-pointer group shadow-sm hover:shadow-md hover:-translate-y-1" onClick={() => navigate('/avatars')}>
             <div className="w-14 h-14 rounded-full bg-pink-50 text-pink-500 flex items-center justify-center mb-3 group-hover:scale-110 transition-transform">
               <Plus size={24} />
             </div>
             <span className="font-bold text-slate-600 group-hover:text-pink-500 transition-colors">克隆数字人</span>
           </div>
           
           {digitalHumansLoading ? (
             [1, 2, 3].map((i) => (
               <div key={i} className="aspect-[3/4] rounded-3xl border border-white glass-card flex items-center justify-center">
                 <Loader2 size={26} className="animate-spin text-pink-400" />
               </div>
             ))
           ) : digitalHumans.length > 0 ? (
             <>
               {digitalHumans.map((actor) => (
                 <DigitalHumanCard key={actor.id} actor={actor} onOpen={() => setPreviewDigitalHuman(actor)} />
               ))}
               {Array.from({ length: Math.max(0, 3 - digitalHumans.length) }).map((_, index) => (
                 <EmptyDigitalHumanCard key={`empty-avatar-${index}`} />
               ))}
             </>
           ) : (
             [1, 2, 3].map((i) => (
               <EmptyDigitalHumanCard key={i} message={i === 1 ? digitalHumansError : ''} />
             ))
           )}
        </div>
      </div>

      {/* 我的音色展示 */}
      <div className="w-full max-w-5xl mb-24 animate-fade-in-up" style={{ animationDelay: '400ms' }}>
        <h3 className="text-[26px] font-extrabold text-slate-800 mb-8 flex items-center">
           <Mic2 className="mr-3 text-blue-500" size={28} /> 我的音色
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
           <div className="flex items-center p-6 rounded-[2rem] border-2 border-dashed border-slate-300 bg-white/50 hover:bg-white hover:border-blue-400 transition-all cursor-pointer group shadow-sm hover:shadow-md hover:-translate-y-1" onClick={() => navigate('/voices')}>
              <div className="w-12 h-12 rounded-full bg-blue-50 text-blue-500 flex items-center justify-center mr-4 group-hover:scale-110 transition-transform">
                <Plus size={20} />
              </div>
              <span className="font-bold text-slate-600 group-hover:text-blue-500 transition-colors">复刻新音色</span>
           </div>
           
           {voicesLoading ? (
             [1, 2, 3].map((i) => (
               <div key={i} className="flex items-center justify-center p-6 rounded-[2rem] border border-white glass-card min-h-[96px]">
                 <Loader2 size={24} className="animate-spin text-blue-400" />
               </div>
             ))
           ) : voiceItems.length > 0 ? (
             <>
               {voiceItems.map((voice) => (
                 <VoiceLibraryHomeCard
                   key={voice.id}
                   voice={voice}
                   isPlaying={voicePreviewPlayingId === voice.id}
                   onPreview={() => toggleVoicePreview(voice)}
                 />
               ))}
               {Array.from({ length: Math.max(0, 3 - voiceItems.length) }).map((_, index) => (
                 <EmptyVoiceHomeCard key={`empty-voice-${index}`} />
               ))}
             </>
           ) : (
             [1, 2, 3].map((i) => (
               <EmptyVoiceHomeCard key={i} message={i === 1 ? voicesError : ''} />
             ))
           )}
        </div>
      </div>

      {/* 底部引导 CTA */}
      <div className="w-full max-w-5xl flex flex-col items-center justify-center py-24 border-t-2 border-slate-200/60 relative z-20 animate-fade-in-up" style={{ animationDelay: '400ms' }}>
        <h2 className="text-[32px] md:text-[42px] font-extrabold text-slate-900 mb-6 flex items-center tracking-tight flex-wrap justify-center">
          使用
          <span className="relative mx-4 text-transparent bg-clip-text bg-gradient-to-r from-emerald-400 to-cyan-500 z-10 px-2">
            {productBrand}
            <svg className="absolute -bottom-4 left-0 w-[120%] h-5 -z-10 -translate-x-2" viewBox="0 0 100 20" preserveAspectRatio="none">
               <path d="M 0 10 Q 30 -5 60 10 T 100 5" fill="none" stroke="url(#cyanGrad)" strokeWidth="4" strokeLinecap="round" />
               <defs>
                 <linearGradient id="cyanGrad" x1="0%" y1="0%" x2="100%" y2="0%">
                   <stop offset="0%" stopColor="#34d399" />
                   <stop offset="100%" stopColor="#06b6d4" />
                 </linearGradient>
               </defs>
            </svg>
          </span>
          开启全自动口播创作
        </h2>
        <p className="mb-10 flex flex-wrap items-center justify-center gap-2 text-sm font-bold tracking-wide text-slate-400">
          <span>老王讲AI · AI实战圈</span>
          <span aria-hidden="true">·</span>
          <a
            href="https://www.laowang.wang/?from=kb_local"
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-violet-600/90 underline decoration-violet-300 underline-offset-2 transition hover:text-violet-700"
          >
            <span>官方网站 laowang.wang</span>
            <ExternalLink size={13} aria-hidden="true" />
          </a>
        </p>
        <button 
          onClick={() => { navigate('/creation'); setWorkflowStep(1); }} 
          className="px-12 py-5 bg-slate-900 text-white rounded-[1.5rem] font-bold text-xl hover:shadow-[0_20px_40px_rgba(0,0,0,0.4)] hover:-translate-y-1 transition-all duration-300 flex items-center group"
        >
          立即使用，创作快人一步~ 
          <ArrowRight size={24} className="ml-3 group-hover:translate-x-2 transition-transform duration-300" />
        </button>
      </div>
    </div>
    {previewItem && createPortal(
      <VideoPreviewModal
        item={previewItem}
        onClose={() => setPreviewItem(null)}
      />,
      document.body,
    )}
    {previewDigitalHuman && createPortal(
      <DigitalHumanPreviewModal
        actor={previewDigitalHuman}
        onClose={() => setPreviewDigitalHuman(null)}
      />,
      document.body,
    )}
    </>
  );
}

function DigitalHumanCard({ actor, onOpen }: { actor: DigitalHumanItem; onOpen: () => void }) {
  const [thumbnailError, setThumbnailError] = useState(false);
  const hasThumbnail = actor.thumbnail_path && !thumbnailError;

  useEffect(() => {
    setThumbnailError(false);
  }, [actor.id, actor.thumbnail_path, actor.updated_at]);

  return (
    <div
      className="aspect-[3/4] rounded-3xl relative overflow-hidden group cursor-pointer border border-white glass-card hover:shadow-xl hover:shadow-pink-200/50 transition-all duration-300 hover:-translate-y-1 p-1.5"
      onClick={onOpen}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpen();
        }
      }}
    >
      <div className="w-full h-full rounded-[20px] overflow-hidden relative">
        {hasThumbnail ? (
          <LazyThumb
            src={resolveDigitalHumanThumbnailUrl(actor.id)}
            alt={actor.name}
            className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105"
            onError={() => setThumbnailError(true)}
          />
        ) : (
          <div className="w-full h-full bg-gradient-to-br from-pink-100 via-violet-100 to-blue-100 flex items-center justify-center">
            <User size={42} className="text-white/75 drop-shadow-sm" />
          </div>
        )}
        <div className="absolute bottom-0 left-0 right-0 bg-gradient-to-t from-slate-900/80 via-slate-900/40 to-transparent p-4 flex justify-between items-end">
          <div className="min-w-0 flex items-center text-base font-bold text-white">
            <User size={16} className="mr-2 shrink-0" />
            <span className="truncate">{actor.name}</span>
          </div>
        </div>
        <div className="absolute inset-0 flex items-center justify-center bg-black/0 opacity-0 transition duration-300 group-hover:opacity-100 group-hover:bg-black/10 group-focus-visible:opacity-100 group-focus-visible:bg-black/10">
          <div className="w-14 h-14 rounded-full bg-black/45 backdrop-blur-md flex items-center justify-center border border-white/20 group-hover:border-pink-300 group-hover:bg-pink-500/85 transition-all transform scale-90 group-hover:scale-110 shadow-lg">
            <Play size={22} className="text-white ml-1" />
          </div>
        </div>
      </div>
    </div>
  );
}

function EmptyDigitalHumanCard({ message = '' }: { message?: string }) {
  return (
    <div className="aspect-[3/4] rounded-3xl border border-dashed border-slate-300 bg-white/50 flex flex-col items-center justify-center text-center px-5 shadow-sm">
      <User size={30} className="text-slate-300 mb-3" />
      <span className="text-sm font-extrabold text-slate-500">{message || '暂无数字人'}</span>
      <span className="text-xs text-slate-400 mt-1">去添加一个出镜分身</span>
    </div>
  );
}

function VoiceLibraryHomeCard({
  voice,
  isPlaying,
  onPreview,
}: {
  voice: VoiceLibraryItem;
  isPlaying: boolean;
  onPreview: () => void;
}) {
  const engineLabel = formatVoiceEngineLabel(voice.supportedEngines);
  const subtitle = voice.referenceText || voice.sourceAudioFilename || '参考音色';

  return (
    <div
      className={`flex items-center justify-between p-6 rounded-[2rem] border glass-card transition-all group cursor-pointer hover:-translate-y-1 ${isPlaying ? 'bg-white border-blue-300 shadow-xl shadow-blue-200/60 ring-2 ring-blue-400/20' : 'border-white hover:bg-white hover:border-blue-200 hover:shadow-xl hover:shadow-blue-200/50'}`}
      onClick={onPreview}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onPreview();
        }
      }}
    >
      <div className="flex min-w-0 items-center space-x-4">
        <button
          type="button"
          onClick={(event) => {
            event.stopPropagation();
            onPreview();
          }}
          className={`w-12 h-12 rounded-full flex items-center justify-center transition-colors shrink-0 shadow-sm group-hover:scale-110 ${isPlaying ? 'bg-blue-500 text-white shadow-blue-300/60' : 'bg-blue-50 text-blue-500 group-hover:bg-blue-500 group-hover:text-white'}`}
          aria-label={isPlaying ? '暂停试听' : '试听音色'}
        >
          <Play size={18} className="ml-1" />
        </button>
        <div className="min-w-0">
          <div className="flex items-center space-x-2 mb-1">
            <h4 className="font-extrabold text-slate-800 text-base truncate">{voice.name}</h4>
            <span className="text-[10px] font-bold px-2 py-0.5 rounded-md bg-white border border-slate-200 text-slate-500 shadow-sm shrink-0">{engineLabel}</span>
          </div>
          <p className="text-xs font-medium text-slate-500 line-clamp-1">{subtitle}</p>
        </div>
      </div>
    </div>
  );
}

function EmptyVoiceHomeCard({ message = '' }: { message?: string }) {
  return (
    <div className="flex min-h-[96px] items-center justify-center rounded-[2rem] border border-dashed border-slate-300 bg-white/50 p-6 text-center shadow-sm">
      <div>
        <Mic2 size={24} className="mx-auto mb-2 text-slate-300" />
        <div className="text-sm font-extrabold text-slate-500">{message || '暂无音色'}</div>
        <div className="mt-1 text-xs text-slate-400">去声音中心添加音色</div>
      </div>
    </div>
  );
}

function DigitalHumanPreviewModal({ actor, onClose }: { actor: DigitalHumanItem; onClose: () => void }) {
  const duration = formatVideoDuration(actor.duration);
  const [mediaFailed, setMediaFailed] = useState(false);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-[9999] isolate flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm animate-fade-in"
      onClick={onClose}
    >
      <div
        className="relative z-[1] flex w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-white/10 bg-gray-900 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-4 border-b border-white/10 px-5 py-3">
          <div className="min-w-0">
            <h3 className="truncate text-base font-black text-white">{actor.name}</h3>
            <p className="mt-0.5 text-xs text-gray-400">
              数字分身{actor.resolution ? ` · ${actor.resolution}` : ''}{duration ? ` · ${duration}` : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-xl leading-none text-gray-400 transition hover:bg-white/10 hover:text-white"
            aria-label="关闭预览"
          >
            ×
          </button>
        </div>
        <div className="flex min-h-72 items-center justify-center bg-black">
          {mediaFailed ? (
            <div className="px-6 text-center text-white/45">
              <User size={36} className="mx-auto mb-3 opacity-60" />
              <p className="text-sm font-bold">数字分身源视频不存在或已移除，暂时无法预览</p>
            </div>
          ) : (
            <video
              src={resolveDigitalHumanVideoUrl(actor.id)}
              className="max-h-[70vh] w-full object-contain"
              controls
              autoPlay
              preload="metadata"
              onError={() => setMediaFailed(true)}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function formatVoiceEngineLabel(engines: string[]) {
  if (!engines.length) return '通用';
  const labels = engines.map((engine) => {
    if (engine === 'index_tts2' || engine === 'indextts2') return 'TTS方案一';
    if (engine === 'cosyvoice3') return 'TTS方案二 · 全球语言';
    return engine;
  });
  return labels.slice(0, 2).join(' / ');
}

function RecentWorkCard({
  item,
  onPlay,
  onContinue,
}: {
  item: ProjectSummary;
  onPlay: () => void;
  onContinue: () => void;
}) {
  const [coverError, setCoverError] = useState(false);
  const coverCacheKey = item.updated_at || item.created_at || `${item.completed_steps}-${item.total_steps}`;
  const hasCoverImage = item.has_cover && !coverError;
  const title = item.publish_title || item.project_name;
  const canPlay = hasPlayableProjectVideo(item);
  const handleSelect = canPlay ? onPlay : onContinue;

  useEffect(() => {
    setCoverError(false);
  }, [item.project_name, item.has_cover, coverCacheKey]);

  return (
    <div
      className="glass-card group aspect-[3/4] relative overflow-hidden block rounded-3xl hover:shadow-[0_15px_30px_rgba(0,0,0,0.08)] hover:-translate-y-1 transition-all border border-white cursor-pointer"
      onClick={handleSelect}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          handleSelect();
        }
      }}
    >
      {hasCoverImage ? (
        <LazyThumb
          src={resolveProjectCoverUrl(item.project_name, coverCacheKey)}
          className="absolute inset-0 w-full h-full object-cover opacity-90 group-hover:opacity-100 transition duration-700 group-hover:scale-110"
          alt={title}
          onError={() => setCoverError(true)}
        />
      ) : (
        <div className="absolute inset-0 bg-gradient-to-br from-purple-200 via-pink-100 to-violet-200 flex items-center justify-center">
          <Video size={50} className="text-white/65" />
        </div>
      )}
      <div className="absolute inset-0 bg-gradient-to-t from-black/75 via-black/25 to-transparent opacity-95 transition-opacity duration-300 pointer-events-none"></div>

      {canPlay ? (
        <div className="absolute inset-0 flex items-center justify-center bg-black/0 opacity-0 transition duration-300 group-hover:opacity-100 group-hover:bg-black/10 group-focus-visible:opacity-100 group-focus-visible:bg-black/10">
          <div className="w-14 h-14 rounded-full bg-black/45 backdrop-blur-md flex items-center justify-center border border-white/20 group-hover:border-violet-300 group-hover:bg-violet-500/85 transition-all transform scale-90 group-hover:scale-110 shadow-lg">
            <Play size={22} className="text-white ml-1" />
          </div>
        </div>
      ) : (
        <div className="absolute inset-0 flex items-center justify-center bg-black/0 opacity-0 transition duration-300 group-hover:opacity-100 group-hover:bg-black/10 group-focus-visible:opacity-100 group-focus-visible:bg-black/10">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-white/25 bg-black/50 px-3.5 py-1.5 text-xs font-black text-white shadow-lg backdrop-blur-md transition-all group-hover:border-violet-300 group-hover:bg-violet-600/90">
            继续编辑
            <ArrowRight size={14} />
          </span>
        </div>
      )}

      <div className="absolute bottom-0 left-0 w-full p-4 flex flex-col items-start justify-end">
        <h3 className="max-w-full truncate font-extrabold text-base text-white drop-shadow-lg leading-snug">{title}</h3>
        <p className="mt-1 text-gray-200 text-xs drop-shadow-md">{formatRecentWorkTime(item.updated_at || item.created_at)}</p>
      </div>
    </div>
  );
}

function EmptyRecentWorkCard({ message = '' }: { message?: string }) {
  return (
    <div className="glass-card aspect-[3/4] flex flex-col items-center justify-center text-center px-6 border border-dashed border-slate-300 rounded-3xl">
      <Video size={32} className="text-slate-300 mb-3" />
      <span className="text-sm font-extrabold text-slate-500">{message || '暂无作品'}</span>
      <span className="text-xs text-slate-400 mt-1">开始创建吧</span>
    </div>
  );
}

function VideoPreviewModal({ item, onClose }: { item: ProjectSummary; onClose: () => void }) {
  const title = item.publish_title || item.project_name;
  const duration = formatVideoDuration(item.final_video_duration_seconds);
  const [mediaFailed, setMediaFailed] = useState(false);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-[9999] isolate flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm animate-fade-in"
      onClick={onClose}
    >
      <div
        className="relative z-[1] flex w-full max-w-3xl flex-col overflow-hidden rounded-2xl border border-white/10 bg-gray-900 shadow-2xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-4 border-b border-white/10 px-5 py-3">
          <div className="min-w-0">
            <h3 className="truncate text-base font-black text-white">{title}</h3>
            <p className="mt-0.5 text-xs text-gray-400">
              项目：{item.project_name}{duration ? ` · ${duration}` : ''}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full text-xl leading-none text-gray-400 transition hover:bg-white/10 hover:text-white"
            aria-label="关闭预览"
          >
            ×
          </button>
        </div>
        <div className="flex min-h-72 items-center justify-center bg-black">
          {mediaFailed ? (
            <div className="px-6 text-center text-white/45">
              <Video size={36} className="mx-auto mb-3 opacity-60" />
              <p className="text-sm font-bold">成片文件未生成完整，暂时无法播放</p>
            </div>
          ) : (
            <video
              src={resolveProjectFinalVideoUrl(item.project_name)}
              className="max-h-[70vh] w-full object-contain"
              controls
              autoPlay
              preload="metadata"
              onError={() => setMediaFailed(true)}
              onLoadedMetadata={(event) => {
                const mediaDuration = event.currentTarget.duration
                if (!Number.isFinite(mediaDuration) || mediaDuration <= 0) setMediaFailed(true)
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function formatRecentWorkTime(value: string) {
  const time = new Date(value).getTime();
  if (!Number.isFinite(time)) return '刚刚更新';
  const diff = Date.now() - time;
  if (diff < 60_000) return '刚刚更新';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 604_800_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  return new Date(value).toLocaleDateString('zh-CN');
}
