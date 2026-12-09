"""Export the current encrypted lip-sync model and build a TensorRT engine.

The production lip-sync model is stored in ``models/dlp.onnx`` as an encrypted
payload. Despite the suffix, it is not a plain ONNX file. This tool loads that
payload through the same runtime decryptor used by the app, reconstructs the
current ``DINetV1`` generator from ``face_G``, exports a matching ONNX graph,
and optionally builds a TensorRT engine from that ONNX.
"""

from __future__ import annotations

import argparse
import os
import types
from pathlib import Path


def _default_model_dir() -> Path:
    return Path(os.getenv("LIP_SYNC_TRT_MODEL_DIR", "models"))


def _value_item(value):
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):
        try:
            return value.item()
        except Exception:
            pass
    return value


def _export_metadata(payload: dict, metadata_path: Path) -> None:
    import numpy as np

    keys = ["model_input_size", "fuse_mask", "nblend", "wh", "input_mask", "input_mask_re"]
    missing = [key for key in keys if key not in payload]
    if missing:
        raise KeyError(f"Protected lip-sync payload missing metadata keys: {missing}")
    metadata_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        metadata_path,
        model_name=str(_value_item(payload.get("model_name", ""))),
        model_input_size=payload["model_input_size"],
        fuse_mask=payload["fuse_mask"],
        nblend=payload["nblend"],
        wh=payload["wh"],
        input_mask=payload["input_mask"],
        input_mask_re=payload["input_mask_re"],
    )
    print(f"[LipSync][TRT] Metadata written: {metadata_path}", flush=True)


