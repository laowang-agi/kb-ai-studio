"""Wrapper around faster-whisper for timestamped transcription."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union


def _ensure_pkg_resources_compat() -> None:
    """Patch fake pkg_resources implementations for ctranslate2 import."""
    pkg_resources_obj = sys.modules.get("pkg_resources")
    if pkg_resources_obj is None:
        try:
            import pkg_resources as imported_pkg_resources  # type: ignore

            pkg_resources_obj = imported_pkg_resources
        except Exception:
            pkg_resources_obj = types.SimpleNamespace()
            sys.modules["pkg_resources"] = pkg_resources_obj  # type: ignore[assignment]

    if hasattr(pkg_resources_obj, "resource_filename"):
        return

    def resource_filename(package_or_requirement, resource_name):
        try:
            if isinstance(package_or_requirement, str):
                import importlib.util

                spec = importlib.util.find_spec(package_or_requirement)
                if spec and spec.origin:
                    return str(Path(spec.origin).parent / resource_name)
        except Exception:
            pass
        return str(Path.cwd() / resource_name)

    setattr(pkg_resources_obj, "resource_filename", resource_filename)


class FasterWhisperTranscriber:
    """Transcribe audio with faster-whisper and return segment timestamps."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        *,
        device: Optional[str] = None,
        compute_type: Optional[str] = None,
        download_root: Optional[Union[str, os.PathLike]] = None,
        beam_size: int = 5,
        vad_filter: bool = True,
        verbose: bool = False,
    ) -> None:
        self.model_size = model_size
        self._device = device
        self._compute_type = compute_type
        self.download_root = self._resolve_download_root(download_root, model_size)
        self._local_files_only = self._has_local_model_cache(self.download_root, model_size)
        self.beam_size = beam_size
        self.vad_filter = vad_filter
        self.verbose = verbose
        self._model = None
        self._active_compute_type: Optional[str] = None

        self._gpu_name = ""
        if verbose:
            try:
                import torch

                if torch.cuda.is_available():
                    self._gpu_name = torch.cuda.get_device_name(0).upper()
                    print(f"[FasterWhisperTranscriber] 检测到GPU: {self._gpu_name}")
            except Exception:
                print("[FasterWhisperTranscriber] 无法获取GPU信息")

            print(f"[FasterWhisperTranscriber] 初始化: model_size={model_size}, compute_type={compute_type}")
            print(f"[FasterWhisperTranscriber] download_root={self.download_root}")
            print(f"[FasterWhisperTranscriber] local_files_only={self._local_files_only}")

    @staticmethod
    def _project_backend_dir() -> Path:
        return Path(__file__).resolve().parents[2]

    @classmethod
    def get_default_download_root(cls) -> Path:
        root = cls._project_backend_dir() / "models" / "faster-whisper"
        root.mkdir(parents=True, exist_ok=True)
        return root

    @classmethod
    def _default_model_roots(cls) -> list[Path]:
        return [cls.get_default_download_root()]

    @staticmethod
    def _model_repo_id(model_size: str) -> str:
        alias_map = {
            "large-v3-turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
            "turbo": "mobiuslabsgmbh/faster-whisper-large-v3-turbo",
            "large-v3": "Systran/faster-whisper-large-v3",
            "large": "Systran/faster-whisper-large-v3",
        }
        return alias_map.get(model_size, model_size)

    @classmethod
    def _cache_dir_name(cls, model_size: str) -> str:
        repo_id = cls._model_repo_id(model_size)
        if "/" in repo_id:
            owner, name = repo_id.split("/", 1)
            return f"models--{owner}--{name}"
        return repo_id

    @classmethod
    def _has_local_model_cache(cls, root: Optional[Path], model_size: str) -> bool:
        if root is None or not root.exists():
            return False
        snapshots_dir = root / cls._cache_dir_name(model_size) / "snapshots"
        return snapshots_dir.exists() and any(snapshots_dir.iterdir())

    @classmethod
    def _resolve_local_snapshot_dir(cls, root: Optional[Path], model_size: str) -> Optional[Path]:
        if root is None or not root.exists():
            return None
        cache_root = root / cls._cache_dir_name(model_size)
        snapshots_dir = cache_root / "snapshots"
        if not snapshots_dir.exists():
            return None

        ref_main = cache_root / "refs" / "main"
        if ref_main.exists():
            try:
                ref_name = ref_main.read_text(encoding="utf-8").strip()
            except Exception:
                ref_name = ""
            if ref_name:
                candidate = snapshots_dir / ref_name
                if candidate.exists():
                    return candidate

        snapshot_dirs = [item for item in snapshots_dir.iterdir() if item.is_dir()]
        if not snapshot_dirs:
            return None
        snapshot_dirs.sort(key=lambda item: item.stat().st_mtime, reverse=True)
        return snapshot_dirs[0]

    @classmethod
    def _resolve_download_root(
        cls,
        download_root: Optional[Union[str, os.PathLike]],
        model_size: str,
    ) -> Optional[Path]:
        if download_root:
            root = Path(download_root)
            root.mkdir(parents=True, exist_ok=True)
            return root

        for candidate in cls._default_model_roots():
            if cls._has_local_model_cache(candidate, model_size):
                return candidate

        fallback = cls._default_model_roots()[0]
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback

    def _resolved_audio_path(self, audio_path: Union[str, os.PathLike]) -> str:
        path = Path(audio_path)
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")
        return str(path.resolve())

    def _ensure_model(self) -> None:
        if self._model is not None:
            return

        device, preferred_compute_types = self._infer_runtime()

        if self._compute_type and self._compute_type not in preferred_compute_types:
            preferred_compute_types = [self._compute_type] + [
                compute for compute in preferred_compute_types if compute != self._compute_type
            ]
            for option in ("float16", "float32"):
                if option not in preferred_compute_types:
                    preferred_compute_types.append(option)

        if self.verbose:
            print(
                "[faster-whisper] Loading model "
                f"{self.model_size} (device={device}, compute_type={preferred_compute_types[0]})"
            )

        _ensure_pkg_resources_compat()
        from faster_whisper import WhisperModel

        last_error: Optional[Exception] = None
        local_snapshot_dir = self._resolve_local_snapshot_dir(self.download_root, self.model_size)
        for compute_type in preferred_compute_types:
            kwargs = {
                "device": device,
                "compute_type": compute_type,
            }
            model_source: Union[str, os.PathLike] = self.model_size
            if local_snapshot_dir is not None:
                model_source = str(local_snapshot_dir)
            else:
                kwargs["local_files_only"] = self._local_files_only

            if self.download_root is not None and local_snapshot_dir is None:
                kwargs["download_root"] = str(self.download_root)

            try:
                self._model = WhisperModel(model_source, **kwargs)
                self._active_compute_type = compute_type
                if self.verbose:
                    source_label = local_snapshot_dir if local_snapshot_dir is not None else self.model_size
                    print(f"[faster-whisper] Successfully loaded with compute_type={compute_type} from {source_label}")
                break
            except Exception as err:
                last_error = err
                print(f"[faster-whisper] Failed to load with compute_type={compute_type}: {err}")
                self._model = None

        if self._model is None:
            raise RuntimeError(
                f"Unable to initialise faster-whisper with any compute type. Tried: {preferred_compute_types}"
            ) from last_error

    def _infer_runtime(self) -> Tuple[str, List[str]]:
        if self._device:
            device = self._device
        else:
            device = "cuda"
            try:
                import torch

                if not torch.cuda.is_available():
                    device = "cpu"
            except ImportError:
                device = "cpu"

        if self._compute_type:
            if device == "cuda":
                fallbacks = [c for c in self._cuda_compute_preferences() if c != self._compute_type]
                if fallbacks and self._compute_type not in self._cuda_compute_preferences():
                    # e.g. Pascal sm_61 does not support float16 in CTranslate2
                    return device, fallbacks
                return device, [self._compute_type] + fallbacks
            return device, [self._compute_type]

        if device == "cuda":
            return device, self._cuda_compute_preferences()
        return device, ["int8", "float32"]

    def _cuda_compute_preferences(self) -> List[str]:
        try:
            import torch

            capability = torch.cuda.get_device_capability()
            gpu_name = torch.cuda.get_device_name(0).upper()
        except Exception:
            return ["float16", "int8_float16", "int8", "float32"]

        major, _minor = capability
        if any(token in gpu_name for token in ("5090", "5080", "5070", "5060", " RTX 50", "RTX50")):
            print("[faster-whisper] 检测到 RTX 50 系列，优先使用 float16")
            return ["float16", "float32"]
        if major < 7:
            return ["int8", "float32"]
        return ["float16", "int8_float16", "int8", "float32"]

    def transcribe_with_timestamps(
        self,
        audio_path: Union[str, os.PathLike],
        *,
        language: Optional[str] = None,
        initial_prompt: Optional[str] = None,
        vad_filter: Optional[bool] = None,
        no_speech_threshold: Optional[float] = None,
    ) -> Dict[str, Any]:
        resolved_path = self._resolved_audio_path(audio_path)
        self._ensure_model()

        vad_filter_value = self.vad_filter if vad_filter is None else bool(vad_filter)
        no_speech_threshold_value = 0.6 if no_speech_threshold is None else float(no_speech_threshold)

        options = {
            "beam_size": self.beam_size,
            "best_of": 5,
            "temperature": 0.0,
            "word_timestamps": True,
            "vad_filter": vad_filter_value,
            "condition_on_previous_text": False,
            "no_speech_threshold": no_speech_threshold_value,
            "compression_ratio_threshold": 2.4,
            "log_prob_threshold": -1.0,
            "hallucination_silence_threshold": 0.5,
            # Keep repeated spoken lines intact. A stronger penalty suppresses
            # legitimate back-to-back repeated copy in short-form scripts.
            "repetition_penalty": 1.0,
        }
        if language:
            options["language"] = language
        if initial_prompt:
            options["initial_prompt"] = initial_prompt

        segments, info = self._model.transcribe(resolved_path, **options)

        segment_entries: List[Dict[str, Union[str, float]]] = []
        word_entries: List[Dict[str, Union[str, float]]] = []
        recognized_segments: List[str] = []

        for segment in segments:
            text = segment.text.strip()
            if not text:
                continue
            start = float(getattr(segment, "start", 0.0) or 0.0)
            end = float(getattr(segment, "end", start) or start)
            end = max(end, start)
            segment_entries.append({"text": text, "start": start, "end": end})
            recognized_segments.append(text)

            for word in getattr(segment, "words", None) or []:
                word_text = str(getattr(word, "word", "") or "").strip()
                if not word_text:
                    continue
                word_start = float(getattr(word, "start", start) or start)
                word_end = float(getattr(word, "end", word_start) or word_start)
                word_entries.append({
                    "text": word_text,
                    "start": max(word_start, start),
                    "end": max(word_end, word_start),
                })

        if self.verbose:
            language_info = getattr(info, "language", None)
            if language_info:
                print(f"[faster-whisper] Detected language: {language_info}")
            print(
                f"[faster-whisper] Produced {len(segment_entries)} segment entries "
                f"(compute_type={self._active_compute_type or 'unknown'})"
            )

        return {
            "text": self._join_text(recognized_segments),
            "segments": segment_entries,
            "words": word_entries,
        }

    @staticmethod
    def _join_text(parts: Iterable[str]) -> str:
        cleaned = [part.strip() for part in parts if part and part.strip()]
        return " ".join(cleaned)

    def transcribe_with_timestamp(self, audio_path: Union[str, os.PathLike], language: str = "auto", **kwargs):
        print("[warning] transcribe_with_timestamp is deprecated, use transcribe_with_timestamps")
        return self.transcribe_with_timestamps(audio_path, language=language, **kwargs)


def transcribe_audio_with_faster_whisper(
    audio_path: Union[str, os.PathLike],
    *,
    model_size: str = "large-v3-turbo",
    language: Optional[str] = None,
    initial_prompt: Optional[str] = None,
) -> Dict[str, Any]:
    transcriber = FasterWhisperTranscriber(model_size=model_size)
    return transcriber.transcribe_with_timestamps(
        audio_path,
        language=language,
        initial_prompt=initial_prompt,
    )
