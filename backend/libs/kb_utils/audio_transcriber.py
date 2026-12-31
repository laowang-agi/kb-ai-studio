"""
SenseVoice 音频转文字模块
支持多语言识别、情绪检测、事件检测
"""

import gc
import os
import sys
import re
from pathlib import Path
from typing import Union, Optional, Dict, Any, List
import subprocess

try:
    from libs.kb_utils.ffmpeg_resolver import resolve_ffmpeg_path
except ImportError:
    from kb_utils.ffmpeg_resolver import resolve_ffmpeg_path


class AudioTranscriber:
    """
    音频转文字类
    基于 SenseVoice 实现高质量语音识别
    """
    
    def __init__(
        self,
        model_name: str = None,
        device: str = "cuda:0",
        batch_size: int = 1,
        use_itn: bool = True,
        ban_emo_unk: bool = False,
        verbose: bool = False
    ):
        """
        初始化转录器
        
        Args:
            model_name: 模型名称或路径
                - None: 自动使用本地模型 (models/sensevoice/SenseVoiceSmall)
                - "iic/SenseVoiceSmall": 从 ModelScope 下载
                - 自定义路径: 使用指定的本地模型
            device: 设备，"cuda:0" 或 "cpu"
            batch_size: 批处理大小
            use_itn: 是否使用逆文本归一化（数字转换）
            ban_emo_unk: 是否禁止未知情绪
            verbose: 是否显示详细日志（默认 False，简洁模式）
        """
        # 自动检测本地模型
        if model_name is None:
            project_root = Path(__file__).parent.parent
            local_model = project_root / "models" / "sensevoice" / "SenseVoiceSmall"
            if local_model.exists():
                self.model_name = str(local_model)
                # 简洁模式下不显示模型路径
                if verbose:
                    print(f"[成功] 使用本地模型: {self.model_name}")
            else:
                self.model_name = "iic/SenseVoiceSmall"
                if verbose:
                    print(f"[警告] 本地模型不存在，将从 ModelScope 下载")
        else:
            self.model_name = model_name
        
        self.device = device
        self.batch_size = batch_size
        self.use_itn = use_itn
        self.ban_emo_unk = ban_emo_unk
        self.model = None
        self.verbose = verbose
        
        # 延迟加载模型（首次使用时加载）
        self._model_loaded = False
    
    def _load_model(self):
        """延迟加载模型"""
        if self._model_loaded:
            return
        
        try:
            # 抑制 funasr 的详细输出（必须在 import 之前设置）
            import warnings
            import logging
            import os as os_module
            warnings.filterwarnings('ignore')
            logging.getLogger('funasr').setLevel(logging.ERROR)
            
            # 抑制 funasr 的版本检查输出
            if not self.verbose:
                # 临时重定向 stdout 和 stderr
                import sys
                from io import StringIO
                old_stdout = sys.stdout
                old_stderr = sys.stderr
                sys.stdout = StringIO()
                sys.stderr = StringIO()
            
            from funasr import AutoModel
            from funasr.utils.postprocess_utils import rich_transcription_postprocess
            
            if self.verbose:
                # 恢复输出以显示加载信息
                sys.stdout = old_stdout
                sys.stderr = old_stderr
                print(f"正在加载 SenseVoice 模型: {self.model_name}")
                print(f"设备: {self.device}")
            
            self.model = AutoModel(
                model=self.model_name,
                device=self.device,
                disable_update=True,  # 禁用更新检查
                disable_pbar=True,    # 禁用进度条
            )
            
            # 恢复输出
            if not self.verbose:
                sys.stdout = old_stdout
                sys.stderr = old_stderr
            
            self.postprocess = rich_transcription_postprocess
            self._model_loaded = True
            
            if self.verbose:
                print("[成功] 模型加载成功！")
            
        except ImportError as e:
            raise ImportError(
                "[错误] FunASR 未安装！\n"
                "请运行: python install_sensevoice.py\n"
                f"错误详情: {e}"
            )
        except Exception as e:
            raise RuntimeError(f"[错误] 模型加载失败: {e}")
    
    def release(self) -> None:
        """Release SenseVoice/ClearVoice CUDA state owned by this instance."""
        model = self.model
        self.model = None
        self._model_loaded = False
        if hasattr(self, "postprocess"):
            self.postprocess = None
        del model
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            pass

    def transcribe(
        self,
        audio_path: Union[str, Path],
        language: str = "auto",
        return_raw: bool = False
    ) -> Union[str, Dict[str, Any]]:
        """
        转录音频文件
        
        Args:
            audio_path: 音频文件路径
            language: 语言代码
                - "auto": 自动检测
                - "zh": 中文
                - "en": 英文
                - "yue": 粤语
                - "ja": 日语
                - "ko": 韩语
            return_raw: 是否返回原始结果（包含情绪、事件等）
        
        Returns:
            str: 转录文本（return_raw=False）
            dict: 完整结果（return_raw=True）
        """
        # 确保模型已加载
        self._load_model()
        
        # 检查文件
        audio_path = Path(audio_path)
        if not audio_path.exists():
            raise FileNotFoundError(f"音频文件不存在: {audio_path}")
        
        # 简洁模式下不显示转录细节
        if self.verbose:
            safe_filename = clean_text(audio_path.name)
            print(f"正在转录: {safe_filename}")
            print(f"语言: {language}")
        
        try:
            # 执行转录
            if not self.verbose:
                # 抑制转录过程中的进度条输出
                import sys
                from io import StringIO
                old_stdout = sys.stdout
                old_stderr = sys.stderr
                sys.stdout = StringIO()
                sys.stderr = StringIO()
            
            result = self.model.generate(
                input=str(audio_path),
                batch_size=self.batch_size,
                language=language,
                use_itn=self.use_itn,
                ban_emo_unk=self.ban_emo_unk,
            )
            
            # 恢复输出
            if not self.verbose:
                sys.stdout = old_stdout
                sys.stderr = old_stderr
            
            if not result or len(result) == 0:
                raise ValueError("转录结果为空")
            
            # 提取结果
            raw_text = result[0]["text"]
            
            # 后处理（去除特殊标记）
            processed_text = self.postprocess(raw_text)
            
            # 清理表情符号（解决 Windows GBK 编码问题）
            final_text = clean_text(processed_text)
            
            if return_raw:
                return {
                    "text": final_text,
                    "raw_text": raw_text,
                    "language": self._extract_tag(raw_text, "language"),
                    "emotion": self._extract_tag(raw_text, "emotion"),
                    "event": self._extract_tag(raw_text, "event"),
                    "itn": self._extract_tag(raw_text, "itn"),
                }
            
            return final_text
            
        except Exception as e:
            raise RuntimeError(f"转录失败: {e}")

    def enhance_audio_file(
        self,
        audio_path: Union[str, Path],
        *,
        target_sr: int = 48000,
    ) -> Optional[str]:
        """
        对音频文件进行提纯，返回提纯后的文件路径。
        默认保留 MossFormer2_SE_48K 原生 48kHz 全频带音质（供声音克隆与情感参考使用）；
        语音识别场景可显式传入 target_sr=16000。

        Args:
            audio_path: 原始音频路径
            target_sr: 输出采样率（默认 48000Hz）

        Returns:
            提纯后的音频路径；如果提纯失败则返回 None
        """
        source_path = Path(audio_path)
        if not source_path.exists():
            raise FileNotFoundError(f"音频文件不存在: {source_path}")
        return self._enhance_audio(source_path, target_sr=target_sr)
    
    def transcribe_video(
        self,
        video_path: Union[str, Path],
        language: str = "auto",
        return_raw: bool = False,
        keep_audio: bool = False,
        enhance_audio: bool = True
    ) -> Union[str, Dict[str, Any]]:
        """
        从视频中提取音频并转录

        Args:
            video_path: 视频文件路径
            language: 语言代码
            return_raw: 是否返回原始结果
            keep_audio: 是否保留提取的音频文件
            enhance_audio: 是否进行音频提纯（去除背景音）

        Returns:
            转录文本或完整结果
        """
        video_path = Path(video_path)
        if not video_path.exists():
            raise FileNotFoundError(f"视频文件不存在: {video_path}")

        # 简洁模式下不显示提取细节
        if self.verbose:
            safe_filename = clean_text(video_path.name)
            print(f"正在从视频提取音频: {safe_filename}")

        # 提取音频
        if keep_audio:
            audio_path = video_path.with_suffix('.wav')
        else:
            # 使用 temp_gradio/temp_audio 目录存放临时音频
            temp_audio_dir = Path("temp_gradio/temp_audio")
            temp_audio_dir.mkdir(parents=True, exist_ok=True)

            # 使用视频文件名生成音频文件名
            audio_filename = video_path.stem + '.wav'
            audio_path = temp_audio_dir / audio_filename

        enhanced_audio_path = None
        try:
            # 使用 FFmpeg 提取音频
            self._extract_audio(video_path, audio_path)

            # 音频提纯（去除背景音）
            transcribe_path = audio_path
            if enhance_audio:
                enhanced_audio_path = self._enhance_audio(audio_path)
                if enhanced_audio_path:
                    transcribe_path = enhanced_audio_path

            # 转录音频
            result = self.transcribe(
                transcribe_path,
                language=language,
                return_raw=return_raw
            )

            return result

        finally:
            # 清理临时音频文件
            if not keep_audio and audio_path.exists():
                try:
                    audio_path.unlink()
                    if self.verbose:
                        print(f"已清理临时音频: {audio_path.name}")
                except Exception as e:
                    if self.verbose:
                        print(f"清理临时音频失败: {e}")
            # 清理提纯后的临时音频
            if enhanced_audio_path and Path(enhanced_audio_path).exists():
                try:
                    Path(enhanced_audio_path).unlink()
                except Exception:
                    pass
    
    def _extract_audio(self, video_path: Path, audio_path: Path):
        """使用 FFmpeg 提取音频"""
        try:
            # 检查 FFmpeg
            ffmpeg_path = self._find_ffmpeg()
            
            cmd = [
                ffmpeg_path,
                '-i', str(video_path),
                '-vn',  # 不包含视频
                '-acodec', 'pcm_s16le',  # PCM 16-bit
                '-ar', '16000',  # 采样率 16kHz
                '-ac', '1',  # 单声道
                '-y',  # 覆盖输出文件
                str(audio_path)
            ]
            
            result = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=True
            )
            
            if not audio_path.exists():
                raise RuntimeError("音频提取失败")
            
            # 简洁模式下不显示音频文件名
            if self.verbose:
                safe_filename = clean_text(audio_path.name)
                print(f"[成功] 音频已提取: {safe_filename}")
            
        except subprocess.CalledProcessError as e:
            raise RuntimeError(
                f"FFmpeg 提取音频失败: {e.stderr.decode()}"
            )
        except FileNotFoundError:
            raise RuntimeError(
                "[错误] FFmpeg 未找到！\n"
                "请安装 FFmpeg 或确保 env/ffmpeg/bin/ffmpeg.exe 存在"
            )
    
    def _find_ffmpeg(self) -> str:
        """查找 FFmpeg 可执行文件"""
        try:
            return resolve_ffmpeg_path()
        except FileNotFoundError as exc:
            raise FileNotFoundError("FFmpeg 未找到") from exc

    def _enhance_audio(self, audio_path: Path, *, target_sr: int = 16000) -> Optional[str]:
        """使用 ClearVoice (MossFormer2_SE_48K) 进行纯离线音频提纯（去除背景音）"""
        clearvoice = None
        try:
            from voicevloning.cvStudio.clearvoice.clearvoice import ClearVoice
            import numpy as np
            import soundfile as sf
            import librosa

            if self.verbose:
                print("正在进行音频提纯...")

            # 初始化 ClearVoice（纯离线加载本地权重）
            clearvoice = ClearVoice(
                task='speech_enhancement',
                model_names=['MossFormer2_SE_48K'],
                device=getattr(self, "device", None),
            )

            # 处理音频（MossFormer2_SE_48K 原生输出 48kHz）
            output_wav = clearvoice(input_path=str(audio_path), online_write=False)

            # 提取音频数据
            if isinstance(output_wav, dict):
                audio_data = next(iter(output_wav.values()))
            else:
                audio_data = output_wav

            if audio_data is None or audio_data.size == 0:
                return None

            # 确保一维
            if audio_data.ndim > 1:
                audio_data = audio_data.flatten() if 1 in audio_data.shape else audio_data[0]

            output_sr = int(target_sr) if int(target_sr) > 0 else 48000
            audio_float = audio_data.astype(np.float32)
            if output_sr != 48000:
                audio_float = librosa.resample(
                    audio_float,
                    orig_sr=48000,
                    target_sr=output_sr,
                )

            # 保存提纯后的音频
            enhanced_path = audio_path.parent / f"{audio_path.stem}_enhanced.wav"
            sf.write(str(enhanced_path), audio_float, output_sr, format='WAV')

            if self.verbose:
                print(f"[成功] 音频提纯完成 ({output_sr}Hz)")

            return str(enhanced_path)

        except ImportError:
            if self.verbose:
                print("[警告] ClearVoice 未安装，跳过音频提纯")
            return None
        except Exception as e:
            if self.verbose:
                print(f"[警告] 音频提纯失败: {e}，使用原始音频")
            return None
        finally:
            if clearvoice is not None:
                del clearvoice
                gc.collect()
                try:
                    import torch

                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
                except Exception:
                    pass

    def _extract_tag(self, text: str, tag_type: str) -> str:
        """提取特殊标记"""
        tag_map = {
            "language": ["<|zh|>", "<|en|>", "<|yue|>", "<|ja|>", "<|ko|>"],
            "emotion": [
                "<|HAPPY|>", "<|SAD|>", "<|ANGRY|>", "<|NEUTRAL|>",
                "<|FEARFUL|>", "<|DISGUSTED|>", "<|SURPRISED|>"
            ],
            "event": [
                "<|BGM|>", "<|Speech|>", "<|Applause|>", "<|Laughter|>",
                "<|Cry|>", "<|Sneeze|>", "<|Breath|>", "<|Cough|>"
            ],
            "itn": ["<|withitn|>", "<|woitn|>"]
        }
        
        tags = tag_map.get(tag_type, [])
        for tag in tags:
            if tag in text:
                return tag.strip("<|>")
        
        return "unknown"
    
    def batch_transcribe(
        self,
        audio_paths: List[Union[str, Path]],
        language: str = "auto"
    ) -> List[str]:
        """
        批量转录音频文件
        
        Args:
            audio_paths: 音频文件路径列表
            language: 语言代码
        
        Returns:
            转录文本列表
        """
        results = []
        for audio_path in audio_paths:
            try:
                text = self.transcribe(audio_path, language=language)
                results.append(text)
            except Exception as e:
                # 清理错误信息中的表情符号
                safe_path = clean_text(str(audio_path))
                safe_error = clean_text(str(e))
                print(f"[错误] 转录失败 {safe_path}: {safe_error}")
                results.append("")
        
        return results
    
    def _tokenize_text(self, text: str) -> List[str]:
        """
        将文本分词为字符/词列表（包含标点符号）
        
        Args:
            text: 输入文本
        
        Returns:
            分词后的列表
        """
        import re
        
        # 中文：按字符分割（包括标点）
        # 英文：按单词分割
        tokens = []
        
        # 使用正则表达式匹配中文字符、英文单词、数字、标点
        pattern = r'[\u4e00-\u9fff]|[a-zA-Z]+|[0-9]+|[，。！？,.!?]'
        matches = re.findall(pattern, text)
        
        return matches
    
    def _align_tokens_with_timestamp(self, tokens: List[str], timestamp: List) -> List[str]:
        """
        当词数与时间戳数量不匹配时，尝试对齐
        
        Args:
            tokens: 分词后的文本列表
            timestamp: 时间戳列表
        
        Returns:
            对齐后的词列表
        """
        target_len = len(timestamp)
        
        if len(tokens) > target_len:
            # 词太多，尝试合并相邻的词
            return tokens[:target_len]
        elif len(tokens) < target_len:
            # 词太少，可能是标点符号被分开了
            # 简单处理：重复最后一个词
            while len(tokens) < target_len:
                tokens.append(tokens[-1] if tokens else "")
        
        return tokens
    
    def transcribe_with_timestamp(
        self,
        audio_path: Union[str, Path],
        language: str = "auto"
    ) -> Dict[str, Any]:
        """
        转录音频并返回字级时间戳（使用 SenseVoice 原生 inference 方法）
        
        Args:
            audio_path: 音频文件路径
            language: 语言代码（"auto", "zh", "en", "yue", "ja", "ko"）
        
        Returns:
            dict: 包含文本和时间戳的结果
                {
                    "text": "识别的文本",
                    "timestamp": [[token, start_sec, end_sec], ...]
                }
        """
        # 检查文件
        audio_path = Path(audio_path)
        if not audio_path.exists():
            raise FileNotFoundError(f"音频文件不存在: {audio_path}")
        
        if self.verbose:
            print(f"正在转录（带时间戳）: {audio_path.name}")
        
        try:
            # 使用 SenseVoice 原生模型和 inference 方法
            import sys
            from io import StringIO
            
            # 抑制输出
            if not self.verbose:
                old_stdout = sys.stdout
                old_stderr = sys.stderr
                sys.stdout = StringIO()
                sys.stderr = StringIO()
            
            # 导入 SenseVoice 原生模型
            from funasr.models.sense_voice.model import SenseVoiceSmall
            
            # 加载模型（使用原生 inference 方法）
            model, kwargs = SenseVoiceSmall.from_pretrained(
                model=self.model_name,
                device=self.device
            )
            
            # 恢复输出
            if not self.verbose:
                sys.stdout = old_stdout
                sys.stderr = old_stderr
            
            if self.verbose:
                print("[+] 模型加载成功，开始推理...")
            
            # 调用 inference 方法，启用时间戳
            if not self.verbose:
                sys.stdout = StringIO()
                sys.stderr = StringIO()
            
            result = model.inference(
                data_in=str(audio_path),
                language=language,
                use_itn=self.use_itn,
                output_timestamp=True,  # 关键参数：启用时间戳
                **kwargs
            )
            
            # 恢复输出
            if not self.verbose:
                sys.stdout = old_stdout
                sys.stderr = old_stderr
            
            if not result or len(result) == 0:
                raise ValueError("转录结果为空")
            
            # 提取结果
            text = result[0][0]["text"]
            timestamp = result[0][0].get("timestamp", [])
            
            # 后处理文本
            from funasr.utils.postprocess_utils import rich_transcription_postprocess
            processed_text = rich_transcription_postprocess(text)
            final_text = clean_text(processed_text)
            
            # 验证识别结果
            if not final_text or not final_text.strip():
                raise ValueError(
                    "音频识别结果为空！\n"
                    "可能原因：\n"
                    "1. 音频文件没有语音内容\n"
                    "2. 音频质量太差或噪音过大\n"
                    "3. 音频格式不支持"
                )
            
            # 检查是否只有标点符号
            text_without_punctuation = re.sub(r'[^\w\s]', '', final_text, flags=re.UNICODE)
            if not text_without_punctuation.strip():
                raise ValueError(
                    f"音频只识别到标点符号：{final_text}\n"
                    "可能原因：\n"
                    "1. 音频内容为空或只有背景音\n"
                    "2. 语音太轻或被噪音覆盖\n"
                    "3. 音频文件损坏"
                )
            
            # 验证时间戳数据
            if not timestamp or len(timestamp) == 0:
                raise ValueError(
                    "未生成时间戳数据！\n"
                    "识别文本：" + final_text + "\n"
                    "可能原因：\n"
                    "1. SenseVoice 模型版本不匹配\n"
                    "2. 音频过短（需要至少包含一个词）\n"
                    "3. 模型加载参数错误"
                )
            
            # 将文本分词并与时间戳对应
            # SenseVoice 返回的是 [[start_ms, end_ms], ...] 格式
            # 需要将其转换为 [[token, start_ms, end_ms], ...] 格式
            tokens = self._tokenize_text(final_text)
            
            if len(tokens) != len(timestamp):
                if self.verbose:
                    print(f"[警告] 词数不匹配：文本 {len(tokens)} 词，时间戳 {len(timestamp)} 个")
                # 如果数量不匹配，尝试调整（通常是标点符号导致）
                tokens = self._align_tokens_with_timestamp(tokens, timestamp)
            
            # 组合成最终格式：[[token, start_sec, end_sec], ...]
            # 注意：SenseVoice 返回的时间戳单位是毫秒，需要转换为秒
            combined_timestamp = []
            for i, (start, end) in enumerate(timestamp):
                if i < len(tokens):
                    # 将毫秒转换为秒
                    start_sec = start / 1000.0
                    end_sec = end / 1000.0
                    combined_timestamp.append([tokens[i], start_sec, end_sec])
            
            if self.verbose:
                print(f"[+] 转录完成，共 {len(combined_timestamp)} 个词")
            
            return {
                "text": final_text,
                "timestamp": combined_timestamp,
                "raw_text": text
            }
            
        except ImportError as e:
            raise ImportError(
                f"[错误] 无法导入 SenseVoice 原生模型！\n"
                f"请确保已安装 funasr>=1.0\n"
                f"错误详情: {e}"
            )
        except Exception as e:
            raise RuntimeError(f"带时间戳的转录失败: {e}")


