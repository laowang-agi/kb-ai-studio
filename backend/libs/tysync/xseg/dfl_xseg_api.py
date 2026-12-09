from __future__ import annotations

import os
import pickle
from pathlib import Path

import cv2
import numpy as np
import torch
from torch import nn
from torch.nn import functional as F


class _FRN2d(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.weight = nn.Parameter(torch.ones(channels))
        self.bias = nn.Parameter(torch.zeros(channels))
        self.eps = nn.Parameter(torch.full((1,), 1e-6))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        nu2 = torch.mean(x * x, dim=(2, 3), keepdim=True)
        x = x * torch.rsqrt(nu2 + torch.abs(self.eps).view(1, 1, 1, 1))
        return x * self.weight.view(1, -1, 1, 1) + self.bias.view(1, -1, 1, 1)


class _TLU(nn.Module):
    def __init__(self, channels: int):
        super().__init__()
        self.tau = nn.Parameter(torch.zeros(channels))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return torch.maximum(x, self.tau.view(1, -1, 1, 1))


class _ConvBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.conv = nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1, bias=True)
        self.frn = _FRN2d(out_ch)
        self.tlu = _TLU(out_ch)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.tlu(self.frn(self.conv(x)))


class _UpConvBlock(nn.Module):
    def __init__(self, in_ch: int, out_ch: int):
        super().__init__()
        self.conv = nn.ConvTranspose2d(in_ch, out_ch, kernel_size=3, stride=2, padding=0, bias=True)
        self.frn = _FRN2d(out_ch)
        self.tlu = _TLU(out_ch)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.conv(x)
        x = x[:, :, :-1, :-1]
        return self.tlu(self.frn(x))


class _BlurPool(nn.Module):
    def __init__(self, channels: int, filt_size: int, stride: int = 2):
        super().__init__()
        if filt_size == 2:
            coeff = np.array([1.0, 1.0], dtype=np.float32)
        elif filt_size == 3:
            coeff = np.array([1.0, 2.0, 1.0], dtype=np.float32)
        elif filt_size == 4:
            coeff = np.array([1.0, 3.0, 3.0, 1.0], dtype=np.float32)
        else:
            raise ValueError(f"Unsupported blur pool filter size: {filt_size}")

        filt = coeff[:, None] * coeff[None, :]
        filt = filt / filt.sum()
        filt = torch.from_numpy(filt).view(1, 1, filt_size, filt_size).repeat(channels, 1, 1, 1)
        self.register_buffer("filt", filt)
        pad0 = int((filt_size - 1) / 2)
        pad1 = int(np.ceil((filt_size - 1) / 2))
        self.pad = (pad0, pad1, pad0, pad1)
        self.stride = stride
        self.channels = channels

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.conv2d(F.pad(x, self.pad), self.filt, stride=self.stride, groups=self.channels)


