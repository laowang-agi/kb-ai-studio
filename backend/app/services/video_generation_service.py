"""
数字人视频生成服务 - 5.0 模型方案

使用 tysync 5.0 模型驱动数字人口型
支持多镜头模式和背景替换
"""

import os
import sys
from pathlib import Path
from typing import Callable, Optional, Literal, Tuple
from app.services.gpu_resource_manager import (
    configure_lip_sync_cudnn,
    gpu_task,
    mark_lip_sync_memory_reservation_realized,
    release_background_models,
    release_lip_sync_models,
    worker_manages_lip_sync_residency,
)
from libs.tysync.dh_infer_threaded import start_thread_pools, hy_fun_threaded_pooled
from libs.voicevloning.multi_camera.video_merger import VideoMerger
from libs.voicevloning.multi_camera.video_group_manager import VideoGroupManager
from libs.kb_utils.ben2_background_remover import replace_video_background


class VideoGenerationService:
    """
    数字人视频生成服务类

    功能：
    - 使用音频驱动数字人口型（5.0 模型）
    - 支持 GFPGAN 超分辨率
    - 支持动作泛化
    - 支持多种贴回方式
    - 支持正序倒序循环
    - 支持多镜头模式
    - 支持背景替换（绿幕抠像）
    """

    def __init__(self):
        """初始化服务"""
        self._models_loaded = False

    def release_models(self) -> None:
        self._models_loaded = False

    @staticmethod
    def _runtime_models_loaded() -> bool:
        module = sys.modules.get("libs.tysync.dh_infer_threaded") or sys.modules.get("tysync.dh_infer_threaded")
        return bool(getattr(module, "models_loaded", False))

    def ensure_models_loaded(self) -> bool:
        """
        确保模型已加载

        Returns:
            bool: 模型加载是否成功
        """
        configure_lip_sync_cudnn()
        if self._models_loaded and not self._runtime_models_loaded():
            self._models_loaded = False
        if not self._models_loaded:
            self._models_loaded = start_thread_pools()
        if self._models_loaded and mark_lip_sync_memory_reservation_realized() is False:
            # A loaded runtime without its DB residency marker can overlap a
            # different model family in another process. Fail closed.
            self._models_loaded = False
            release_lip_sync_models()
            return False
        return self._models_loaded

    def generate_video(
        self,
        audio_path: str,
        digital_human_video_path: str,
        output_path: str,
        enable_gfpgan: bool = False,
        enable_motion: bool = False,
        start_frame: int = 0,
        batch_size: int = 16,
        paste_method: Literal["direct", "seamless", "mask", "mask_nose"] = "direct",
        pingpong_loop: bool = False,
        progress_callback: Optional[Callable[[Optional[float], str], None]] = None,
    ) -> tuple[bool, str]:
        """
        生成数字人视频

        Args:
            audio_path: 音频文件路径
            digital_human_video_path: 数字人视频路径（.mp4）
            output_path: 输出视频路径
            enable_gfpgan: 是否启用 GFPGAN 超分辨率
            enable_motion: 是否启用动作泛化
            start_frame: 起始帧（用于随机裁剪）
            batch_size: 批处理大小（根据显存调节，默认16）
            paste_method: 贴回方式
                - direct: 直接贴回
                - seamless: 无缝融合
                - mask: 遮罩融合
                - mask_nose: 遮罩融合（包含鼻子）
            pingpong_loop: 是否使用正序-倒序循环（False 则为正序-正序）

        Returns:
            tuple[bool, str]: (是否成功, 结果消息或错误信息)
        """
        with gpu_task("lip_sync"):
            try:
                configure_lip_sync_cudnn()
                # 验证输入
                if not os.path.exists(audio_path):
                    return False, f"音频文件不存在: {audio_path}"

                if not os.path.exists(digital_human_video_path):
                    return False, f"数字人视频不存在: {digital_human_video_path}"

                # 确保模型已加载
                if not self.ensure_models_loaded():
                    return False, "模型加载失败"

                # 确保输出目录存在
                output_dir = Path(output_path).parent
                output_dir.mkdir(parents=True, exist_ok=True)

                effective_batch_size = max(int(batch_size or 16), 1)
                from app.services.gpu_resource_manager import (
                    is_eager_vram_release_enabled,
                    is_low_vram_mode,
                )
                if is_eager_vram_release_enabled() or is_low_vram_mode():
                    cap_bs = 8
                    try:
                        import torch

                        if torch.cuda.is_available():
                            total_mb = int(torch.cuda.get_device_properties(0).total_memory // (1024 * 1024))
                            if total_mb <= 7680:
                                cap_bs = 2
                            elif total_mb <= 10240:
                                cap_bs = 4
                    except Exception:
                        cap_bs = 4
                    effective_batch_size = min(effective_batch_size, cap_bs)

                # 调用 5.0 模型推理
                status_code, result_message = hy_fun_threaded_pooled(
                    audio_path=audio_path,
                    drivered_path=digital_human_video_path,
                    output_file=output_path,
                    use_super_resolution=enable_gfpgan,
                    use_action_generalization=enable_motion,
                    start_frame=start_frame,
                    batch_size=effective_batch_size,
                    paste_method=paste_method,
                    pingpong_loop=pingpong_loop,
                    progress_callback=progress_callback,
                )

                if status_code == 0:
                    return True, output_path
                return False, result_message

            except Exception as e:
                return False, f"视频生成失败: {str(e)}"
            finally:
                self.release_models()
                # Server queue workers decide whether the next task can reuse
                # TYSync. Direct/local calls have no queue look-ahead, so they
                # must not leave the lip model resident after the request.
                if not worker_manages_lip_sync_residency():
                    release_lip_sync_models()

    def replace_background(
        self,
        input_video_path: str,
        output_video_path: str,
        bg_type: Literal["solid_color", "image", "video"],
        bg_color: Optional[str] = None,
        bg_image_path: Optional[str] = None,
        bg_video_path: Optional[str] = None,
        refine_foreground: bool = False
    ) -> Tuple[bool, str]:
        """
        替换视频背景（绿幕抠像）

        Args:
            input_video_path: 输入视频路径
            output_video_path: 输出视频路径
            bg_type: 背景类型（solid_color/image/video）
            bg_color: 背景颜色（十六进制，如 #FFFFFF）
            bg_image_path: 背景图片路径
            bg_video_path: 背景视频路径
            refine_foreground: 是否启用精细抠像

        Returns:
            tuple[bool, str]: (是否成功, 结果路径或错误信息)
        """
        if not os.path.exists(input_video_path):
            return False, f"输入视频不存在: {input_video_path}"

        # 确保输出目录存在
        output_dir = Path(output_video_path).parent
        output_dir.mkdir(parents=True, exist_ok=True)

        # This stage runs after lip inference in the same metahuman handler.
        # Drop TYSync (but never TTS) before switching GPU model families.
        release_lip_sync_models()
        with gpu_task("background"):
            try:
                result_path = replace_video_background(
                    input_video_path=input_video_path,
                    output_video_path=output_video_path,
                    bg_type=bg_type,
                    bg_color=bg_color,
                    bg_image_path=bg_image_path,
                    bg_video_path=bg_video_path,
                    refine_foreground=refine_foreground
                )
                return True, result_path
            except Exception as e:
                return False, f"背景替换失败: {str(e)}"
            finally:
                # BEN2 is not part of the approved persistent model set.  A
                # failed/partial load must not contaminate the next GPU task.
                release_background_models()

    def get_video_groups(self, video_groups_dir: str = "assets/video_groups") -> list[dict]:
        """
        获取所有视频组

        Args:
            video_groups_dir: 视频组目录

        Returns:
            list[dict]: 视频组列表
        """
        try:
            manager = VideoGroupManager(video_groups_dir)
            group_names = manager.get_video_groups()

            groups = []
            for name in group_names:
                group_info = manager.get_video_group(name)
                if group_info:
                    total_duration = sum(v["duration"] for v in group_info["videos"])
                    groups.append({
                        "name": name,
                        "video_count": len(group_info["videos"]),
                        "total_duration": total_duration
                    })
            return groups
        except Exception as e:
            print(f"获取视频组列表失败: {e}")
            return []


# 全局单例
_video_generation_service = None


def get_video_generation_service() -> VideoGenerationService:
    """获取视频生成服务单例"""
    global _video_generation_service
    if _video_generation_service is None:
        _video_generation_service = VideoGenerationService()
    return _video_generation_service
