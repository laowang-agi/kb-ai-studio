export type WorkflowStep = {
  id: number
  name: string
  icon: string
}

export const workflowSteps: WorkflowStep[] = [
  { id: 1, name: '创意文案', icon: 'fa-file-lines' },
  { id: 2, name: 'TTS 配音', icon: 'fa-microphone-lines' },
  { id: 3, name: '生成口播', icon: 'fa-user-astronaut' },
  { id: 4, name: '智能剪辑', icon: 'fa-scissors' },
  { id: 5, name: '添加字幕', icon: 'fa-closed-captioning' },
  { id: 6, name: '背景音乐', icon: 'fa-music' },
  { id: 7, name: '封面设置', icon: 'fa-image' },
  { id: 8, name: '视频发布', icon: 'fa-paper-plane' },
]

export const recentProjects = [
  '新口播项目_0311',
  '揭秘2024搞钱逻辑_v2',
  '10分钟带你读懂AI发展趋势',
  '职场晋升雷区_测试版',
]

export const workflowVoices = [
  '成熟男声（商业科普）',
  '活泼女声（好物种草）',
  '磁性大叔（情感鸡汤）',
  '激情解说（影视剪辑）',
]

export const workflowMusic = [
  '悬疑反转（适合开场）',
  '轻快日常Vlog（适合带货）',
  '激昂励志（适合鸡汤）',
  '史诗震撼（适合宏大叙事）',
]
