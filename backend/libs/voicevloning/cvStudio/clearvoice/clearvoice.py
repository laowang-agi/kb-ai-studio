# Copyright (c) 2024 Alibaba Inc (ClearerVoice-Studio authors: Shengkui Zhao, Zexu Pan)
# Adapted for KB-AI-Studio pure-offline local checkpoint inference.
# Licensed under the Apache License, Version 2.0 (http://www.apache.org/licenses/LICENSE-2.0).

from __future__ import annotations

import os
from argparse import Namespace
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Union

import librosa
import numpy as np
import soundfile as sf
import torch
import torch.nn.functional as F
import torchaudio

from voicevloning.cvStudio.clearvoice.models.mossformer2_se.mossformer2_se_wrapper import (
    MossFormer2_SE_48K,
)

MAX_WAV_VALUE = 32768.0
SUPPORTED_TASKS = ("speech_enhancement",)
SUPPORTED_MODELS = ("MossFormer2_SE_48K",)


def _default_mossformer2_se_48k_args() -> Namespace:
    """Inference hyperparameters aligned with config/inference/MossFormer2_SE_48K.yaml."""
    return Namespace(
        mode="inference",
        network="MossFormer2_SE_48K",
        sampling_rate=48000,
        one_time_decode_length=20.0,
        decode_window=4.0,
        win_type="hamming",
        win_len=1920,
        win_inc=384,
        fft_len=1920,
        num_mels=60,
    )


def _iter_checkpoint_roots() -> List[Path]:
    here = Path(__file__).resolve().parent
    cvstudio_dir = here.parent
    repo_root = here.parents[4] if len(here.parents) >= 5 else cvstudio_dir

    roots: List[Path] = []
    explicit_dir = os.environ.get("KB_CLEARVOICE_DIR", "").strip()
    if explicit_dir:
        roots.append(Path(explicit_dir))

    models_root = (
        os.environ.get("KB_MODELS_ROOT", "").strip()
        or os.environ.get("KB_MODELS_DIR", "").strip()
    )
    if models_root:
        mr = Path(models_root)
        roots.append(mr / "clearvoice")
        roots.append(mr)

    roots.extend(
        [
            repo_root / "models" / "clearvoice",
            cvstudio_dir / "checkpoints",
            here / "checkpoints",
            Path("/models/clearvoice"),
        ]
    )

    deduped: List[Path] = []
    seen = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            deduped.append(root)
    return deduped


def resolve_mossformer2_se_48k_checkpoint(
    explicit_path: Optional[Union[str, Path]] = None,
) -> Path:
    """Resolve MossFormer2_SE_48K weights strictly from local disk (zero network calls)."""
    direct_candidates: List[Path] = []
    if explicit_path:
        direct_candidates.append(Path(explicit_path))
    env_ckpt = os.environ.get("KB_CLEARVOICE_CHECKPOINT_PATH", "").strip()
    if env_ckpt:
        direct_candidates.append(Path(env_ckpt))

    checked: List[str] = []

    def _probe_dir(directory: Path) -> Optional[Path]:
        for fname in ("last_best_checkpoint.pt", "best_model.pt", "model.pt"):
            candidate = directory / fname
            checked.append(str(candidate))
            if candidate.is_file():
                return candidate
        pointer = directory / "last_best_checkpoint"
        if pointer.is_file():
            try:
                target_name = pointer.read_text(encoding="utf-8").splitlines()[0].strip()
                if target_name:
                    target = directory / target_name
                    checked.append(str(target))
                    if target.is_file():
                        return target
            except OSError:
                pass
        return None

    if explicit_path is not None:
        explicit = Path(explicit_path)
        if explicit.is_file():
            return explicit.resolve()
        if explicit.is_dir():
            hit = _probe_dir(explicit)
            if hit is not None:
                return hit.resolve()
        raise FileNotFoundError(
            f"指定的 ClearVoice 本地离线权重路径不存在或缺少权重文件: {explicit}"
        )

    for item in direct_candidates:
        if item.is_file():
            return item.resolve()
        if item.is_dir():
            hit = _probe_dir(item)
            if hit is not None:
                return hit.resolve()

    rel_subdirs = (
        Path("iic") / "ClearerVoice-Studio" / "MossFormer2_SE_48K",
        Path("MossFormer2_SE_48K"),
        Path("."),
    )
    for root in _iter_checkpoint_roots():
        for rel in rel_subdirs:
            found = _probe_dir(root / rel)
            if found is not None:
                return found.resolve()

    preview = ", ".join(checked[:8])
    raise FileNotFoundError(
        f"未找到 ClearVoice (MossFormer2_SE_48K) 本地离线权重文件。已检查路径: {preview}"
    )


