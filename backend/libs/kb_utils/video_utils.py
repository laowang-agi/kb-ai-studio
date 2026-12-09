"""
视频处理工具函数
"""

import cv2
from typing import Tuple


def get_video_info(video_path: str) -> Tuple[float, str, str, int]:
    """
    获取视频的帧率、分辨率、时长和总帧数

    Args:
        video_path: 视频文件路径

    Returns:
        tuple: (帧率, 分辨率, 时长, 总帧数)
            - 帧率: float, 如 25.0
            - 分辨率: str, 如 "1920x1080"
            - 时长: str, 如 "00:01:30"
            - 总帧数: int
    """
    video = cv2.VideoCapture(video_path)
    fps = round(video.get(cv2.CAP_PROP_FPS), 2)
    width = int(video.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(video.get(cv2.CAP_PROP_FRAME_HEIGHT))
    resolution = f"{width}x{height}"
    total_frames = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
    duration_seconds = round(total_frames / fps) if fps > 0 else 0
    hours = duration_seconds // 3600
    minutes = (duration_seconds % 3600) // 60
    seconds = duration_seconds % 60
    duration = f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    video.release()
    return fps, resolution, duration, total_frames
