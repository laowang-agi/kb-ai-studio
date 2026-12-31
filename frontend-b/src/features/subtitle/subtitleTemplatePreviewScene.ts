import { STANDARD_SUBTITLE_TEMPLATE_PREVIEW_VIDEO_URL } from '../../api/subtitleTemplate'
import type { SubtitleSegment } from '../../api/subtitle'

export const TEMPLATE_PREVIEW_TITLE_TEXT = '狗狗挑食？可能是你粮没选对'
export const TEMPLATE_PREVIEW_KEYWORD_TEXT = '重点提醒'

/** Pre-extracted keywords from TEMPLATE_PREVIEW_SEGMENTS via AI. */
export const TEMPLATE_PREVIEW_KEYWORDS: string[] = [
  '宠物医院', '博美', '营养不良', '挑食', '狗粮', '颗粒', '配方', '适口性', '过敏', '试吃装', '口味偏好',
]

/**
 * Real ASR segments from baseline_9x16.mp4 (processed with max_chars=18).
 * Generated via FasterWhisperTranscriber + SubtitleGenerator.
 */
export const TEMPLATE_PREVIEW_SEGMENTS: SubtitleSegment[] = [
  { text: '上周去宠物医院', start: 0.0, end: 1.215 },
  { text: '看到一个小姑娘抱着她的博美在后诊区', start: 1.215, end: 3.952 },
  { text: '狗狗瘦得皮薄骨头', start: 3.952, end: 5.32 },
  { text: '护士跟我说这是本月第七只因挑食导致营', start: 5.7, end: 8.666 },
  { text: '养不良来就诊的狗狗了', start: 8.666, end: 10.48 },
  { text: '我专门查了兽医协会的统计', start: 10.699, end: 12.849 },
  { text: '挑食问题在宠物狗中占比超过35%', start: 12.849, end: 15.66 },
  { text: '而其中80%的挑食行为跟选错狗粮直接', start: 16.179, end: 19.711 },
  { text: '相关', start: 19.711, end: 20.3 },
  { text: '你发现没有', start: 20.64, end: 21.474 },
  { text: '很多铲屎官总觉得是狗狗嘴刁', start: 21.474, end: 23.42 },
  { text: '其实真相往往是他们选狗粮的姿势不对', start: 23.76, end: 26.859 },
  { text: '比如那只博美', start: 26.859, end: 28.42 },
  { text: '主人一直给它买进口高端粮', start: 28.42, end: 30.199 },
  { text: '但狗狗就是不爱吃', start: 30.199, end: 31.42 },
  { text: '后来兽医发现', start: 31.42, end: 32.42 },
  { text: '这款粮的颗粒形状', start: 32.42, end: 33.899 },
  { text: '让小型犬咀嚼困难', start: 33.899, end: 35.74 },
  { text: '换了小颗粒配方', start: 35.74, end: 36.659 },
  { text: '第二天就正常进食了', start: 36.659, end: 38.079 },
  { text: '狗粮选错的背后', start: 38.56, end: 39.82 },
  { text: '其实是三个容易被忽略的细节', start: 39.82, end: 41.659 },
  { text: '第一', start: 41.659, end: 41.979 },
  { text: '颗粒大小不匹配', start: 41.979, end: 43.32 },
  { text: '像法斗巴哥这种短吻犬', start: 43.32, end: 45.039 },
  { text: '大颗粒根本咬不住', start: 45.039, end: 46.179 },
  { text: '第二', start: 46.179, end: 46.7 },
  { text: '配方不适合', start: 46.7, end: 47.619 },
  { text: '有些狗对某种肉类过敏', start: 47.619, end: 49.7 },
  { text: '就像人吃海鲜会起疹子一样', start: 49.7, end: 51.6 },
  { text: '第三', start: 51.6, end: 52.14 },
  { text: '适口性差异', start: 52.14, end: 53.219 },
  { text: '有些粮看着高大上', start: 53.219, end: 54.5 },
  { text: '但狗狗的味觉系统跟人类完全不同', start: 54.5, end: 56.659 },
  { text: '我有个简单的方法帮你判断', start: 57.119, end: 58.799 },
  { text: '把现在的狗粮换成小包装试吃装', start: 58.799, end: 60.799 },
  { text: '观察三天', start: 60.799, end: 61.46 },
  { text: '如果狗狗开始主动进食', start: 61.46, end: 63.52 },
  { text: '说明问题就出在原来的粮上', start: 63.52, end: 65.48 },
  { text: '要是还不行', start: 65.48, end: 66.18 },
  { text: '那可能要考虑健康问题了', start: 66.18, end: 67.799 },
  { text: '你家的狗狗最近吃饭情况怎么样', start: 68.319, end: 70.34 },
  { text: '有没有试过换小包装粮', start: 70.34, end: 72.079 },
  { text: '来测试它的真实口味偏好', start: 72.079, end: 73.799 },
]

export const TEMPLATE_PREVIEW_MAIN_TEXT = TEMPLATE_PREVIEW_SEGMENTS[0]?.text || '默认文本'

export const TEMPLATE_PREVIEW_VIDEO_URL = STANDARD_SUBTITLE_TEMPLATE_PREVIEW_VIDEO_URL

export function findTemplatePreviewSegmentIndex(currentTime: number): number {
  return TEMPLATE_PREVIEW_SEGMENTS.findIndex(
    (segment) => currentTime >= Number(segment.start || 0) && currentTime < Number(segment.end || 0),
  )
}

export function getTemplatePreviewTextAtTime(currentTime: number): string {
  const index = findTemplatePreviewSegmentIndex(currentTime)
  if (index < 0) return ''
  return String(TEMPLATE_PREVIEW_SEGMENTS[index]?.text || '')
}