def _load_checkpoint_into_model(model: torch.nn.Module, checkpoint_path: Path) -> None:
    try:
        checkpoint = torch.load(
            str(checkpoint_path), map_location="cpu", weights_only=True
        )
    except TypeError:
        checkpoint = torch.load(str(checkpoint_path), map_location="cpu")
    except Exception:
        checkpoint = torch.load(
            str(checkpoint_path), map_location="cpu", weights_only=False
        )

    if isinstance(checkpoint, dict) and "model" in checkpoint and isinstance(
        checkpoint["model"], dict
    ):
        pretrained = checkpoint["model"]
    elif isinstance(checkpoint, dict):
        pretrained = checkpoint
    else:
        raise RuntimeError(f"ClearVoice 权重格式不受支持: {checkpoint_path}")

    state = model.state_dict()
    matched = 0
    for key, target_tensor in state.items():
        candidate_keys = (
            key,
            key.replace("module.", "", 1),
            f"module.{key}",
        )
        for ck in candidate_keys:
            if ck in pretrained and pretrained[ck].shape == target_tensor.shape:
                state[key] = pretrained[ck]
                matched += 1
                break

    if matched == 0 or matched < int(len(state) * 0.95):
        raise RuntimeError(
            f"ClearVoice 权重参数匹配不足 ({matched}/{len(state)}): {checkpoint_path}"
        )
    model.load_state_dict(state, strict=True)


def _load_mono_resampled(input_path: Path, target_sr: int) -> np.ndarray:
    if not input_path.is_file():
        raise FileNotFoundError(f"输入音频不存在: {input_path}")

    try:
        audio, sr = sf.read(str(input_path), dtype="float32", always_2d=False)
    except Exception:
        audio, sr = librosa.load(str(input_path), sr=target_sr, mono=True)
        audio = np.asarray(audio, dtype=np.float32)

    if audio.ndim > 1:
        if audio.shape[0] < audio.shape[1] and audio.shape[0] <= 8:
            audio = audio.T
        if audio.shape[1] >= 2:
            ch0 = audio[:, 0].astype(np.float32)
            ch1 = audio[:, 1].astype(np.float32)
            corr = float(np.dot(ch0, ch1))
            audio = ch0 if corr < 0.0 else 0.5 * (ch0 + ch1)
        else:
            audio = audio[:, 0].astype(np.float32)
    else:
        audio = np.asarray(audio, dtype=np.float32)

    if audio.size == 0:
        return np.zeros(0, dtype=np.float32)

    peak = float(np.max(np.abs(audio)))
    if peak > 1.0:
        audio = audio / peak

    if int(sr) != int(target_sr):
        audio = librosa.resample(audio, orig_sr=int(sr), target_sr=int(target_sr))
        audio = np.asarray(audio, dtype=np.float32)

    return audio


def _make_window(args: Namespace, device: torch.device) -> torch.Tensor:
    if args.win_type == "hamming":
        return torch.hamming_window(
            args.win_len, periodic=False, dtype=torch.float32, device=device
        )
    if args.win_type in ("hanning", "hann"):
        return torch.hann_window(
            args.win_len, periodic=False, dtype=torch.float32, device=device
        )
    raise ValueError(f"不支持的窗函数类型: {args.win_type}")


