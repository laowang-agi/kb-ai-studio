"""OmniVoice inference adapter matching the legacy V3 TTS service shape."""

from __future__ import annotations

import gc
import os
import re
from pathlib import Path
from typing import Optional

from .dialect_utils import (
    canonical_dialect_name,
    get_dialect_names,
    is_dialect_preset,
    resolve_dialect_controls,
)
from .language_utils import normalize_omnivoice_language

_omnivoice_instance = None


def _backend_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def _project_model_path(*parts: str) -> Path:
    return _backend_dir() / "models" / Path(*parts)


def _model_name_or_path() -> str:
    explicit = os.getenv("OMNIVOICE_MODEL", "").strip()
    if explicit:
        return explicit

    local_model = _project_model_path("k2-fsa", "OmniVoice")
    if local_model.exists():
        return str(local_model)

    return "k2-fsa/OmniVoice"


def _device() -> str:
    explicit = os.getenv("OMNIVOICE_DEVICE", "").strip()
    if explicit:
        return explicit
    import torch

    return "cuda:0" if torch.cuda.is_available() else "cpu"


def _dtype(device: str):
    import torch

    return torch.float16 if device.startswith(("cuda", "xpu")) else torch.float32


def _num_step() -> int:
    try:
        return max(4, int(os.getenv("OMNIVOICE_NUM_STEP", "32")))
    except ValueError:
        return 32


def _guidance_scale() -> float:
    try:
        return float(os.getenv("OMNIVOICE_GUIDANCE_SCALE", "2.0"))
    except ValueError:
        return 2.0


def _asr_model_name() -> str:
    explicit = os.getenv("OMNIVOICE_ASR_MODEL", "").strip()
    if explicit:
        return explicit

    model_path = Path(_model_name_or_path())
    if model_path.exists():
        sibling = model_path.parent.parent / "openai" / "whisper-large-v3-turbo"
        if sibling.exists():
            return str(sibling)

    local_candidates = [
        _project_model_path("openai", "whisper-large-v3-turbo"),
        Path.cwd() / "models" / "openai" / "whisper-large-v3-turbo",
    ]
    for candidate in local_candidates:
        if candidate.exists():
            return str(candidate)

    return "openai/whisper-large-v3-turbo"


def _strip_cosyvoice_prompt(text: str) -> str:
    cleaned = str(text or "").strip()
    cleaned = cleaned.replace("<|endofprompt|>", "")
    cleaned = cleaned.replace("You are a helpful assistant.", "")
    cleaned = cleaned.strip()
    if cleaned.startswith("请用") and cleaned.endswith("表达。"):
        cleaned = cleaned.removeprefix("请用").removesuffix("表达。").strip()
    return cleaned


def _join_instruct_parts(*parts: str | None) -> str | None:
    cleaned_parts: list[str] = []
    for part in parts:
        cleaned = _strip_cosyvoice_prompt(part or "")
        if cleaned and cleaned not in cleaned_parts:
            cleaned_parts.append(cleaned)
    return ", ".join(cleaned_parts) or None


def _drop_dialect_tokens(text: str) -> str:
    tokens = re.split(r"\s*[,，]\s*", _strip_cosyvoice_prompt(text))
    return ", ".join(token for token in tokens if token and not is_dialect_preset(token))


def _resolve_instruct_and_language(
    *,
    text: str,
    mode: str,
    instruct_text: str = "",
    dialect: Optional[str] = None,
) -> tuple[str | None, str | None]:
    candidate = _strip_cosyvoice_prompt(instruct_text)

    if dialect:
        controls = resolve_dialect_controls(dialect)
        candidate = _drop_dialect_tokens(candidate)
        return controls.language, _join_instruct_parts(candidate, controls.instruct)

    if candidate and is_dialect_preset(candidate) and "," not in candidate and "，" not in candidate:
        controls = resolve_dialect_controls(candidate)
        return controls.language, controls.instruct

    if candidate:
        canonical = canonical_dialect_name(candidate)
        if canonical != candidate:
            controls = resolve_dialect_controls(canonical)
            return controls.language, controls.instruct
        return None, candidate

    if mode == "instruct":
        raise ValueError("instruct mode requires instruct_text or dialect")

    return None, None