def _patch_adaat_for_trt_export(netg) -> int:
    """Replace AdaAT's 5D grid_sample with a TensorRT-friendly 4D equivalent.

    TensorRT only accepts 4D GridSample. The production AdaAT implementation
    calls 5D GridSample with a synthetic z grid. With align_corners=False, that
    z grid performs a fixed interpolation between neighboring feature channels.
    We make that interpolation explicit, then run one 4D GridSample per channel
    by flattening batch and channel into the batch dimension.
    """

    import torch
    from einops import rearrange, repeat

    from tysync.FaceFlowNet.models.UNet import AdaAT, make_coordinate_grid_3d

    def depth_resample_align_false(feature_map):
        batch, channels, height, width = feature_map.shape
        del batch, height, width
        device = feature_map.device
        dtype = feature_map.dtype

        positions = torch.arange(channels, device=device, dtype=dtype)
        if channels > 1:
            z_norm = 2 * (positions / (channels - 1)) - 1
        else:
            z_norm = torch.zeros_like(positions)
        z_real = ((z_norm + 1) * channels - 1) / 2
        z0_float = torch.floor(z_real)
        z1_float = z0_float + 1
        w1 = z_real - z0_float
        w0 = 1 - w1

        z0 = z0_float.clamp(0, channels - 1).long()
        z1 = z1_float.clamp(0, channels - 1).long()
        valid0 = ((z0_float >= 0) & (z0_float <= channels - 1)).to(dtype).view(1, channels, 1, 1)
        valid1 = ((z1_float >= 0) & (z1_float <= channels - 1)).to(dtype).view(1, channels, 1, 1)

        return (
            feature_map.index_select(1, z0) * (w0.view(1, channels, 1, 1) * valid0)
            + feature_map.index_select(1, z1) * (w1.view(1, channels, 1, 1) * valid1)
        )

    def grid_sample_2d_bilinear_zeros_align_false(image, grid):
        batch, channels, height, width = image.shape
        if channels != 1:
            raise ValueError(f"Export bilinear sampler expects one channel, got {channels}")

        x = ((grid[..., 0] + 1) * width - 1) * 0.5
        y = ((grid[..., 1] + 1) * height - 1) * 0.5

        x0 = torch.floor(x)
        y0 = torch.floor(y)
        x1 = x0 + 1
        y1 = y0 + 1

        valid00 = (x0 >= 0) & (x0 <= width - 1) & (y0 >= 0) & (y0 <= height - 1)
        valid01 = (x0 >= 0) & (x0 <= width - 1) & (y1 >= 0) & (y1 <= height - 1)
        valid10 = (x1 >= 0) & (x1 <= width - 1) & (y0 >= 0) & (y0 <= height - 1)
        valid11 = (x1 >= 0) & (x1 <= width - 1) & (y1 >= 0) & (y1 <= height - 1)

        x0_safe = x0.clamp(0, width - 1).long()
        x1_safe = x1.clamp(0, width - 1).long()
        y0_safe = y0.clamp(0, height - 1).long()
        y1_safe = y1.clamp(0, height - 1).long()

        flat = image.reshape(batch, height * width)

        def gather(y_index, x_index):
            index = (y_index * width + x_index).reshape(batch, -1)
            return torch.gather(flat, 1, index).reshape(batch, height, width)

        v00 = gather(y0_safe, x0_safe)
        v01 = gather(y1_safe, x0_safe)
        v10 = gather(y0_safe, x1_safe)
        v11 = gather(y1_safe, x1_safe)

        w00 = (x1 - x) * (y1 - y) * valid00.to(image.dtype)
        w01 = (x1 - x) * (y - y0) * valid01.to(image.dtype)
        w10 = (x - x0) * (y1 - y) * valid10.to(image.dtype)
        w11 = (x - x0) * (y - y0) * valid11.to(image.dtype)
        return (v00 * w00 + v01 * w01 + v10 * w10 + v11 * w11).unsqueeze(1)

    def exportable_forward(self, feature_map, para_code):
        batch, channels, height, width = (
            feature_map.size(0),
            feature_map.size(1),
            feature_map.size(2),
            feature_map.size(3),
        )
        para_code = self.commn_linear(para_code)
        scale = self.scale(para_code).unsqueeze(-1) * 2
        angle = self.rotation(para_code).unsqueeze(-1) * 3.14159
        rotation_matrix = torch.cat([torch.cos(angle), -torch.sin(angle), torch.sin(angle), torch.cos(angle)], -1)
        translation = self.translation(para_code).view(batch, self.feature_ch, 2)

        grid_xy, _grid_z = make_coordinate_grid_3d((channels, height, width), feature_map.type())
        grid_xy = grid_xy.unsqueeze(0).repeat(batch, 1, 1, 1, 1)
        scale = scale.unsqueeze(2).unsqueeze(3).repeat(1, 1, height, width, 1)
        translation = translation.unsqueeze(2).unsqueeze(3).repeat(1, 1, height, width, 1)
        rotation_matrix = rearrange(rotation_matrix, "b d e -> b d () () e")
        rotation_matrix = repeat(rotation_matrix, "b d h w e -> b d (h h1) (w w1) e", h1=height, w1=width)
        grid_xy_expand = rearrange(grid_xy, "b d h w (t e) -> b (d h w) t e", e=1)
        rotation_matrix_expand = rearrange(rotation_matrix, "b d h w (t e) -> b (d h w) t e", t=2, e=2)
        trans_grid = (
            rearrange(
                torch.matmul(rotation_matrix_expand, grid_xy_expand),
                "b (d h w) t e -> b d h w (t e)",
                d=channels,
                h=height,
                w=width,
            )
            * scale
            + translation
        )

        feature_depth = depth_resample_align_false(feature_map)
        feature_4d = feature_depth.reshape(batch * channels, 1, height, width)
        grid_4d = trans_grid.reshape(batch * channels, height, width, 2)
        return grid_sample_2d_bilinear_zeros_align_false(feature_4d, grid_4d).reshape(batch, channels, height, width)

    patched = 0
    for module in netg.modules():
        if isinstance(module, AdaAT):
            module.forward = types.MethodType(exportable_forward, module)
            patched += 1
    return patched


