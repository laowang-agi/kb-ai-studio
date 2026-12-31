# -*- coding: utf-8 -*-
"""
视频工具函数
"""

import os
import json
import subprocess
import shutil
from typing import Dict, List, Tuple, Optional

try:
    from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path, resolve_ffprobe_path
except ImportError:
    from kb_utils.ffmpeg_resolver import resolve_ffmpeg_path, resolve_ffprobe_path


def get_ffprobe_path() -> str:
    """
    获取 ffprobe 可执行文件路径

    Returns:
        ffprobe 路径
    """
    return resolve_ffprobe_path()


def get_ffmpeg_path() -> str:
    """
    获取 ffmpeg 可执行文件路径
    """
    return resolve_ffmpeg_path()


def get_video_info(video_path: str) -> Dict:
    """
    获取视频信息

    Args:
        video_path: 视频文件路径

    Returns:
        包含视频信息的字典:
        {
            'path': str,           # 视频路径
            'duration': float,     # 时长(秒)
            'width': int,          # 宽度
            'height': int,         # 高度
            'resolution': str,     # 分辨率字符串 "宽x高"
            'fps': float,          # 帧率
            'orientation': str     # 方向 'landscape' 或 'portrait'
        }

    Raises:
        FileNotFoundError: 视频文件不存在
        RuntimeError: ffprobe 执行失败
    """
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"视频文件不存在: {video_path}")

    # 使用 ffprobe 获取视频信息
    ffprobe = get_ffprobe_path()
    cmd = [
        ffprobe,
        '-v', 'quiet',
        '-print_format', 'json',
        '-show_format',
        '-show_streams',
        video_path
    ]

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True, encoding='utf-8', errors='ignore')
        probe_data = json.loads(result.stdout)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"ffprobe 执行失败: {e.stderr}")
    except json.JSONDecodeError as e:
        # JSON 解析失败时，尝试保存原始输出用于调试
        import tempfile
        debug_file = tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8')
        debug_file.write(result.stdout)
        debug_file.close()
        raise RuntimeError(f"解析 ffprobe 输出失败: {e}\n调试信息已保存到: {debug_file.name}\n视频路径: {video_path}")

    # 查找视频流
    video_stream = None
    for stream in probe_data.get('streams', []):
        if stream.get('codec_type') == 'video':
            video_stream = stream
            break

    if not video_stream:
        raise RuntimeError(f"未找到视频流: {video_path}")

    # 提取信息
    width = int(video_stream.get('width', 0))
    height = int(video_stream.get('height', 0))

    # 获取帧率
    fps_str = video_stream.get('r_frame_rate', '25/1')
    if '/' in fps_str:
        num, den = map(int, fps_str.split('/'))
        fps = num / den if den != 0 else 25.0
    else:
        fps = float(fps_str)

    # 获取时长
    duration = float(probe_data.get('format', {}).get('duration', 0))

    # 判断方向
    if width > height:
        orientation = 'landscape'
    elif width < height:
        orientation = 'portrait'
    else:
        orientation = 'square'

    return {
        'path': video_path,
        'duration': duration,
        'width': width,
        'height': height,
        'resolution': f"{width}x{height}",
        'fps': fps,
        'orientation': orientation
    }


def check_videos_orientation_consistent(video_paths: List[str]) -> Tuple[bool, Optional[str]]:
    """
    检查多个视频的方向是否一致

    Args:
        video_paths: 视频文件路径列表

    Returns:
        (是否一致, 错误信息)
        - 如果一致: (True, None)
        - 如果不一致: (False, "错误描述")

    Raises:
        ValueError: 视频列表为空
    """
    if not video_paths:
        raise ValueError("视频列表不能为空")

    try:
        # 获取所有视频信息
        video_infos = [get_video_info(path) for path in video_paths]

        # 检查方向是否一致
        orientations = [info['orientation'] for info in video_infos]
        first_orientation = orientations[0]

        if all(o == first_orientation for o in orientations):
            return True, None

        # 找出不一致的视频
        inconsistent = []
        orientation_names = {
            'portrait': '竖屏',
            'landscape': '横屏'
        }

        for i, (path, orientation) in enumerate(zip(video_paths, orientations), 1):
            if orientation != first_orientation:
                orientation_cn = orientation_names.get(orientation, orientation)
                inconsistent.append(f"  • {os.path.basename(path)} 是{orientation_cn}视频")

        first_orientation_cn = orientation_names.get(first_orientation, first_orientation)
        error_msg = f"❌ 视频方向不统一，无法拼接\n\n第1个视频是{first_orientation_cn}，但后面有些视频是另一个方向：\n" + "\n".join(inconsistent)
        error_msg += f"\n\n💡 建议：请确保所有视频都是{first_orientation_cn}，或者都是{'横屏' if first_orientation_cn == '竖屏' else '竖屏'}"
        return False, error_msg

    except Exception as e:
        return False, f"检查视频时出了点问题: {str(e)}"


def extract_video_segment(
    video_path: str,
    output_path: str,
    start_time: float,
    duration: float,
    target_fps: int = 25,
    target_width: Optional[int] = None,
    target_height: Optional[int] = None
) -> str:
    """
    从视频中提取片段并统一格式

    Args:
        video_path: 源视频路径
        output_path: 输出视频路径
        start_time: 开始时间(秒)
        duration: 持续时间(秒)
        target_fps: 目标帧率，默认 25
        target_width: 目标宽度，None 表示保持原始
        target_height: 目标高度，None 表示保持原始

    Returns:
        输出视频路径

    Raises:
        FileNotFoundError: 源视频不存在
        ValueError: 时间参数不合法
        RuntimeError: FFmpeg 执行失败
    """
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"源视频不存在: {video_path}")

    # 验证时间参数
    if start_time < 0:
        raise ValueError(f"开始时间不能为负数: {start_time}")
    if duration <= 0:
        raise ValueError(f"持续时间必须大于 0: {duration}")

    # 确保输出目录存在
    output_dir = os.path.dirname(output_path)
    if output_dir:  # 只有当目录路径非空时才创建
        os.makedirs(output_dir, exist_ok=True)

    # 构建 FFmpeg 命令
    cmd = [
        get_ffmpeg_path(),
        '-y',  # 覆盖输出文件
        '-ss', str(start_time),
        '-t', str(duration),
        '-i', video_path,
        '-r', str(target_fps),
    ]

    # 如果指定了目标分辨率，添加缩放滤镜
    if target_width and target_height:
        # 使用 scale 滤镜，保持宽高比，居中填充
        vf = f"scale={target_width}:{target_height}:force_original_aspect_ratio=decrease,pad={target_width}:{target_height}:(ow-iw)/2:(oh-ih)/2"
        cmd.extend(['-vf', vf])

    # 输出参数
    cmd.extend([
        '-c:v', 'libx264',
        '-preset', 'medium',
        '-crf', '23',
        '-c:a', 'aac',
        '-b:a', '128k',
        output_path
    ])

    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        return output_path
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"FFmpeg 执行失败: {e.stderr}")
