"""TensorRT runner for GFPGAN super-resolution."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Tuple

import numpy as np


def _to_tuple(shape: Iterable[int]) -> Tuple[int, ...]:
    return tuple(int(dim) for dim in shape)


class GFPGANTRTEngine:
    """Run a static GFPGAN TensorRT engine.

    The bundled GFPGANv1.4 ONNX model uses a single float input named `input`
    with shape [1, 3, 512, 512] and returns one float output [1, 3, 512, 512].
    """

    def __init__(self, engine_path: str | Path):
        self.engine_path = str(Path(engine_path).expanduser().resolve())
        self._load_engine()

    def _load_engine(self) -> None:
        import tensorrt as trt
        import torch

        self.trt = trt
        self.torch = torch
        logger = trt.Logger(trt.Logger.WARNING)
        with open(self.engine_path, "rb") as file_obj:
            engine_bytes = file_obj.read()
        runtime = trt.Runtime(logger)
        engine = runtime.deserialize_cuda_engine(engine_bytes)
        if engine is None:
            raise RuntimeError(f"Failed to deserialize TensorRT engine: {self.engine_path}")

        self.runtime = runtime
        self.engine = engine
        self.context = engine.create_execution_context()
        self.input_names: List[str] = []
        self.output_names: List[str] = []
        self.tensor_dtypes: Dict[str, object] = {}
        self.tensor_shapes: Dict[str, Tuple[int, ...]] = {}

        for index in range(engine.num_io_tensors):
            name = engine.get_tensor_name(index)
            mode = engine.get_tensor_mode(name)
            self.tensor_dtypes[name] = engine.get_tensor_dtype(name)
            self.tensor_shapes[name] = _to_tuple(engine.get_tensor_shape(name))
            if mode == trt.TensorIOMode.INPUT:
                self.input_names.append(name)
            else:
                self.output_names.append(name)

        if len(self.input_names) != 1:
            raise RuntimeError(f"Expected 1 GFPGAN TensorRT input, found {self.input_names}")
        if len(self.output_names) != 1:
            raise RuntimeError(f"Expected 1 GFPGAN TensorRT output, found {self.output_names}")

        print(
            f"[GFPGAN][TRT] Loaded {self.engine_path} "
            f"inputs={self.input_names} outputs={self.output_names}",
            flush=True,
        )

    def _torch_dtype(self, trt_dtype):
        trt = self.trt
        torch = self.torch
        if trt_dtype == trt.float16:
            return torch.float16
        if trt_dtype == trt.float32:
            return torch.float32
        if trt_dtype == trt.int32:
            return torch.int32
        if trt_dtype == trt.int8:
            return torch.int8
        if hasattr(trt, "int64") and trt_dtype == trt.int64:
            return torch.int64
        raise TypeError(f"Unsupported TensorRT dtype: {trt_dtype}")

    def forward(self, image_tensor: np.ndarray):
        torch = self.torch
        if not isinstance(image_tensor, np.ndarray):
            image_tensor = np.asarray(image_tensor)
        image_tensor = np.ascontiguousarray(image_tensor)

        input_name = self.input_names[0]
        output_name = self.output_names[0]
        target_dtype = self._torch_dtype(self.tensor_dtypes[input_name])
        input_tensor = torch.from_numpy(image_tensor).to(device="cuda", dtype=target_dtype).contiguous()
        self._set_input_shape(input_name, tuple(input_tensor.shape))

        output_shape = tuple(int(dim) for dim in self.context.get_tensor_shape(output_name))
        if any(dim <= 0 for dim in output_shape):
            raise RuntimeError(f"TensorRT output shape is not concrete: {output_name}={output_shape}")
        output_tensor = torch.empty(
            output_shape,
            dtype=self._torch_dtype(self.tensor_dtypes[output_name]),
            device=input_tensor.device,
        )

        self.context.set_tensor_address(input_name, int(input_tensor.data_ptr()))
        self.context.set_tensor_address(output_name, int(output_tensor.data_ptr()))
        ok = self.context.execute_async_v3(stream_handle=torch.cuda.current_stream().cuda_stream)
        if not ok:
            raise RuntimeError("GFPGAN TensorRT execute_async_v3 returned false")
        output = output_tensor.detach().cpu().numpy()
        return [output.astype(np.float32, copy=False)]

    def _set_input_shape(self, name: str, shape: Tuple[int, ...]) -> None:
        try:
            result = self.context.set_input_shape(name, shape)
            if result is False:
                raise RuntimeError(f"TensorRT rejected input shape {name}={shape}")
        except AttributeError:
            return
        except Exception:
            static_shape = self.tensor_shapes.get(name, ())
            if any(dim < 0 for dim in static_shape):
                raise