@torch.inference_mode()
def _decode_segment_mossformer2_se_48k(
    model: torch.nn.Module,
    device: torch.device,
    audio_scaled_1d: torch.Tensor,
    args: Namespace,
) -> torch.Tensor:
    orig_len = int(audio_scaled_1d.shape[0])
    if orig_len <= 0:
        return torch.zeros(0, dtype=torch.float32)

    if orig_len < args.win_len:
        pad = args.win_len - orig_len
    else:
        rem = (orig_len - args.win_len) % args.win_inc
        pad = (args.win_inc - rem) % args.win_inc

    audio_padded = (
        F.pad(audio_scaled_1d, (0, pad)) if pad > 0 else audio_scaled_1d
    )

    frame_length_ms = args.win_len / args.sampling_rate * 1000.0
    frame_shift_ms = args.win_inc / args.sampling_rate * 1000.0
    fbanks = torchaudio.compliance.kaldi.fbank(
        audio_padded.unsqueeze(0),
        dither=1.0,
        frame_length=frame_length_ms,
        frame_shift=frame_shift_ms,
        num_mel_bins=args.num_mels,
        sample_frequency=args.sampling_rate,
        window_type=args.win_type,
    )
    fbank_tr = fbanks.transpose(0, 1)
    fbank_delta = torchaudio.functional.compute_deltas(fbank_tr)
    fbank_delta_delta = torchaudio.functional.compute_deltas(fbank_delta)
    features = torch.cat(
        [
            fbanks,
            fbank_delta.transpose(0, 1),
            fbank_delta_delta.transpose(0, 1),
        ],
        dim=1,
    )
    features = features.unsqueeze(0).to(device)

    out_list = model(features)
    pred_mask = out_list[-1][0].transpose(0, 1).detach().cpu()

    window = _make_window(args, audio_padded.device)
    spectrum = torch.stft(
        audio_padded,
        n_fft=args.fft_len,
        hop_length=args.win_inc,
        win_length=args.win_len,
        window=window,
        center=False,
        return_complex=True,
    )
    min_frames = min(int(spectrum.shape[1]), int(pred_mask.shape[1]))
    masked_spec = spectrum[:, :min_frames] * pred_mask[:, :min_frames]
    recon_len = args.win_len + (min_frames - 1) * args.win_inc
    reconstructed = torch.istft(
        masked_spec,
        n_fft=args.fft_len,
        hop_length=args.win_inc,
        win_length=args.win_len,
        window=window,
        center=False,
        length=recon_len,
    )
    if recon_len < orig_len:
        reconstructed = F.pad(reconstructed, (0, orig_len - recon_len))
    return reconstructed[:orig_len]


@torch.inference_mode()
def decode_mossformer2_se_48k(
    model: torch.nn.Module,
    device: torch.device,
    waveform_1d: np.ndarray,
    args: Namespace,
) -> np.ndarray:
    input_len = int(waveform_1d.shape[0])
    if input_len == 0:
        return np.zeros(0, dtype=np.float32)

    scaled = np.asarray(waveform_1d, dtype=np.float32) * MAX_WAV_VALUE
    max_one_shot = int(args.sampling_rate * args.one_time_decode_length)

    if input_len <= max_one_shot:
        audio_tensor = torch.from_numpy(scaled)
        enhanced_scaled = _decode_segment_mossformer2_se_48k(
            model, device, audio_tensor, args
        )
    else:
        window = int(args.sampling_rate * args.decode_window)
        stride = int(window * 0.75)
        give_up = (window - stride) // 2

        min_total = max(window, input_len + give_up)
        if min_total <= window:
            padded_total = window
        else:
            rem = (min_total - window) % stride
            padded_total = min_total + ((stride - rem) % stride)

        padded_np = np.zeros(padded_total, dtype=np.float32)
        padded_np[:input_len] = scaled
        audio_tensor = torch.from_numpy(padded_np)
        outputs = torch.zeros(padded_total, dtype=torch.float32)

        current_idx = 0
        while current_idx + window <= padded_total:
            segment = audio_tensor[current_idx : current_idx + window]
            out_seg = _decode_segment_mossformer2_se_48k(model, device, segment, args)
            is_last = (current_idx + stride + window) > padded_total
            if current_idx == 0 and is_last:
                outputs[0:window] = out_seg
            elif current_idx == 0:
                outputs[0 : window - give_up] = out_seg[:-give_up]
            elif is_last:
                outputs[current_idx + give_up : current_idx + window] = out_seg[
                    give_up:
                ]
            else:
                outputs[
                    current_idx + give_up : current_idx + window - give_up
                ] = out_seg[give_up:-give_up]
            current_idx += stride

        enhanced_scaled = outputs[:input_len]

    enhanced = enhanced_scaled.detach().cpu().numpy().astype(np.float32) / MAX_WAV_VALUE
    return np.clip(enhanced, -1.0, 1.0)