def export_onnx_from_protected_payload(
    protected_model_path: Path,
    onnx_path: Path,
    metadata_path: Path,
    *,
    opset: int = 17,
    audio_sequence: int = 16,
    dynamo_export: bool = False,
) -> None:
    import torch

    from tysync.FaceFlowNet.config.check_cfg import TestOptions
    from tysync.FaceFlowNet.models.voiceanimation_model import L2FaceAudioModel
    from tysync.FaceFlowNet.ty_interface import _load_protected_payload, _model_array

    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required to export the lip-sync TensorRT ONNX graph")

    protected_model_path = protected_model_path.expanduser().resolve()
    onnx_path = onnx_path.expanduser().resolve()
    metadata_path = metadata_path.expanduser().resolve()
    print(f"[LipSync][TRT] Loading protected payload: {protected_model_path}", flush=True)
    payload = _load_protected_payload(str(protected_model_path))

    if "face_G" not in payload:
        raise KeyError("Protected lip-sync payload missing face_G weights")

    model_input_size = _model_array(payload["model_input_size"]).reshape(-1)
    if len(model_input_size) == 0:
        raise ValueError("Protected lip-sync payload has invalid model_input_size")
    image_size = int(model_input_size[0])

    opt = TestOptions().parse()
    opt.isTrain = False
    opt.netG = str(_value_item(payload["model_name"]))
    opt.dataloader_size = image_size
    opt.ngf = int(_value_item(payload["model_ngf"]))

    model = L2FaceAudioModel(opt)
    model.netG.load_state_dict(payload["face_G"])
    netg = model.netG.cuda().eval()
    patched_adaat = _patch_adaat_for_trt_export(netg)
    print(f"[LipSync][TRT] Patched AdaAT modules for export: {patched_adaat}", flush=True)

    source_img = torch.rand(1, 3, image_size, image_size, device="cuda", dtype=torch.float32)
    ref_img = torch.rand(1, 3, image_size, image_size, device="cuda", dtype=torch.float32)
    audio_feature = torch.rand(1, 256, audio_sequence, device="cuda", dtype=torch.float32)

    with torch.no_grad():
        sample_output = netg(source_img, ref_img, audio_feature)
    print(
        "[LipSync][TRT] Export source payload "
        f"model_name={opt.netG} image_size={image_size} "
        f"sample_output={tuple(sample_output.shape)} dtype={sample_output.dtype}",
        flush=True,
    )

    onnx_path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        netg,
        (source_img, ref_img, audio_feature),
        str(onnx_path),
        input_names=["source_img", "ref_img", "audio_feature"],
        output_names=["generated_face"],
        dynamic_axes={
            "source_img": {0: "batch"},
            "ref_img": {0: "batch"},
            "audio_feature": {0: "batch", 2: "audio_frames"},
            "generated_face": {0: "batch"},
        },
        opset_version=opset,
        do_constant_folding=True,
        dynamo=dynamo_export,
    )
    print(f"[LipSync][TRT] ONNX written: {onnx_path} ({onnx_path.stat().st_size / 1024 / 1024:.1f} MB)", flush=True)

    _export_metadata(payload, metadata_path)


