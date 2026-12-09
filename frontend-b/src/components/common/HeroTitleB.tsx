import React from 'react';
import { useLocation } from 'react-router-dom';

export default function HeroTitle() {
  const location = useLocation();
  const path = location.pathname;

  let pre = "", highlight = "", sub = "";

  if (path.startsWith('/creation') || path.startsWith('/create')) {
    pre = '一句话生成'; highlight = '爆款口播'; sub = '剧本、数字人、配音、剪辑，一站式全息智能工作流';
  } else if (path.startsWith('/avatars') || path.startsWith('/digital-human')) {
    pre = '数字分身'; highlight = '工作台'; sub = '生成数字人口播，统一管理单镜头、多镜头与公共模型库';
  } else if (path.startsWith('/voices') || path.startsWith('/voice-clone')) {
    pre = '声音'; highlight = '工作台'; sub = '生成 TTS 配音，统一管理音色、情感参考与背景音乐';
  } else if (path.startsWith('/works')) {
    pre = '集中管理'; highlight = '作品资产'; sub = '查看、导出、导入和维护项目产物';
  } else if (path.startsWith('/updates')) {
    pre = '系统'; highlight = '更新动态'; sub = '查看版本变化、问题修复与能力升级';
  } else if (path.startsWith('/download')) {
    pre = '桌面'; highlight = '客户端下载'; sub = '选择与你电脑匹配的最新稳定版本';
  } else if (path.startsWith('/settings')) {
    pre = '全局'; highlight = '偏好掌控'; sub = '管理账号资产与底层创作引擎参数';
  }

  // Do not render anything for home or unmatched paths
  if (!pre) return null;

  return (
    <div className="relative z-10 w-full flex flex-col items-center transition-all duration-1000 ease-out mb-4 min-h-[90px] justify-center mt-8">
      <h1 className="text-4xl md:text-[54px] font-extrabold mb-4 tracking-tight leading-tight text-slate-900 drop-shadow-sm">
        {pre}<span className="bg-gradient-to-r from-violet-600 to-indigo-600 bg-clip-text text-transparent mx-1">{highlight}</span>
      </h1>
      <p className="text-lg font-medium text-slate-500">{sub}</p>
    </div>
  );
}
