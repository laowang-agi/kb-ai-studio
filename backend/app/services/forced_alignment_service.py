"""Experimental forced-alignment service for subtitle timestamp research.

This module is intentionally not wired into the default subtitle generation
path. It is the stage-2 Go/No-Go probe from ``字幕切分优化执行方案.md``:
run it on real pipeline audio, measure confidence and timing quality, then
decide whether production should switch away from the ASR anchor fallback.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Sequence


class ForcedAlignmentUnavailable(RuntimeError):
    """Raised when the experimental aligner cannot run in this environment."""


class AlignmentLowConfidence(RuntimeError):
    """Raised when alignment runs but does not satisfy the configured gate."""

    def __init__(self, message: str, result: "ForcedAlignmentResult") -> None:
        super().__init__(message)
        self.result = result


@dataclass(frozen=True)
class AlignmentTextUnit:
    text: str
    romanized: str
    orig_index: int


@dataclass(frozen=True)
class CharAlignment:
    ch: str
    romanized: str
    orig_index: int
    start: float
    end: float
    score: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "ch": self.ch,
            "romanized": self.romanized,
            "orig_index": self.orig_index,
            "start": self.start,
            "end": self.end,
            "score": self.score,
        }


@dataclass(frozen=True)
class ForcedAlignmentResult:
    chars: Sequence[CharAlignment]
    mean_score: float
    low_score_ratio: float
    device: str
    duration: float
    elapsed: float
    sample_rate: int
    timing_source: str = "mms_fa"

    def to_dict(self) -> dict[str, Any]:
        return {
            "timing_source": self.timing_source,
            "device": self.device,
            "duration": self.duration,
            "elapsed": self.elapsed,
            "sample_rate": self.sample_rate,
            "mean_score": self.mean_score,
            "low_score_ratio": self.low_score_ratio,
            "chars": [item.to_dict() for item in self.chars],
        }


class ForcedAlignmentService:
    """Lazy wrapper around torchaudio MMS_FA for experimental probes."""

    _ASCII_RE = re.compile(r"[a-z]+")
    _DIGIT_PINYIN = {
        "0": "ling",
        "1": "yi",
        "2": "er",
        "3": "san",
        "4": "si",
        "5": "wu",
        "6": "liu",
        "7": "qi",
        "8": "ba",
        "9": "jiu",
    }

    def __init__(self) -> None:
        self._torch = None
        self._torchaudio = None
        self._model = None
        self._tokenizer = None
        self._aligner = None
        self._sample_rate = 16000
        self._device = ""

    @classmethod
    def _env_float(cls, name: str, default: float) -> float:
        try:
            return float(os.getenv(name, str(default)))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _is_cjk(ch: str) -> bool:
        code = ord(ch)
        return (
            0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF
            or 0xF900 <= code <= 0xFAFF
        )

    @staticmethod
    def _letters_only(value: str) -> str:
        return "".join(ch for ch in value.lower() if "a" <= ch <= "z" or ch == "'")

    def is_available(self, *, require_model: bool = False) -> bool:
        try:
            import torch  # noqa: F401
            import torchaudio  # noqa: F401
            from pypinyin import lazy_pinyin  # noqa: F401
        except Exception:
            return False
        if not require_model:
            return True
        try:
            self._ensure_runtime(device="cpu")
            return True
        except Exception:
            return False

    def normalize_reference(self, reference_text: str) -> List[AlignmentTextUnit]:
        """Convert mixed Chinese/English/digit text into MMS_FA units.

        MMS_FA expects romanized lowercase letter tokens. We keep a mapping back
        to the original text index so the probe can emit char-level timestamps.
        """

        try:
            from pypinyin import lazy_pinyin
        except Exception as exc:  # pragma: no cover - dependency guard
            raise ForcedAlignmentUnavailable("pypinyin is required for Chinese forced alignment") from exc

        normalized = unicodedata.normalize("NFKC", reference_text or "")
        units: List[AlignmentTextUnit] = []
        index = 0
        while index < len(normalized):
            ch = normalized[index]
            if ch.isspace():
                index += 1
                continue
            if self._is_cjk(ch):
                pinyin = self._letters_only("".join(lazy_pinyin(ch, errors="ignore")))
                if pinyin:
                    units.append(AlignmentTextUnit(text=ch, romanized=pinyin, orig_index=index))
                index += 1
                continue
            if ch.isascii() and ch.isalpha():
                match = self._ASCII_RE.match(normalized.lower(), index)
                token = self._letters_only(match.group(0) if match else ch)
                if token:
                    units.append(AlignmentTextUnit(text=normalized[index : index + len(token)], romanized=token, orig_index=index))
                    index += len(token)
                    continue
            if ch.isdigit():
                pinyin = self._DIGIT_PINYIN.get(ch)
                if pinyin:
                    units.append(AlignmentTextUnit(text=ch, romanized=pinyin, orig_index=index))
                index += 1
                continue
            index += 1
        return units

    def align(
        self,
        audio_path: str | Path,
        reference_text: str,
        *,
        device: str = "auto",
        min_score: float | None = None,
        max_low_score_ratio: float | None = None,
        strict: bool = True,
    ) -> ForcedAlignmentResult:
        path = Path(audio_path)
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Audio file not found: {path}")

        units = self.normalize_reference(reference_text)
        if not units:
            raise ValueError("Reference text has no alignable characters")

        min_score = self._env_float("SUBTITLE_FA_MIN_SCORE", 0.40) if min_score is None else float(min_score)
        max_low_score_ratio = (
            self._env_float("SUBTITLE_FA_MAX_LOW_SCORE_RATIO", 0.15)
            if max_low_score_ratio is None
            else float(max_low_score_ratio)
        )

        requested_device = self._resolve_device(device)
        self._ensure_runtime(device=requested_device)
        assert self._torch is not None
        assert self._torchaudio is not None
        assert self._model is not None
        assert self._tokenizer is not None
        assert self._aligner is not None

        started = time.perf_counter()
        waveform, sample_rate = self._torchaudio.load(str(path))
        if waveform.ndim != 2:
            raise ValueError(f"Unexpected audio tensor shape: {tuple(waveform.shape)}")
        if waveform.shape[0] > 1:
            waveform = waveform.mean(dim=0, keepdim=True)
        if sample_rate != self._sample_rate:
            waveform = self._torchaudio.functional.resample(waveform, sample_rate, self._sample_rate)
            sample_rate = self._sample_rate

        tokens = self._tokenizer([unit.romanized for unit in units])
        waveform = waveform.to(self._device)
        with self._torch.inference_mode():
            emission, _ = self._model(waveform)
        emission = emission[0].detach().cpu()
        token_spans = self._aligner(emission, tokens)
        if len(token_spans) != len(units):
            raise RuntimeError(f"Alignment returned {len(token_spans)} units for {len(units)} input units")

        frame_seconds = float(waveform.shape[-1]) / float(sample_rate) / max(int(emission.shape[0]), 1)
        chars: List[CharAlignment] = []
        for unit, spans in zip(units, token_spans):
            if not spans:
                chars.append(
                    CharAlignment(
                        ch=unit.text,
                        romanized=unit.romanized,
                        orig_index=unit.orig_index,
                        start=0.0,
                        end=0.0,
                        score=0.0,
                    )
                )
                continue
            start = min(span.start for span in spans) * frame_seconds
            end = max(span.end for span in spans) * frame_seconds
            score = sum(float(span.score) for span in spans) / max(len(spans), 1)
            chars.append(
                CharAlignment(
                    ch=unit.text,
                    romanized=unit.romanized,
                    orig_index=unit.orig_index,
                    start=max(start, 0.0),
                    end=max(end, start),
                    score=score,
                )
            )

        scores = [item.score for item in chars]
        mean_score = sum(scores) / max(len(scores), 1)
        low_score_ratio = sum(1 for score in scores if score < min_score) / max(len(scores), 1)
        result = ForcedAlignmentResult(
            chars=chars,
            mean_score=mean_score,
            low_score_ratio=low_score_ratio,
            device=self._device,
            duration=float(waveform.shape[-1]) / float(sample_rate),
            elapsed=time.perf_counter() - started,
            sample_rate=sample_rate,
        )
        if strict and (mean_score < min_score or low_score_ratio > max_low_score_ratio):
            raise AlignmentLowConfidence(
                (
                    f"Forced alignment confidence too low: mean_score={mean_score:.4f}, "
                    f"low_score_ratio={low_score_ratio:.2%}"
                ),
                result,
            )
        return result

    def _resolve_device(self, device: str) -> str:
        try:
            import torch
        except Exception as exc:  # pragma: no cover - dependency guard
            raise ForcedAlignmentUnavailable("torch is required for forced alignment") from exc
        requested = str(device or "auto").lower()
        if requested == "auto":
            return "cuda" if torch.cuda.is_available() else "cpu"
        if requested.startswith("cuda") and not torch.cuda.is_available():
            raise ForcedAlignmentUnavailable("CUDA was requested but torch.cuda.is_available() is False")
        return requested

    def _ensure_runtime(self, *, device: str) -> None:
        if self._model is not None and self._device == device:
            return
        try:
            import torch
            import torchaudio
        except Exception as exc:  # pragma: no cover - dependency guard
            raise ForcedAlignmentUnavailable("torch and torchaudio are required for forced alignment") from exc
        if not hasattr(torchaudio, "pipelines") or not hasattr(torchaudio.pipelines, "MMS_FA"):
            raise ForcedAlignmentUnavailable("torchaudio.pipelines.MMS_FA is not available")
        bundle = torchaudio.pipelines.MMS_FA
        self._torch = torch
        self._torchaudio = torchaudio
        self._sample_rate = int(bundle.sample_rate)
        try:
            self._model = bundle.get_model(with_star=False).to(device).eval()
            self._tokenizer = bundle.get_tokenizer()
            self._aligner = bundle.get_aligner()
        except Exception as exc:
            raise ForcedAlignmentUnavailable(f"Failed to initialize MMS_FA: {exc}") from exc
        self._device = device


_FORCED_ALIGNMENT_SERVICE: ForcedAlignmentService | None = None


def get_forced_alignment_service() -> ForcedAlignmentService:
    global _FORCED_ALIGNMENT_SERVICE
    if _FORCED_ALIGNMENT_SERVICE is None:
        _FORCED_ALIGNMENT_SERVICE = ForcedAlignmentService()
    return _FORCED_ALIGNMENT_SERVICE
