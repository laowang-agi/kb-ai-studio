"""
数字人口型驱动服务

负责调用底层的口型驱动模型进行视频生成
"""

import os
import random
from pathlib import Path
from typing import Tuple, Optional, Literal
from app.services.gpu_resource_manager import (
    configure_lip_sync_cudnn,
    gpu_task,
    mark_lip_sync_memory_reservation_realized,
    release_background_models,
    release_lip_sync_models,
    worker_manages_lip_sync_residency,
)
from libs.tysync.dh_infer_threaded import start_thread_pools, hy_fun_threaded_pooled
from libs.kb_utils.video_utils import get_video_info
from libs.kb_utils.ben2_background_remover import replace_video_background


class LipSyncService:
    """
    数字人口型驱动服务类

    功能：
    - 初始化模型线程池
    - 执行口型驱动任务
    - 管理输出文件
    """

    def __init__(self):
        """初始化服务"""
        self._models_initialized = False

    def release_models(self) -> None:
        self._models_initialized = False

    def initialize_models(self) -> bool:
        """
        初始化模型和线程池

        Returns:
            bool: 是否成功初始化
        """
        if self._models_initialized:
            if mark_lip_sync_memory_reservation_realized() is False:
                self._models_initialized = False
                release_lip_sync_models()
                return False
            return True

        try:
            configure_lip_sync_cudnn()
            success = start_thread_pools()
            if success:
                self._models_initialized = True
                if mark_lip_sync_memory_reservation_realized() is False:
                    self._models_initialized = False
                    release_lip_sync_models()
                    return False
                print("[LipSyncService] 模型和线程池初始化成功")
            else:
                print("[LipSyncService] 模型和线程池初始化失败")
            return success
        except Exception as e:
            print(f"[LipSyncService] 初始化异常: {e}")
            return False

    def generate_lip_sync_video(
        self,
        video_path: str,
        audio_path: str,
        output_path: str,
        use_super_resolution: bool = False,
        use_action_generalization: bool = False,
        use_random_start: bool = False,
        pingpong_loop: bool = False,
        batch_size: int = 8,
        paste_method: str = "direct",
        # 背景替换参数
        enable_background_replace: bool = False,
        bg_type: Optional[Literal["solid_color", "image", "video"]] = None,
        bg_color: Optional[str] = None,
        bg_image_path: Optional[str] = None,
        bg_video_path: Optional[str] = None,
        refine_foreground: bool = False
    ) -> Tuple[int, str]:
        """
        生成口型驱动视频

        Args:
            video_path: 驱动视频路径（数字人视频）
            audio_path: 音频文件路径
            output_path: 输出视频路径
            use_super_resolution: 是否开启画质增强
            use_action_generalization: 是否开启动作泛化
            use_random_start: 是否随机选择起始帧
            pingpong_loop: 是否开启正序倒序循环
            batch_size: 批处理大小
            paste_method: 贴回方式 (direct/poisson)

        Returns:
            Tuple[int, str]: (状态码, 消息)
                状态码: 0=成功, 1=失败
        """
        status_code = 1
        result_message = ""
        with gpu_task("lip_sync"):
            try:
                configure_lip_sync_cudnn()
                # 确保模型已初始化
                if not self._models_initialized:
                    if not self.initialize_models():
                        return 1, "模型初始化失败"

                # 验证输入文件
                if not os.path.exists(video_path):
                    return 1, f"视频文件不存在: {video_path}"

                if not os.path.exists(audio_path):
                    return 1, f"音频文件不存在: {audio_path}"

                # 确保输出目录存在
                output_dir = os.path.dirname(output_path)
                if output_dir:
                    os.makedirs(output_dir, exist_ok=True)

                # 处理随机起始帧
                start_frame = 0
                if use_random_start:
                    try:
                        video_fps, _, _, video_frame_num = get_video_info(video_path)
                        if video_frame_num > 0:
                            start_frame = random.randint(0, video_frame_num - 1)
                            print(f"[LipSyncService] 随机选择的起始帧: {start_frame}")
                    except Exception as e:
                        print(f"[LipSyncService] 获取视频信息失败: {e}")
                        # 继续执行，使用默认起始帧 0

                # 调用底层口型驱动函数
                status_code, result_message = hy_fun_threaded_pooled(
                    audio_path=audio_path,
                    drivered_path=video_path,
                    output_file=output_path,
                    use_super_resolution=use_super_resolution,
                    use_action_generalization=use_action_generalization,
                    start_frame=start_frame,
                    batch_size=batch_size,
                    paste_method=paste_method,
                    pingpong_loop=pingpong_loop
                )

                if status_code != 0:
                    return status_code, result_message
            except Exception as e:
                error_msg = f"Lip-sync generation failed: {str(e)}"
                print(f"[LipSyncService] {error_msg}")
                return 1, error_msg
            finally:
                self.release_models()
                # Only the two registered metahuman handlers have worker
                # look-ahead and may retain TYSync for an immediate next lip.
                # Background replacement always switches model families.
                if enable_background_replace or not worker_manages_lip_sync_residency():
                    release_lip_sync_models()

        if not enable_background_replace:
            return status_code, result_message
        if not bg_type:
            return 1, "启用背景替换需要指定背景类型"

        # Background inference owns a separate family slot.  It must not run
        # under a row still advertised to other workers as lip-sync capacity.
        output_dir = os.path.dirname(output_path)
        output_filename = os.path.basename(output_path)
        bg_output_filename = output_filename.replace(".mp4", "_bg.mp4")
        bg_output_path = os.path.join(output_dir, bg_output_filename)
        with gpu_task("background"):
            try:
                print(f"[LipSyncService] 开始背景替换: {bg_type}")
                result_path = replace_video_background(
                    input_video_path=output_path,
                    output_video_path=bg_output_path,
                    bg_type=bg_type,
                    bg_color=bg_color,
                    bg_image_path=bg_image_path,
                    bg_video_path=bg_video_path,
                    refine_foreground=refine_foreground
                )
                print(f"[LipSyncService] 背景替换完成: {result_path}")

                # 删除原始文件，使用背景替换后的文件
                if os.path.exists(output_path):
                    os.remove(output_path)
                os.rename(bg_output_path, output_path)
                return 0, f"口型驱动和背景替换完成: {output_path}"
            except Exception as e:
                error_msg = f"Background replacement failed: {str(e)}"
                print(f"[LipSyncService] {error_msg}")
                return 1, error_msg
            finally:
                release_background_models()


# 全局单例
_lip_sync_service = None


def get_lip_sync_service() -> LipSyncService:
    """获取口型驱动服务单例"""
    global _lip_sync_service
    if _lip_sync_service is None:
        _lip_sync_service = LipSyncService()
    return _lip_sync_service
