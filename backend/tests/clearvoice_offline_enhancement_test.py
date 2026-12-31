from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
import torch

BACKEND_ROOT = Path(__file__).resolve().parents[1]
LIBS_ROOT = BACKEND_ROOT / "libs"
for candidate in (BACKEND_ROOT, LIBS_ROOT):
    candidate_str = str(candidate)
    if candidate_str not in sys.path:
        sys.path.insert(0, candidate_str)

from kb_utils.audio_transcriber import AudioTranscriber
from voicevloning.cvStudio.clearvoice.clearvoice import (
    _default_mossformer2_se_48k_args,
    decode_mossformer2_se_48k,
    resolve_mossformer2_se_48k_checkpoint,
)


class _IdentityMaskModel(torch.nn.Module):
    """Lightweight deterministic mask model returning unity mask [B, T, 961]."""

    def forward(self, features: torch.Tensor):
        batch, time_frames, _ = features.shape
        mask = torch.ones((batch, time_frames, 961), dtype=features.dtype, device=features.device)
        return [mask]


def test_resolve_mossformer2_checkpoint_from_kb_models_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ckpt_dir = tmp_path / "models" / "clearvoice" / "iic" / "ClearerVoice-Studio" / "MossFormer2_SE_48K"
    ckpt_dir.mkdir(parents=True)
    ckpt_file = ckpt_dir / "last_best_checkpoint.pt"
    ckpt_file.write_bytes(b"offline-weights")

    monkeypatch.setenv("KB_MODELS_ROOT", str(tmp_path / "models"))
    monkeypatch.delenv("KB_CLEARVOICE_CHECKPOINT_PATH", raising=False)
    monkeypatch.delenv("KB_CLEARVOICE_DIR", raising=False)

    resolved = resolve_mossformer2_se_48k_checkpoint()
    assert resolved == ckpt_file.resolve()


def test_resolve_mossformer2_checkpoint_raises_offline_when_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import voicevloning.cvStudio.clearvoice.clearvoice as cv_mod

    empty_dir = tmp_path / "empty_models"
    empty_dir.mkdir(parents=True)
    monkeypatch.setenv("KB_MODELS_ROOT", str(empty_dir))
    monkeypatch.setenv("KB_CLEARVOICE_DIR", str(empty_dir))
    monkeypatch.delenv("KB_CLEARVOICE_CHECKPOINT_PATH", raising=False)

    with pytest.raises(FileNotFoundError):
        resolve_mossformer2_se_48k_checkpoint(empty_dir / "nonexistent")

    monkeypatch.setattr(cv_mod, "_iter_checkpoint_roots", lambda: [empty_dir])
    with pytest.raises(FileNotFoundError):
        resolve_mossformer2_se_48k_checkpoint()


@pytest.mark.parametrize("sample_count", [800, 1920, 50000, 1070400])
def test_decode_mossformer2_preserves_exact_length_and_tail_signal(sample_count: int) -> None:
    args = _default_mossformer2_se_48k_args()
    t = np.arange(sample_count, dtype=np.float32) / float(args.sampling_rate)
    waveform = (0.35 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)

    model = _IdentityMaskModel()
    enhanced = decode_mossformer2_se_48k(model, torch.device("cpu"), waveform, args)

    assert enhanced.shape == (sample_count,)
    assert np.all(np.isfinite(enhanced))
    tail_slice = enhanced[-min(sample_count, 4800) :]
    assert float(np.sqrt(np.mean(tail_slice**2))) > 0.10


def test_enhance_audio_file_keeps_48k_by_default_and_supports_16k_for_asr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import voicevloning.cvStudio.clearvoice.clearvoice as cv_mod

    class _FakeClearVoice:
        def __init__(self, task="speech_enhancement", model_names=None, **kwargs):
            self.task = task
            self.model_names = model_names

        def __call__(self, input_path: str, online_write: bool = False):
            t = np.arange(48000, dtype=np.float32) / 48000.0
            return (0.25 * np.sin(2.0 * np.pi * 500.0 * t)).astype(np.float32)

    monkeypatch.setattr(cv_mod, "ClearVoice", _FakeClearVoice)

    src_wav = tmp_path / "ref.wav"
    sf.write(str(src_wav), np.zeros(16000, dtype=np.float32), 16000, format="WAV")

    transcriber = AudioTranscriber.__new__(AudioTranscriber)
    transcriber.verbose = False
    transcriber.device = "cpu"

    out_48k = transcriber.enhance_audio_file(src_wav)
    assert out_48k is not None
    info_48k = sf.info(out_48k)
    assert info_48k.samplerate == 48000

    out_16k = transcriber.enhance_audio_file(src_wav, target_sr=16000)
    assert out_16k is not None
    info_16k = sf.info(out_16k)
    assert info_16k.samplerate == 16000
