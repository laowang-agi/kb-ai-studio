"""
TTS 服务模块 - 多方案声音克隆服务

支持两种 TTS 方案：
1. IndexTTS2 V2 - 情绪调节的中英文方案
   - 8 维情感向量控制
   - 中英文双语支持
   - 语速调节（0.1-2.0）
   - 低显存模式（2.4GB）

2. OmniVoice V3 - 多国语言+方言支持方案
   - 支持 600+ 语言
   - 支持粤语和部分中文方言
   - 跨语言声音克隆
   - 指令式控制
"""

import os
from pathlib import Path
from typing import Optional, List, Literal
from app.services.gpu_resource_manager import gpu_task
from libs.voicevloning.indextts2.inference_v2 import release_tts_v2_instance, tts_v2_infer
from libs.voicevloning.omnivoice.inference import (
    get_omnivoice_dialect_names,
    release_omnivoice_instance,
    tts_v3_infer,
)
from libs.voicevloning.omnivoice.language_utils import get_omnivoice_language_options


# TTS 方案类型
TTSEngine = Literal["indextts2", "cosyvoice3"]


class TTSService:
    """
    TTS 服务类 - 支持多方案声音克隆

    方案选择：
    - indextts2: 情绪调节的中英文方案
    - cosyvoice3: OmniVoice 多国语言+方言支持方案
    """

    def __init__(self, output_dir: str = "data/tts_outputs"):
        """
        初始化 TTS 服务

        Args:
            output_dir: 输出目录
        """
        self.output_dir = Path(output_dir)
        self._active_engine: Optional[TTSEngine] = None
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def _prepare_engine(self, engine: TTSEngine) -> None:
        if self._active_engine == engine:
            return
        if engine == "indextts2":
            release_omnivoice_instance()
        elif engine == "cosyvoice3":
            release_tts_v2_instance()
        self._active_engine = engine

    def clone_voice_v2(
        self,
        ref_audio_path: Optional[str],
        text: str,
        output_filename: Optional[str] = None,
        speaking_speed: float = 1.0,
        volume: float = 1.0,
        emo_vector: Optional[List[float]] = None,
        emo_audio_path: Optional[str] = None,
        emo_alpha: float = 1.0,
        low_vram: bool = True,
        verbose: bool = False,
        progress_callback=None,
    ) -> str:
        """
        IndexTTS2 V2 声音克隆（情绪调节的中英文方案）

        Args:
            ref_audio_path: 音色参考音频路径
            text: 要合成的文本（支持中英文）
            output_filename: 输出文件名（不含路径），默认自动生成
            speaking_speed: 语速 0.1~2.0, 默认1.0
            emo_vector: 8维情感向量 [喜,怒,哀,惧,厌恶,低落,惊喜,平静], 每个0~1
            emo_audio_path: 情感参考音频路径（与emo_vector二选一）
            emo_alpha: 情感强度 0~1
            low_vram: 是否开启低显存模式
            verbose: 是否打印详细日志

        Returns:
            输出音频文件的绝对路径
        """
        with gpu_task("tts"):
            self._prepare_engine("indextts2")

            if output_filename is None:
                import time
                timestamp = int(time.time() * 1000)
                output_filename = f"tts_v2_{timestamp}.wav"

            output_path = self.output_dir / output_filename

            result = tts_v2_infer(
                ref_audio=ref_audio_path,
                text=text,
                output_path=str(output_path),
                speaking_speed=speaking_speed,
                emo_vector=emo_vector,
                emo_audio=emo_audio_path,
                emo_alpha=emo_alpha,
                verbose=verbose,
                low_vram=low_vram,
                progress_callback=progress_callback,
            )
            self._apply_volume_multiplier(output_path, volume)
            return str(output_path.absolute())

    def _apply_volume_multiplier(self, audio_path: Path, volume: float) -> None:
        """Apply legacy-style post-generation volume scaling using pydub + dB gain."""
        if abs(volume - 1.0) < 1e-6:
            return
        if volume < 0:
            raise ValueError("volume must be >= 0")
        from pydub import AudioSegment
        import math

        audio_seg = AudioSegment.from_file(str(audio_path))
        if volume == 0:
            adjusted_audio = audio_seg - 120
        else:
            db_change = 20 * math.log10(volume)
            adjusted_audio = audio_seg + db_change
        adjusted_audio.export(str(audio_path), format="wav")

    def clone_voice_v3(
        self,
        ref_audio_path: str,
        text: str,
        output_filename: Optional[str] = None,
        prompt_text: str = "",
        speed: float = 1.0,
        volume: float = 1.0,
        mode: Literal["auto", "zero_shot", "cross_lingual", "instruct"] = "zero_shot",
        instruct_text: str = "",
        dialect: Optional[str] = None,
        language: Optional[str] = None,
        progress_callback=None,
    ) -> str:
        """
        OmniVoice V3 声音克隆（多国语言+方言支持方案）

        Args:
            ref_audio_path: 音色参考音频路径；auto / instruct 模式可为空
            text: 要合成的文本（支持多国语言）
            output_filename: 输出文件名（不含路径），默认自动生成
            prompt_text: 参考音频的文本内容（zero_shot 模式必填）
            speed: 语速，默认1.0
            mode: 推理模式
                - auto: 自动声音（不需要参考音频）
                - zero_shot: 零样本克隆（需要 ref_audio_path + prompt_text）
                - cross_lingual: 跨语言克隆（需要 ref_audio_path）
                - instruct: 指令式控制（可配参考音色，也可无参考音色做声音设计）
            instruct_text: 指令文本（instruct 模式使用）
            dialect: 方言名称（instruct 模式的快捷方式）
                支持: 粤语、东北话、甘肃话、贵州话、河南话、陕西话、四川话、
                     云南话、桂林话、济南话、石家庄话、宁夏话、青岛话

        Returns:
            输出音频文件的绝对路径
        """
        with gpu_task("tts"):
            self._prepare_engine("cosyvoice3")

            if output_filename is None:
                import time
                timestamp = int(time.time() * 1000)
                output_filename = f"tts_v3_{timestamp}.wav"

            output_path = self.output_dir / output_filename

            # 如果指定了方言，自动切换到 instruct 模式
            if dialect:
                mode = "instruct"

            result = tts_v3_infer(
                ref_audio=ref_audio_path,
                text=text,
                output_path=str(output_path),
                prompt_text=prompt_text,
                speed=speed,
                mode=mode,
                instruct_text=instruct_text,
                dialect=dialect,
                language=language,
                progress_callback=progress_callback,
            )
            self._apply_volume_multiplier(output_path, volume)
            return str(output_path.absolute())

    def clone_voice(
        self,
        ref_audio_path: str,
        text: str,
        engine: TTSEngine = "cosyvoice3",
        **kwargs
    ) -> str:
        """
        统一的声音克隆接口（自动路由到对应方案）

        Args:
            ref_audio_path: 音色参考音频路径
            text: 要合成的文本
            engine: TTS 引擎选择
                - "indextts2": IndexTTS2 V2（情绪调节的中英文方案）
                - "cosyvoice3": OmniVoice V3（多国语言+方言支持方案）
            **kwargs: 传递给具体引擎的参数

        Returns:
            输出音频文件的绝对路径
        """
        if engine == "indextts2":
            return self.clone_voice_v2(ref_audio_path, text, **kwargs)
        elif engine == "cosyvoice3":
            return self.clone_voice_v3(ref_audio_path, text, **kwargs)
        else:
            raise ValueError(f"Unsupported TTS engine: {engine}")

    @staticmethod
    def get_supported_dialects() -> List[str]:
        """获取 OmniVoice-backed V3 支持的方言列表"""
        return get_omnivoice_dialect_names()

    @staticmethod
    def get_supported_languages() -> List[dict]:
        """Return OmniVoice language options exposed to the reference clone UI."""
        return get_omnivoice_language_options()


# 全局单例
_tts_service = None


def get_tts_service() -> TTSService:
    """获取 TTS 服务单例"""
    global _tts_service
    if _tts_service is None:
        _tts_service = TTSService()
    return _tts_service