# 便捷函数
def transcribe_audio(
    audio_path: Union[str, Path],
    language: str = "auto",
    device: str = "cuda:0"
) -> str:
    """
    快速转录音频文件
    
    Args:
        audio_path: 音频文件路径
        language: 语言代码
        device: 设备
    
    Returns:
        转录文本
    """
    transcriber = AudioTranscriber(device=device)
    return transcriber.transcribe(audio_path, language=language)


def transcribe_video(
    video_path: Union[str, Path],
    language: str = "auto",
    device: str = "cuda:0"
) -> str:
    """
    快速转录视频文件
    
    Args:
        video_path: 视频文件路径
        language: 语言代码
        device: 设备
    
    Returns:
        转录文本
    """
    transcriber = AudioTranscriber(device=device)
    return transcriber.transcribe_video(video_path, language=language)


def clean_text(text: str) -> str:
    """
    清理文本中的表情符号和特殊字符
    解决 Windows GBK 编码问题
    
    Args:
        text: 原始文本
    
    Returns:
        清理后的文本（移除表情符号，保留中英文）
    """
    if not text:
        return text
    
    # 移除所有表情符号（Emoji）和特殊符号
    # 只保留：
    # - 基本拉丁字母、数字、标点: \u0020-\u007E
    # - 中文字符: \u4E00-\u9FFF
    # - 中文标点: \u3000-\u303F
    # - 全角字符: \uFF00-\uFFEF
    # - 其他常用字符: 换行、制表符等
    
    # 方法1：保留常用字符，移除其他
    result = []
    for char in text:
        code = ord(char)
        # ASCII 可打印字符（空格到波浪号）
        if 0x0020 <= code <= 0x007E:
            result.append(char)
        # 中文字符（CJK 统一汉字）
        elif 0x4E00 <= code <= 0x9FFF:
            result.append(char)
        # 中文标点符号
        elif 0x3000 <= code <= 0x303F:
            result.append(char)
        # 全角字符
        elif 0xFF00 <= code <= 0xFFEF:
            result.append(char)
        # 换行、制表符等控制字符
        elif char in ['\n', '\r', '\t']:
            result.append(char)
        # 其他字符（包括表情符号）将被过滤掉
    
    cleaned = ''.join(result)
    
    # 移除多余的空格
    cleaned = re.sub(r'[ \t]+', ' ', cleaned)
    # 移除多余的换行
    cleaned = re.sub(r'\n\s*\n', '\n', cleaned)
    cleaned = cleaned.strip()
    
    return cleaned


if __name__ == "__main__":
    # 测试代码
    print("SenseVoice 音频转文字模块")
    print("使用示例:")
    print()
    print("from kb_utils.audio_transcriber import transcribe_audio")
    print('text = transcribe_audio("audio.wav")')
    print('print(text)')