def _should_unload_asr_before_generate() -> bool:
    mode = str(os.getenv("KB_LOW_VRAM_MODE", "") or "").strip().lower()
    if mode in {"1", "true", "yes", "on"}:
        return True
    if mode == "auto":
        try:
            import torch

            if torch.cuda.is_available():
                _free_b, total_b = torch.cuda.mem_get_info(torch.cuda.current_device())
                return (total_b // (1024 * 1024)) <= 14336
        except Exception:
            return False
    return False


def _unload_omnivoice_asr_submodel(model) -> None:
    if getattr(model, "_asr_pipe", None) is None:
        return
    print("[V3] Low-VRAM mode: unloading OmniVoice internal Whisper ASR submodel before synthesis...")
    model._asr_pipe = None
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def release_omnivoice_instance() -> None:
    """Release the cached OmniVoice instance and CUDA cache."""
    global _omnivoice_instance
    if _omnivoice_instance is None:
        return
    print("[V3] Releasing OmniVoice model and CUDA cache...")
    _omnivoice_instance = None
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()
    except Exception:
        pass


def get_omnivoice_instance():
    global _omnivoice_instance
    if _omnivoice_instance is None:
        import torch
        from omnivoice import OmniVoice

        device = _device()
        print(f"[V3] Initializing OmniVoice model on {device}...")
        _omnivoice_instance = OmniVoice.from_pretrained(
            _model_name_or_path(),
            device_map=device,
            dtype=_dtype(device),
        )
        print(f"[V3] OmniVoice Ready. sample_rate={_omnivoice_instance.sampling_rate}")
        if device.startswith("cuda"):
            torch.cuda.empty_cache()
    return _omnivoice_instance


def tts_v3_infer(
    ref_audio,
    text,
    output_path,
    prompt_text="",
    speed=1.0,
    mode="zero_shot",
    instruct_text="",
    dialect=None,
    language=None,
    progress_callback=None,
):
    import numpy as np
    import soundfile as sf
    import torch

    def report(progress: float, message: str) -> None:
        if progress_callback is not None:
            progress_callback(progress, desc=message)

    text = str(text or "").strip()
    if not text:
        raise ValueError("text is empty")

    mode = str(mode or "zero_shot").strip().lower()
    if mode not in {"auto", "zero_shot", "cross_lingual", "instruct"}:
        raise ValueError(f"Unsupported mode: {mode}")

    ref_audio_arg = str(ref_audio or "").strip()
    has_reference = bool(ref_audio_arg)
    if has_reference and not os.path.isfile(ref_audio_arg):
        raise FileNotFoundError(f"Reference audio not found: {ref_audio_arg}")
    if mode in {"zero_shot", "cross_lingual"} and not has_reference:
        raise ValueError(f"{mode} mode requires reference audio")

    report(0.05, "加载 OmniVoice 模型")
    model = get_omnivoice_instance()
    report(0.18, "加载音色参考" if has_reference else "准备自动声音")

    ref_text = str(prompt_text or "").strip()
    ref_text_arg = (ref_text or None) if has_reference else None

    requested_language = normalize_omnivoice_language(language)
    resolved_language, instruct = _resolve_instruct_and_language(
        text=text,
        mode=mode,
        instruct_text=instruct_text,
        dialect=dialect,
    )
    generation_language = requested_language or resolved_language

    voice_clone_prompt = None
    if has_reference:
        if ref_text_arg is None and getattr(model, "_asr_pipe", None) is None:
            report(0.22, "OmniVoice auto-transcribing reference audio")
            model.load_asr_model(_asr_model_name())
        voice_clone_prompt = model.create_voice_clone_prompt(
            ref_audio=ref_audio_arg,
            ref_text=ref_text_arg,
            preprocess_prompt=True,
        )
        if _should_unload_asr_before_generate():
            _unload_omnivoice_asr_submodel(model)

    report(0.28, "OmniVoice 模型推理中")
    audios = model.generate(
        text=text,
        language=generation_language,
        voice_clone_prompt=voice_clone_prompt,
        instruct=instruct,
        speed=float(speed or 1.0),
        num_step=_num_step(),
        guidance_scale=_guidance_scale(),
        denoise=True,
        preprocess_prompt=True,
        postprocess_output=True,
    )
    if not audios:
        raise RuntimeError("OmniVoice returned no audio")

    report(0.9, "合成音频文件")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    audio = audios[0]
    if torch.is_tensor(audio):
        audio = audio.detach().float().cpu().numpy()
    else:
        audio = np.asarray(audio, dtype=np.float32)
    audio = np.squeeze(audio)
    if audio.ndim == 2 and audio.shape[0] < audio.shape[1]:
        audio = audio.T
    sf.write(str(output), audio, model.sampling_rate, format="WAV")
    report(0.95, "音频保存完成")
    return str(output)


def get_omnivoice_dialect_names() -> list[str]:
    return get_dialect_names()