class ClearVoice:
    """Pure-offline ClearVoice speech enhancement runner for MossFormer2_SE_48K."""

    def __init__(
        self,
        task: str = "speech_enhancement",
        model_names: Optional[Sequence[str]] = None,
        *,
        device: Optional[Union[str, torch.device]] = None,
        checkpoint_path: Optional[Union[str, Path]] = None,
    ) -> None:
        if task not in SUPPORTED_TASKS:
            raise ValueError(f"不支持的 ClearVoice 任务类型: {task}")

        names = list(model_names or ["MossFormer2_SE_48K"])
        if not names:
            raise ValueError("model_names 不能为空")
        unsupported = [name for name in names if name not in SUPPORTED_MODELS]
        if unsupported:
            raise ValueError(f"当前离线包仅启用 {SUPPORTED_MODELS}，不支持: {unsupported}")

        if device is not None:
            resolved_device = torch.device(device)
            if resolved_device.type == "cuda" and not torch.cuda.is_available():
                resolved_device = torch.device("cpu")
        else:
            resolved_device = torch.device(
                "cuda:0" if torch.cuda.is_available() else "cpu"
            )

        self.task = task
        self.model_names = names
        self.device = resolved_device
        self.args = _default_mossformer2_se_48k_args()
        self.checkpoint_path = resolve_mossformer2_se_48k_checkpoint(checkpoint_path)

        self.models: List[torch.nn.Module] = []
        for name in self.model_names:
            if name == "MossFormer2_SE_48K":
                net = MossFormer2_SE_48K(self.args).model
                _load_checkpoint_into_model(net, self.checkpoint_path)
                net.to(self.device)
                net.eval()
                self.models.append(net)

    def __call__(
        self,
        input_path: Union[str, Path],
        online_write: bool = False,
        output_path: Optional[Union[str, Path]] = None,
    ) -> Optional[Union[np.ndarray, Dict[str, np.ndarray]]]:
        src = Path(input_path)
        if src.is_dir():
            audio_files = sorted(
                p
                for p in src.iterdir()
                if p.is_file()
                and p.suffix.lower() in {".wav", ".flac", ".mp3", ".m4a", ".ogg", ".aac"}
            )
            results: Dict[str, np.ndarray] = {}
            for file_path in audio_files:
                enhanced = self._enhance_single_file(file_path)
                if online_write and output_path is not None:
                    out_dir = Path(output_path)
                    out_dir.mkdir(parents=True, exist_ok=True)
                    sf.write(
                        str(out_dir / f"{file_path.stem}.wav"),
                        enhanced,
                        self.args.sampling_rate,
                        format="WAV",
                    )
                else:
                    results[file_path.name] = enhanced
            return None if online_write else results

        enhanced = self._enhance_single_file(src)
        if online_write and output_path is not None:
            dst = Path(output_path)
            if dst.is_dir() or str(output_path).endswith(("/", "\\")):
                dst.mkdir(parents=True, exist_ok=True)
                dst = dst / f"{src.stem}.wav"
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
            sf.write(str(dst), enhanced, self.args.sampling_rate, format="WAV")
            return None
        return enhanced

    def _enhance_single_file(self, file_path: Path) -> np.ndarray:
        waveform = _load_mono_resampled(file_path, self.args.sampling_rate)
        current = waveform
        for model in self.models:
            current = decode_mossformer2_se_48k(model, self.device, current, self.args)
        return current

    def write(
        self,
        results: Union[np.ndarray, Dict[str, np.ndarray]],
        output_path: Union[str, Path],
    ) -> None:
        dst = Path(output_path)
        if isinstance(results, dict):
            dst.mkdir(parents=True, exist_ok=True)
            for name, wav in results.items():
                out_file = dst / f"{Path(name).stem}.wav"
                sf.write(
                    str(out_file),
                    np.asarray(wav, dtype=np.float32),
                    self.args.sampling_rate,
                    format="WAV",
                )
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            sf.write(
                str(dst),
                np.asarray(results, dtype=np.float32),
                self.args.sampling_rate,
                format="WAV",
            )