class _XSegTorch(nn.Module):
    def __init__(self, base_ch: int = 32):
        super().__init__()
        b = base_ch
        self.conv01 = _ConvBlock(3, b)
        self.conv02 = _ConvBlock(b, b)
        self.bp0 = _BlurPool(b, 4)
        self.conv11 = _ConvBlock(b, b * 2)
        self.conv12 = _ConvBlock(b * 2, b * 2)
        self.bp1 = _BlurPool(b * 2, 3)
        self.conv21 = _ConvBlock(b * 2, b * 4)
        self.conv22 = _ConvBlock(b * 4, b * 4)
        self.bp2 = _BlurPool(b * 4, 2)
        self.conv31 = _ConvBlock(b * 4, b * 8)
        self.conv32 = _ConvBlock(b * 8, b * 8)
        self.conv33 = _ConvBlock(b * 8, b * 8)
        self.bp3 = _BlurPool(b * 8, 2)
        self.conv41 = _ConvBlock(b * 8, b * 8)
        self.conv42 = _ConvBlock(b * 8, b * 8)
        self.conv43 = _ConvBlock(b * 8, b * 8)
        self.bp4 = _BlurPool(b * 8, 2)
        self.conv51 = _ConvBlock(b * 8, b * 8)
        self.conv52 = _ConvBlock(b * 8, b * 8)
        self.conv53 = _ConvBlock(b * 8, b * 8)
        self.bp5 = _BlurPool(b * 8, 2)
        self.dense1 = nn.Linear(4 * 4 * b * 8, 512)
        self.dense2 = nn.Linear(512, 4 * 4 * b * 8)
        self.up5 = _UpConvBlock(b * 8, b * 4)
        self.uconv53 = _ConvBlock(b * 12, b * 8)
        self.uconv52 = _ConvBlock(b * 8, b * 8)
        self.uconv51 = _ConvBlock(b * 8, b * 8)
        self.up4 = _UpConvBlock(b * 8, b * 4)
        self.uconv43 = _ConvBlock(b * 12, b * 8)
        self.uconv42 = _ConvBlock(b * 8, b * 8)
        self.uconv41 = _ConvBlock(b * 8, b * 8)
        self.up3 = _UpConvBlock(b * 8, b * 4)
        self.uconv33 = _ConvBlock(b * 12, b * 8)
        self.uconv32 = _ConvBlock(b * 8, b * 8)
        self.uconv31 = _ConvBlock(b * 8, b * 8)
        self.up2 = _UpConvBlock(b * 8, b * 4)
        self.uconv22 = _ConvBlock(b * 8, b * 4)
        self.uconv21 = _ConvBlock(b * 4, b * 4)
        self.up1 = _UpConvBlock(b * 4, b * 2)
        self.uconv12 = _ConvBlock(b * 4, b * 2)
        self.uconv11 = _ConvBlock(b * 2, b * 2)
        self.up0 = _UpConvBlock(b * 2, b)
        self.uconv02 = _ConvBlock(b * 2, b)
        self.uconv01 = _ConvBlock(b, b)
        self.out_conv = nn.Conv2d(b, 1, kernel_size=3, padding=1, bias=True)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = self.conv01(x)
        x = x0 = self.conv02(x)
        x = self.bp0(x)
        x = self.conv11(x)
        x = x1 = self.conv12(x)
        x = self.bp1(x)
        x = self.conv21(x)
        x = x2 = self.conv22(x)
        x = self.bp2(x)
        x = self.conv31(x)
        x = self.conv32(x)
        x = x3 = self.conv33(x)
        x = self.bp3(x)
        x = self.conv41(x)
        x = self.conv42(x)
        x = x4 = self.conv43(x)
        x = self.bp4(x)
        x = self.conv51(x)
        x = self.conv52(x)
        x = x5 = self.conv53(x)
        x = self.bp5(x)
        x = torch.flatten(x, 1)
        x = self.dense1(x)
        x = self.dense2(x)
        x = x.view(-1, 256, 4, 4)
        x = self.up5(x)
        x = self.uconv53(torch.cat([x, x5], dim=1))
        x = self.uconv52(x)
        x = self.uconv51(x)
        x = self.up4(x)
        x = self.uconv43(torch.cat([x, x4], dim=1))
        x = self.uconv42(x)
        x = self.uconv41(x)
        x = self.up3(x)
        x = self.uconv33(torch.cat([x, x3], dim=1))
        x = self.uconv32(x)
        x = self.uconv31(x)
        x = self.up2(x)
        x = self.uconv22(torch.cat([x, x2], dim=1))
        x = self.uconv21(x)
        x = self.up1(x)
        x = self.uconv12(torch.cat([x, x1], dim=1))
        x = self.uconv11(x)
        x = self.up0(x)
        x = self.uconv02(torch.cat([x, x0], dim=1))
        x = self.uconv01(x)
        return torch.sigmoid(self.out_conv(x))


def _resolve_model_path(model_path: str | os.PathLike[str] | None) -> Path:
    candidates: list[Path] = []
    if model_path:
        candidates.append(Path(model_path))
    env_path = os.environ.get("LIP_SYNC_XSEG_MODEL_PATH")
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend([
        Path("/app/backend/models/XSeg_256.npy"),
        Path("models/XSeg_256.npy"),
        Path("/app/backend/data/xseg_smoke/XSeg_256.npy"),
    ])
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        "XSeg model not found. Set LIP_SYNC_XSEG_MODEL_PATH or place XSeg_256.npy in /app/backend/models."
    )


