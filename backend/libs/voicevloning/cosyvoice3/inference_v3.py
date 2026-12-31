import os
import sys
import warnings

# Monkey patch for pkg_resources issue in lightning package
class FakeDistribution:
    def __init__(self, version="1.0.0"):
        self.version = version

class FakePkgResources:
    @staticmethod
    def declare_namespace(name):
        pass

    @staticmethod
    def get_distribution(name):
        return FakeDistribution()

sys.modules['pkg_resources'] = FakePkgResources()

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)

# 导入方言预设工具
from .dialect_utils import get_dialect_instruct, is_dialect_preset, get_dialect_names

_tts_v3_instance = None
_DEFAULT_MODEL_DIR = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "pretrained_models",
    "Fun-CosyVoice3-0.5B",
)
_DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant."
_END_OF_PROMPT = "<|endofprompt|>"


def _ensure_import_paths():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    matcha_dir = os.path.join(base_dir, "third_party", "Matcha-TTS")
    for path_item in (base_dir, matcha_dir):
        if path_item not in sys.path:
            sys.path.insert(0, path_item)


def _ensure_endofprompt(text: str) -> str:
    text = (text or "").strip()
    if _END_OF_PROMPT in text:
        return text
    return f"{_DEFAULT_SYSTEM_PROMPT}{_END_OF_PROMPT}{text}"


def _normalize_instruct_text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    if _END_OF_PROMPT in text:
        return text
    if text.startswith(_DEFAULT_SYSTEM_PROMPT):
        return f"{text}{_END_OF_PROMPT}"
    return f"{_DEFAULT_SYSTEM_PROMPT} {text}{_END_OF_PROMPT}"


def release_tts_v3_instance():
    """Release the cached CosyVoice3 instance and CUDA cache."""
    global _tts_v3_instance
    if _tts_v3_instance is None:
        return
    print("[V3] Releasing CosyVoice3 model and CUDA cache...")
    _tts_v3_instance = None
    import gc

    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def get_tts_v3_instance(model_dir=_DEFAULT_MODEL_DIR, fp16=True):
    global _tts_v3_instance
    if _tts_v3_instance is None:
        _ensure_import_paths()
        from cosyvoice.cli.cosyvoice import AutoModel

        print("[V3] Initializing CosyVoice3 model...")
        _tts_v3_instance = AutoModel(model_dir=model_dir, fp16=fp16)
        print(f"[V3] Ready. sample_rate={_tts_v3_instance.sample_rate}")
    return _tts_v3_instance


def tts_v3_infer(
    ref_audio,
    text,
    output_path,
    prompt_text="",
    speed=1.0,
    mode="zero_shot",
    instruct_text="",
    progress_callback=None,
):
    import soundfile as sf
    import torch

    def report(progress: float, message: str) -> None:
        if progress_callback is not None:
            progress_callback(progress, desc=message)

    if not ref_audio or not os.path.isfile(ref_audio):
        raise FileNotFoundError(f"Reference audio not found: {ref_audio}")

    text = (text or "").strip()
    if not text:
        raise ValueError("text is empty")

    mode = (mode or "zero_shot").strip().lower()
    report(0.05, "加载 CosyVoice3 模型")
    tts = get_tts_v3_instance()
    report(0.15, "准备生成语音")

    if mode == "zero_shot":
        prompt_text = (prompt_text or "").strip()
        if not prompt_text:
            raise ValueError("zero_shot mode requires prompt_text")
        prompt_text = _ensure_endofprompt(prompt_text)
        generator = tts.inference_zero_shot(
            tts_text=text,
            prompt_text=prompt_text,
            prompt_wav=ref_audio,
            stream=False,
            speed=speed,
        )
    elif mode == "cross_lingual":
        generator = tts.inference_cross_lingual(
            tts_text=_ensure_endofprompt(text),
            prompt_wav=ref_audio,
            stream=False,
            speed=speed,
        )
    elif mode == "instruct":
        instruct_text = (instruct_text or "").strip()
        if not instruct_text:
            raise ValueError("instruct mode requires instruct_text")

        # 检查是否是方言预设名称
        if is_dialect_preset(instruct_text):
            instruct_text = get_dialect_instruct(instruct_text)
            print(f"[V3] 使用方言预设: {instruct_text}")
        else:
            instruct_text = _normalize_instruct_text(instruct_text)

        if hasattr(tts, "inference_instruct2"):
            generator = tts.inference_instruct2(
                tts_text=text,
                instruct_text=instruct_text,
                prompt_wav=ref_audio,
                stream=False,
                speed=speed,
            )
        else:
            generator = tts.inference_instruct(
                tts_text=text,
                spk_id="",
                instruct_text=instruct_text,
                stream=False,
                speed=speed,
            )
    else:
        raise ValueError(f"Unsupported mode: {mode}")

    speeches = []
    report(0.25, "模型推理中")
    for segment in generator:
        speeches.append(segment["tts_speech"])
        next_progress = min(0.85, 0.25 + 0.08 * len(speeches))
        report(next_progress, "模型推理中")

    if not speeches:
        raise RuntimeError("CosyVoice3 returned no audio chunks")

    report(0.9, "合成音频文件")
    full_speech = torch.cat(speeches, dim=1).detach().cpu()
    full_speech = torch.clamp(full_speech, min=-1.0, max=1.0)
    output_dir = os.path.dirname(output_path) or "."
    os.makedirs(output_dir, exist_ok=True)
    wav_data = full_speech.numpy()
    if wav_data.ndim == 2:
        wav_data = wav_data.T
    sf.write(output_path, wav_data, tts.sample_rate, format="WAV", subtype="PCM_16")
    report(0.95, "音频保存完成")
    return output_path
