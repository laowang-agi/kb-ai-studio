"""Build the GFPGAN TensorRT engine from the bundled ONNX model."""

from __future__ import annotations

import argparse
import os
from pathlib import Path


def build_engine(
    onnx_path: Path,
    engine_path: Path,
    *,
    fp16: bool = False,
    workspace_gb: int = 2,
) -> None:
    import tensorrt as trt

    logger = trt.Logger(trt.Logger.INFO)
    builder = trt.Builder(logger)
    flag = 1 << int(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH)
    network = builder.create_network(flag)
    parser = trt.OnnxParser(network, logger)

    print(f"[GFPGAN][TRT] Parsing ONNX: {onnx_path}", flush=True)
    if not parser.parse(onnx_path.read_bytes()):
        for index in range(parser.num_errors):
            print(parser.get_error(index), flush=True)
        raise RuntimeError("Failed to parse GFPGAN ONNX model")

    for index in range(network.num_inputs):
        tensor = network.get_input(index)
        print(f"[GFPGAN][TRT] input {tensor.name}: shape={list(tensor.shape)} dtype={tensor.dtype}", flush=True)
    for index in range(network.num_outputs):
        tensor = network.get_output(index)
        print(f"[GFPGAN][TRT] output {tensor.name}: shape={list(tensor.shape)} dtype={tensor.dtype}", flush=True)

    config = builder.create_builder_config()
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, int(workspace_gb) * (1 << 30))
    if fp16 and builder.platform_has_fast_fp16:
        config.set_flag(trt.BuilderFlag.FP16)

    print(f"[GFPGAN][TRT] Building engine: {engine_path}", flush=True)
    serialized = builder.build_serialized_network(network, config)
    if serialized is None:
        raise RuntimeError("TensorRT build_serialized_network returned None")
    engine_path.parent.mkdir(parents=True, exist_ok=True)
    engine_path.write_bytes(serialized)
    print(f"[GFPGAN][TRT] Engine written: {engine_path} ({engine_path.stat().st_size / 1024 / 1024:.1f} MB)", flush=True)


def main() -> None:
    default_model_dir = Path(os.getenv("SUPER_RES_TRT_MODEL_DIR", "models"))
    parser = argparse.ArgumentParser()
    parser.add_argument("--onnx", default=str(default_model_dir / "GNv1.4.onnx"))
    parser.add_argument("--engine", default=None)
    parser.add_argument("--fp16", action="store_true")
    parser.add_argument("--workspace-gb", type=int, default=int(os.getenv("SUPER_RES_TRT_WORKSPACE_GB", "2")))
    args = parser.parse_args()
    engine_path = Path(args.engine) if args.engine else default_model_dir / ("GNv1.4.engine" if args.fp16 else "GNv1.4_fp32.engine")

    build_engine(
        Path(args.onnx),
        engine_path,
        fp16=args.fp16,
        workspace_gb=args.workspace_gb,
    )


if __name__ == "__main__":
    main()