def _load_weights(model: _XSegTorch, path: Path) -> None:
    with path.open("rb") as file_obj:
        weights = pickle.load(file_obj)

    def load_conv(prefix: str, module: _ConvBlock) -> None:
        module.conv.weight.data.copy_(torch.from_numpy(weights[f"{prefix}/conv/weight:0"].transpose(3, 2, 0, 1)))
        module.conv.bias.data.copy_(torch.from_numpy(weights[f"{prefix}/conv/bias:0"]))
        module.frn.weight.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/weight:0"]))
        module.frn.bias.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/bias:0"]))
        module.frn.eps.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/eps:0"]))
        module.tlu.tau.data.copy_(torch.from_numpy(weights[f"{prefix}/tlu/tau:0"]))

    def load_up(prefix: str, module: _UpConvBlock) -> None:
        module.conv.weight.data.copy_(torch.from_numpy(weights[f"{prefix}/conv/weight:0"].transpose(3, 2, 0, 1)))
        module.conv.bias.data.copy_(torch.from_numpy(weights[f"{prefix}/conv/bias:0"]))
        module.frn.weight.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/weight:0"]))
        module.frn.bias.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/bias:0"]))
        module.frn.eps.data.copy_(torch.from_numpy(weights[f"{prefix}/frn/eps:0"]))
        module.tlu.tau.data.copy_(torch.from_numpy(weights[f"{prefix}/tlu/tau:0"]))

    for name, module in model.named_modules():
        if isinstance(module, _ConvBlock):
            load_conv(name, module)
        elif isinstance(module, _UpConvBlock):
            load_up(name, module)
        elif isinstance(module, nn.Conv2d) and name == "out_conv":
            module.weight.data.copy_(torch.from_numpy(weights["out_conv/weight:0"].transpose(3, 2, 0, 1)))
            module.bias.data.copy_(torch.from_numpy(weights["out_conv/bias:0"]))
        elif isinstance(module, nn.Linear) and name in {"dense1", "dense2"}:
            module.weight.data.copy_(torch.from_numpy(weights[f"{name}/weight:0"].T))
            module.bias.data.copy_(torch.from_numpy(weights[f"{name}/bias:0"]))


class XsegNet:
    def __init__(self, model_name: str | None = None, provider: str = "gpu", model_path: str | None = None):
        del model_name
        self.model_path = _resolve_model_path(model_path)
        use_cuda = provider != "cpu" and torch.cuda.is_available()
        self.device = torch.device("cuda" if use_cuda else "cpu")
        self.model = _XSegTorch().to(self.device).eval()
        _load_weights(self.model, self.model_path)
        self.threshold = float(os.environ.get("LIP_SYNC_XSEG_THRESHOLD", "0.25"))
        self.close_kernel = int(os.environ.get("LIP_SYNC_XSEG_CLOSE_KERNEL", "0"))
        print(f"[XSeg] Loaded {self.model_path} on {self.device}", flush=True)

    def forward(self, img_bgr: np.ndarray, postprocess: bool = False) -> np.ndarray:
        if img_bgr is None or img_bgr.size == 0:
            raise ValueError("XSeg input image is empty")
        original_h, original_w = img_bgr.shape[:2]
        if (original_h, original_w) != (256, 256):
            img_bgr = cv2.resize(img_bgr, (256, 256), interpolation=cv2.INTER_CUBIC)
        x = torch.from_numpy(img_bgr.astype(np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0).to(self.device)
        with torch.no_grad():
            mask = self.model(x).squeeze().detach().cpu().numpy().astype(np.float32)
        if postprocess:
            mask_u8 = (mask >= self.threshold).astype(np.uint8) * 255
            if self.close_kernel > 1:
                kernel_size = self.close_kernel if self.close_kernel % 2 == 1 else self.close_kernel + 1
                kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
                mask_u8 = cv2.morphologyEx(mask_u8, cv2.MORPH_CLOSE, kernel, iterations=1)
            mask = mask_u8.astype(np.float32) / 255.0
        if (original_h, original_w) != (256, 256):
            mask = cv2.resize(mask, (original_w, original_h), interpolation=cv2.INTER_LINEAR)
        return np.clip(mask, 0.0, 1.0)
