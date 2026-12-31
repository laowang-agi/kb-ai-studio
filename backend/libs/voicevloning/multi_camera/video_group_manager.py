# -*- coding: utf-8 -*-
"""
视频组管理器
"""

import os
import json
import shutil
import subprocess
from typing import Dict, List, Optional
from .video_utils import get_video_info, check_videos_orientation_consistent, get_ffmpeg_path


class VideoGroupManager:
    """视频组管理器"""

    def __init__(self, base_dir: str = "assets/video_groups"):
        """
        初始化视频组管理器

        Args:
            base_dir: 视频组存储根目录
        """
        self.base_dir = base_dir
        self.config_file = os.path.join(base_dir, "video_groups.json")

        # 确保目录存在
        os.makedirs(base_dir, exist_ok=True)

        # 加载或初始化配置
        self._load_config()

    def _load_config(self):
        """加载配置文件"""
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    self.config = json.load(f)
            except Exception as e:
                print(f"加载配置文件失败: {e}，使用空配置")
                self.config = {"groups": {}}
        else:
            self.config = {"groups": {}}

    def _save_config(self):
        """保存配置文件"""
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(self.config, f, ensure_ascii=False, indent=2)
        except Exception as e:
            raise RuntimeError(f"保存配置文件失败: {e}")

    def _generate_thumbnail(self, video_path: str, output_path: str, time_offset: float = 1.0):
        """
        生成视频缩略图

        Args:
            video_path: 视频文件路径
            output_path: 缩略图输出路径
            time_offset: 截取时间点(秒)
        """
        # 确保输出目录存在
        output_dir = os.path.dirname(output_path)
        if output_dir:
            os.makedirs(output_dir, exist_ok=True)

        # 使用 ffmpeg 生成缩略图
        cmd = [
            get_ffmpeg_path(),
            '-y',  # 覆盖输出文件
            '-ss', str(time_offset),
            '-i', video_path,
            '-vframes', '1',
            '-vf', 'scale=320:-1',  # 宽度 320，高度自适应
            output_path
        ]

        try:
            subprocess.run(cmd, capture_output=True, text=True, check=True)
        except subprocess.CalledProcessError as e:
            raise RuntimeError(f"生成缩略图失败: {e.stderr}")

    def add_video_group(self, group_name: str, video_files: List[str]) -> Dict:
        """
        添加视频组

        Args:
            group_name: 视频组名称
            video_files: 视频文件路径列表

        Returns:
            视频组信息字典

        Raises:
            ValueError: 参数验证失败
            RuntimeError: 操作失败
        """
        # 参数验证
        if not group_name or not group_name.strip():
            raise ValueError("❌ 请输入视频组名称")

        group_name = group_name.strip()

        if group_name in self.config["groups"]:
            raise ValueError(f"❌ 视频组 '{group_name}' 已经存在了，请换个名字")

        if not video_files or len(video_files) < 2:
            raise ValueError("❌ 至少要上传 2 个视频才能创建视频组哦")

        if len(video_files) > 5:
            raise ValueError("❌ 最多只能上传 5 个视频，请删除一些后再试")

        # 检查所有视频文件是否存在
        for video_file in video_files:
            if not os.path.exists(video_file):
                raise FileNotFoundError(f"视频文件不存在: {video_file}")

        # 检查视频方向一致性
        is_consistent, error_msg = check_videos_orientation_consistent(video_files)
        if not is_consistent:
            raise ValueError(error_msg)

        # 创建视频组目录
        group_dir = os.path.join(self.base_dir, group_name)
        os.makedirs(group_dir, exist_ok=True)

        try:
            # 复制视频文件并提取信息
            videos_info = []
            for i, video_file in enumerate(video_files, 1):
                # 获取视频信息
                video_info = get_video_info(video_file)

                # 生成新文件名
                ext = os.path.splitext(video_file)[1]
                new_filename = f"video_{i}{ext}"
                new_path = os.path.join(group_dir, new_filename)

                # 复制视频文件
                shutil.copy2(video_file, new_path)

                # 生成缩略图
                thumbnail_filename = f"video_{i}_thumb.jpg"
                thumbnail_path = os.path.join(group_dir, thumbnail_filename)
                self._generate_thumbnail(new_path, thumbnail_path)

                # 保存视频信息
                videos_info.append({
                    "index": i,
                    "filename": new_filename,
                    "thumbnail": thumbnail_filename,
                    "duration": video_info["duration"],
                    "resolution": video_info["resolution"],
                    "fps": video_info["fps"],
                    "orientation": video_info["orientation"]
                })

            # 保存到配置
            group_info = {
                "name": group_name,
                "video_count": len(videos_info),
                "videos": videos_info,
                "orientation": videos_info[0]["orientation"]
            }

            self.config["groups"][group_name] = group_info
            self._save_config()

            return group_info

        except Exception as e:
            # 清理已创建的目录
            if os.path.exists(group_dir):
                shutil.rmtree(group_dir)
            raise RuntimeError(f"添加视频组失败: {e}")

    def get_video_groups(self) -> List[str]:
        """
        获取所有视频组名称列表

        Returns:
            视频组名称列表
        """
        return list(self.config["groups"].keys())

    def get_video_group(self, group_name: str) -> Optional[Dict]:
        """
        获取指定视频组信息

        Args:
            group_name: 视频组名称

        Returns:
            视频组信息字典，如果不存在返回 None
        """
        return self.config["groups"].get(group_name)

    def delete_video_group(self, group_name: str) -> bool:
        """
        删除视频组

        Args:
            group_name: 视频组名称

        Returns:
            是否删除成功

        Raises:
            ValueError: 视频组不存在
        """
        if group_name not in self.config["groups"]:
            raise ValueError(f"❌ 找不到视频组 '{group_name}'，可能已经被删除了")

        # 删除视频组目录
        group_dir = os.path.join(self.base_dir, group_name)
        if os.path.exists(group_dir):
            shutil.rmtree(group_dir)

        # 从配置中删除
        del self.config["groups"][group_name]
        self._save_config()

        return True