def build_engine(
    onnx_path: Path,
    engine_path: Path,
    *,
    fp16: bool = True,
    min_batch: int = 1,
    opt_batch: int = 8,
    max_batch: int = 16,
    max_audio_sequence: int = 64,
    workspace_gb: int = 2,
) -> None:
    import tensorrt as trt

    onnx_path = onnx_path.expanduser().resolve()
    engine_path = engine_path.expanduser().resolve()

    logger = trt.Logger(trt.Logger.INFO)
    builder = trt.Builder(logger)
    flag = 1 << int(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH)
    network = builder.create_network(flag)
    parser = trt.OnnxParser(network, logger)

    print(f"[LipSync][TRT] Parsing ONNX: {onnx_path}", flush=True)
    current_dir = Path.cwd()
    try:
        os.chdir(onnx_path.parent)
        parsed = parser.parse(onnx_path.read_bytes())
    finally:
        os.chdir(current_dir)
    if not parsed:
        for index in range(parser.num_errors):
            print(parser.get_error(index), flush=True)
        raise RuntimeError("Failed to parse lip-sync ONNX model")

    config = builder.create_builder_config()
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, int(workspace_gb) * (1 << 30))
    if fp16 and builder.platform_has_fast_fp16:
        config.set_flag(trt.BuilderFlag.FP16)
        print("[LipSync][TRT] FP16 builder flag enabled", flush=True)

    profile = builder.create_optimization_profile()
    for index in range(network.num_inputs):
        tensor = network.get_input(index)
        shape = list(tensor.shape)
        min_shape = shape.copy()
        opt_shape = shape.copy()
        max_shape = shape.copy()
        for dim_index, value in enumerate(shape):
            if value == -1:
                if dim_index == 0:
                    min_shape[dim_index] = min_batch
                    opt_shape[dim_index] = opt_batch
                    max_shape[dim_index] = max_batch
                elif tensor.name == "audio_feature":
                    min_shape[dim_index] = 1
                    opt_shape[dim_index] = 16
                    max_shape[dim_index] = max_audio_sequence
                else:
                    min_shape[dim_index] = 1
                    opt_shape[dim_index] = 256
                    max_shape[dim_index] = 256
        profile.set_shape(tensor.name, tuple(min_shape), tuple(opt_shape), tuple(max_shape))
        print(
            f"[LipSync][TRT] profile {tensor.name}: min={min_shape} opt={opt_shape} max={max_shape}",
            flush=True,
        )
    config.add_optimization_profile(profile)

    print(f"[LipSync][TRT] Building engine: {engine_path}", flush=True)
    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise RuntimeError("TensorRT build_serialized_network returned None")
    engine_path.parent.mkdir(parents=True, exist_ok=True)
    engine_path.write_bytes(serialized)
    print(f"[LipSync][TRT] Engine written: {engine_path} ({engine_path.stat().st_size / 1024 / 1024:.1f} MB)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    default_model_dir = _default_model_dir()
    parser.add_argument("--protected-model", default=str(default_model_dir / "dlp.onnx"))
    parser.add_argument("--onnx", default=str(default_model_dir / "dinet_v1_from_dlp.onnx"))
    parser.add_argument("--engine", default=str(default_model_dir / "dinet_v1_from_dlp_fp16.engine"))
    parser.add_argument("--metadata", default=str(default_model_dir / "dinet_v1_from_dlp.metadata.npz"))
    parser.add_argument("--export-from-protected", action="store_true")
    parser.add_argument("--skip-build", action="store_true")
    parser.add_argument("--no-fp16", action="store_true")
    parser.add_argument("--opset", type=int, default=17)
    parser.add_argument("--audio-sequence", type=int, default=16)
    parser.add_argument("--dynamo-export", action="store_true")
    parser.add_argument("--min-batch", type=int, default=1)
    parser.add_argument("--opt-batch", type=int, default=int(os.getenv("LIP_SYNC_TRT_OPT_BATCH", "8")))
    parser.add_argument("--max-batch", type=int, default=int(os.getenv("LIP_SYNC_TRT_MAX_BATCH", "16")))
    parser.add_argument("--max-audio-sequence", type=int, default=int(os.getenv("LIP_SYNC_TRT_MAX_AUDIO_SEQUENCE", "64")))
    parser.add_argument("--workspace-gb", type=int, default=int(os.getenv("LIP_SYNC_TRT_WORKSPACE_GB", "2")))
    args = parser.parse_args()

    onnx_path = Path(args.onnx)
    if args.export_from_protected:
        export_onnx_from_protected_payload(
            Path(args.protected_model),
            onnx_path,
            Path(args.metadata),
            opset=args.opset,
            audio_sequence=args.audio_sequence,
            dynamo_export=args.dynamo_export,
        )
    elif not onnx_path.exists():
        raise FileNotFoundError(
            f"ONNX model not found: {onnx_path}. "
            "Run with --export-from-protected to export it from models/dlp.onnx."
        )

    if not args.skip_build:
        build_engine(
            onnx_path,
            Path(args.engine),
            fp16=not args.no_fp16,
            min_batch=args.min_batch,
            opt_batch=args.opt_batch,
            max_batch=args.max_batch,
            max_audio_sequence=args.max_audio_sequence,
            workspace_gb=args.workspace_gb,
        )


if __name__ == "__main__":
    main()
