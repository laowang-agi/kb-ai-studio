# -*- coding: utf-8 -*-
"""
视频拼接器
"""

import os
import json
import random
import subprocess
from typing import List, Dict, Optional
from .video_utils import get_video_info, extract_video_segment, get_ffmpeg_path


# 切镜节奏预设：基于行业短视频口播平均节奏
# min_dur / max_dur 单位秒，约束单段时长区间；avg_dur 用于估算总段数
TEMPO_PRESETS: Dict[str, Dict[str, float]] = {
    "fast_sales": {"min_dur": 1.2, "max_dur": 4.0, "avg_dur": 2.15},
    "knowledge": {"min_dur": 1.5, "max_dur": 6.0, "avg_dur": 3.0},
    "story": {"min_dur": 2.0, "max_dur": 8.0, "avg_dur": 3.75},
    "news": {"min_dur": 2.5, "max_dur": 10.0, "avg_dur": 5.0},
}


def get_tempo_preset(cut_tempo: Optional[str]) -> Dict[str, float]:
    """根据 tempo 名称返回预设参数，未识别时退回 knowledge"""
    key = (cut_tempo or "knowledge").strip().lower()
    return TEMPO_PRESETS.get(key, TEMPO_PRESETS["knowledge"])


class VideoMerger:
    """视频拼接器"""

    def __init__(self, output_dir: str = "results"):
        """
        初始化视频拼接器

        Args:
            output_dir: 输出目录
        """
        self.output_dir = output_dir
        os.makedirs(output_dir, exist_ok=True)

    def merge_videos(
        self,
        video_paths: List[str],
        target_duration: float,
        output_path: str,
        cut_tempo: Optional[str] = "knowledge",
    ) -> Dict:
        """
        拼接多个视频以匹配目标时长

        Args:
            video_paths: 视频文件路径列表
            target_duration: 目标时长(秒)
            output_path: 输出视频路径

        Returns:
            拼接信息字典:
            {
                'output_path': str,
                'total_duration': float,
                'segments': [
                    {
                        'video_path': str,
                        'start_time': float,
                        'duration': float,
                        'index': int
                    }
                ]
            }

        Raises:
            ValueError: 参数验证失败
            RuntimeError: 拼接失败
        """
        # 参数验证
        if not video_paths:
            raise ValueError("❌ 没有选择任何视频")

        if target_duration <= 0:
            raise ValueError(f"❌ 音频时长有问题: {target_duration}秒")

        # 确保输出目录存在
        output_dir = os.path.dirname(output_path)
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)

        # 1. 获取所有视频信息（保持原顺序作为镜头池）
        video_infos = []
        for video_path in video_paths:
            try:
                info = get_video_info(video_path)
                video_infos.append(info)
            except Exception as e:
                video_name = os.path.basename(video_path)
                raise RuntimeError(f"❌ 读取视频 {video_name} 时出错了: {e}")

        # 2. 基于切镜节奏规划时间轴片段（节奏脱钩于视频数量）
        tempo_preset = get_tempo_preset(cut_tempo)
        segments = self._plan_segments(
            video_paths=video_paths,
            video_infos=video_infos,
            target_duration=float(target_duration),
            tempo_preset=tempo_preset,
        )

        total_allocated = sum(seg['duration'] for seg in segments)

        # 3. 统一分辨率和帧率
        min_width = min(info['width'] for info in video_infos)
        min_height = min(info['height'] for info in video_infos)
        target_fps = 25

        # 4. 提取并统一格式的视频片段
        temp_dir = os.path.join(self.output_dir, "temp_segments")
        os.makedirs(temp_dir, exist_ok=True)

        segment_files = []
        try:
            for i, segment in enumerate(segments):
                temp_output = os.path.join(temp_dir, f"segment_{i}.mp4")

                extract_video_segment(
                    video_path=segment['video_path'],
                    output_path=temp_output,
                    start_time=segment['start_time'],
                    duration=segment['duration'],
                    target_fps=target_fps,
                    target_width=min_width,
                    target_height=min_height
                )

                segment_files.append(temp_output)

            # 5. 拼接所有片段
            self._concat_videos(segment_files, output_path)

            # 6. 生成拼接日志
            merge_info = {
                'output_path': output_path,
                'total_duration': total_allocated,
                'target_duration': target_duration,
                'resolution': f"{min_width}x{min_height}",
                'fps': target_fps,
                'cut_tempo': (cut_tempo or 'knowledge'),
                'segments': segments,
            }

            # 保存日志
            log_path = output_path.replace('.mp4', '_merge_log.json')
            with open(log_path, 'w', encoding='utf-8') as f:
                json.dump(merge_info, f, ensure_ascii=False, indent=2)

            return merge_info

        finally:
            # 清理临时文件
            for temp_file in segment_files:
                if os.path.exists(temp_file):
                    try:
                        os.remove(temp_file)
                    except:
                        pass

            # 清理临时目录
            if os.path.exists(temp_dir):
                try:
                    os.rmdir(temp_dir)
                except:
                    pass

    def _plan_segments(
        self,
        video_paths: List[str],
        video_infos: List[Dict],
        target_duration: float,
        tempo_preset: Dict[str, float],
    ) -> List[Dict]:
        """根据节奏预设规划切镜时间轴

        规则：
        - 单段时长在 [min_dur, max_dur] 区间内随机
        - 同一视频不连续出现超过 2 次（仅 1 个视频时跳过此规则）
        - 同一时长不连续重复超过 2 次（0.1s 容忍度）
        - 段时长超过视频实长时按视频实长截断；从随机起点裁剪
        - 段累加接近 target_duration 时把余量并入最后一段（保证总长精确）
        """
        min_dur = float(tempo_preset["min_dur"])
        max_dur = float(tempo_preset["max_dur"])

        segments: List[Dict] = []
        last_durations: List[float] = []
        last_video_idx = -1
        same_video_streak = 0

        only_one_video = len(video_paths) == 1

        # 兜底：若所有视频实长都 < min_dur，强制使用最长视频的实长
        max_video_dur = max((float(info['duration']) for info in video_infos), default=0.0)
        effective_min = min(min_dur, max(0.5, max_video_dur))

        while True:
            remaining = target_duration - sum(seg['duration'] for seg in segments)
            if remaining <= 0.05:
                break

            # 余量太小时直接并入上一段（避免出现 <min_dur 的尾巴）
            if remaining < effective_min and segments:
                last = segments[-1]
                v_dur = float(video_infos[last['video_index']]['duration'])
                # 检查 last 段是否还能在源视频里再吃下 remaining
                if last['start_time'] + last['duration'] + remaining <= v_dur:
                    last['duration'] = round(last['duration'] + remaining, 3)
                else:
                    # 源视频吃不下，就强制保留 remaining 时长（视频会被自然截断/循环）
                    last['duration'] = round(last['duration'] + remaining, 3)
                break

            # 选择本段时长
            upper = min(max_dur, remaining)
            lower = min(effective_min, upper)
            if upper <= lower:
                seg_dur = upper
            else:
                seg_dur = self._sample_duration(lower, upper, last_durations)

            # 选择视频
            candidates = list(range(len(video_paths)))
            if not only_one_video and same_video_streak >= 2 and last_video_idx >= 0:
                candidates = [i for i in candidates if i != last_video_idx]
                if not candidates:
                    candidates = list(range(len(video_paths)))

            # 优先挑能完整放下 seg_dur 的视频
            ample = [i for i in candidates if float(video_infos[i]['duration']) >= seg_dur]
            chosen_idx = random.choice(ample) if ample else random.choice(candidates)

            v_dur = float(video_infos[chosen_idx]['duration'])
            actual_dur = min(seg_dur, v_dur)
            if actual_dur < effective_min:
                actual_dur = min(effective_min, v_dur)

            # 起点随机化（不超出视频末尾）
            max_start = max(0.0, v_dur - actual_dur)
            start_offset = round(random.uniform(0.0, max_start), 3) if max_start > 0 else 0.0

            segments.append({
                'video_index': chosen_idx,
                'video_path': video_paths[chosen_idx],
                'start_time': start_offset,
                'duration': round(actual_dur, 3),
                'index': len(segments),
            })

            last_durations.append(round(actual_dur, 3))
            if last_video_idx == chosen_idx:
                same_video_streak += 1
            else:
                same_video_streak = 1
            last_video_idx = chosen_idx

            # 防御：当片段已经覆盖目标时长就停
            if sum(seg['duration'] for seg in segments) >= target_duration - 0.01:
                break

        return segments

    @staticmethod
    def _sample_duration(lower: float, upper: float, last_durations: List[float]) -> float:
        """在 [lower, upper] 区间采样时长，尽量避免连续 3 段时长相同"""
        for _ in range(8):
            value = round(random.uniform(lower, upper), 2)
            if len(last_durations) >= 2:
                a, b = last_durations[-1], last_durations[-2]
                if abs(a - value) < 0.1 and abs(b - value) < 0.1:
                    continue
            return value
        return round(random.uniform(lower, upper), 2)

    def _concat_videos(self, video_files: List[str], output_path: str):
        """
        使用 FFmpeg concat 拼接视频

        Args:
            video_files: 视频文件列表
            output_path: 输出路径

        Raises:
            RuntimeError: FFmpeg 执行失败
        """
        # 创建 concat 文件列表
        concat_file = os.path.join(self.output_dir, "concat_list.txt")

        try:
            with open(concat_file, 'w', encoding='utf-8') as f:
                for video_file in video_files:
                    # FFmpeg concat 需要使用绝对路径或相对路径
                    abs_path = os.path.abspath(video_file)
                    # Windows 路径需要转义反斜杠
                    abs_path = abs_path.replace('\\', '/')
                    f.write(f"file '{abs_path}'\n")

            # 使用 FFmpeg concat demuxer 拼接
            cmd = [
                get_ffmpeg_path(),
                '-y',
                '-f', 'concat',
                '-safe', '0',
                '-i', concat_file,
                '-c', 'copy',
                output_path
            ]

            result = subprocess.run(cmd, capture_output=True, text=True, check=True)

        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"视频拼接失败: {e.stderr}")

        finally:
            # 清理 concat 文件
            if os.path.exists(concat_file):
                try:
                    os.remove(concat_file)
                except:
                    pass

