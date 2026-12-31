"""TensorRT runner for the DINet lip-sync generator."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Tuple


def _to_tuple(shape: Iterable[int]) -> Tuple[int, ...]:
    return tuple(int(dim) for dim in shape)


class LipSyncTRTEngine:
    """Run the exported DINet TensorRT engine with CUDA torch tensors.

    The production model currently used by this repo is exported from the
    encrypted ``dlp.onnx`` payload after loading ``face_G`` into ``DINetV1``.
    That engine has the same three-input signature as the PyTorch model:

    - ``source_img``: [B, 3, 256, 256]
    - ``ref_img``: [B, 3, 256, 256]
    - ``audio_feature``: [B, 256, T]

    Older reference engines used a two-input wrapper. The runner still detects
    that form so startup fails loudly only when shapes are genuinely unknown.
    """

    def __init__(self, engine_path: str | Path):
        self.engine_path = str(Path(engine_path).expanduser().resolve())
        self._load_engine()

    def _load_engine(self) -> None:
        import tensorrt as trt

        self.trt = trt
        self.torch = __import__("torch")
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
        self.max_batch_size = 0
        self.interface = "unknown"

        for index in range(engine.num_io_tensors):
            name = engine.get_tensor_name(index)
            mode = engine.get_tensor_mode(name)
            dtype = engine.get_tensor_dtype(name)
            shape = _to_tuple(engine.get_tensor_shape(name))
            self.tensor_dtypes[name] = dtype
            self.tensor_shapes[name] = shape
            if mode == trt.TensorIOMode.INPUT:
                self.input_names.append(name)
                max_batch = self._get_profile_max_batch(name, shape)
                if max_batch > 0:
                    self.max_batch_size = max_batch if self.max_batch_size == 0 else min(self.max_batch_size, max_batch)
            else:
                self.output_names.append(name)

        if len(self.input_names) == 3:
            self.interface = "dinet_v1"
        elif len(self.input_names) == 2:
            self.interface = "legacy_concat"
        else:
            raise RuntimeError(f"Expected 2 or 3 TensorRT inputs, found {self.input_names}")
        if len(self.output_names) != 1:
            raise RuntimeError(f"Expected 1 TensorRT output, found {self.output_names}")
        if self.max_batch_size <= 0:
            self.max_batch_size = 1

        print(
            f"[LipSync][TRT] Loaded {self.engine_path} "
            f"interface={self.interface} inputs={self.input_names} "
            f"outputs={self.output_names} max_batch={self.max_batch_size}",
            flush=True,
        )

    def _get_profile_max_batch(self, name: str, static_shape: Tuple[int, ...]) -> int:
        try:
            _min_shape, _opt_shape, max_shape = self.engine.get_tensor_profile_shape(name, 0)
            if max_shape and int(max_shape[0]) > 0:
                return int(max_shape[0])
        except Exception:
            pass
        if static_shape and static_shape[0] > 0:
            return int(static_shape[0])
        return 0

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

    def _match_dinet_v1_inputs(self, source_img, ref_img, audio_feature):
        inputs = {}
        for name in self.input_names:
            shape = self.tensor_shapes.get(name, ())
            lowered = name.lower()
            if "audio" in lowered or (len(shape) == 3 and shape[1] == 256):
                inputs[name] = audio_feature
            elif "source" in lowered or "mask" in lowered:
                inputs[name] = source_img
            elif "ref" in lowered or "reference" in lowered:
                inputs[name] = ref_img
        if len(inputs) != 3:
            # The exporter in this repo writes source/ref/audio in this order.
            inputs = {
                self.input_names[0]: source_img,
                self.input_names[1]: ref_img,
                self.input_names[2]: audio_feature,
            }
        return inputs

    def _match_legacy_inputs(self, audio_feature, concat_images):
        inputs = {}
        for name in self.input_names:
            shape = self.tensor_shapes.get(name, ())
            lowered = name.lower()
            if "audio" in lowered or (len(shape) == 3 and shape[1] == 256):
                inputs[name] = audio_feature
            elif "concat" in lowered or (len(shape) == 4 and shape[1] == 6):
                inputs[name] = concat_images
        if len(inputs) != 2:
            inputs[self.input_names[0]] = audio_feature
            inputs[self.input_names[1]] = concat_images
        return inputs

    def infer(self, source_img, ref_img, audio_feature=None):
        if audio_feature is None:
            raise TypeError("LipSyncTRTEngine.infer requires source_img, ref_img, audio_feature")

        if audio_feature.shape[1] != 256 and audio_feature.shape[2] == 256:
            audio_feature = audio_feature.transpose(1, 2).contiguous()
        if audio_feature.shape[1] != 256:
            raise ValueError(f"TRT audio feature must be [B, 256, T], got {tuple(audio_feature.shape)}")

        batch_size = int(audio_feature.shape[0])
        if batch_size != int(source_img.shape[0]) or batch_size != int(ref_img.shape[0]):
            raise ValueError(
                f"TensorRT input batch mismatch: audio={tuple(audio_feature.shape)}, "
                f"source={tuple(source_img.shape)}, ref={tuple(ref_img.shape)}"
            )

        if batch_size > self.max_batch_size:
            outputs = []
            for start in range(0, batch_size, self.max_batch_size):
                end = min(start + self.max_batch_size, batch_size)
                outputs.append(self._infer_one(source_img[start:end], ref_img[start:end], audio_feature[start:end]))
            return self.torch.cat(outputs, dim=0)
        return self._infer_one(source_img, ref_img, audio_feature)

    def _infer_one(self, source_img, ref_img, audio_feature):
        torch = self.torch
        if not audio_feature.is_cuda or not source_img.is_cuda or not ref_img.is_cuda:
            raise ValueError("TensorRT lip-sync inputs must be CUDA tensors")

        if self.interface == "legacy_concat":
            raw_inputs = self._match_legacy_inputs(audio_feature, torch.cat((source_img, ref_img), 1))
        else:
            raw_inputs = self._match_dinet_v1_inputs(source_img, ref_img, audio_feature)
        inputs = {}
        for name, tensor in raw_inputs.items():
            target_dtype = self._torch_dtype(self.tensor_dtypes[name])
            tensor = tensor.to(dtype=target_dtype).contiguous()
            inputs[name] = tensor
            self._set_input_shape(name, tuple(tensor.shape))

        output_name = self.output_names[0]
        output_shape = tuple(int(dim) for dim in self.context.get_tensor_shape(output_name))
        if any(dim <= 0 for dim in output_shape):
            raise RuntimeError(f"TensorRT output shape is not concrete: {output_name}={output_shape}")
        output = torch.empty(
            output_shape,
            dtype=self._torch_dtype(self.tensor_dtypes[output_name]),
            device=audio_feature.device,
        )

        for name, tensor in inputs.items():
            self.context.set_tensor_address(name, int(tensor.data_ptr()))
        self.context.set_tensor_address(output_name, int(output.data_ptr()))

        stream = torch.cuda.current_stream().cuda_stream
        ok = self.context.execute_async_v3(stream_handle=stream)
        if not ok:
            raise RuntimeError("TensorRT execute_async_v3 returned false")
        return output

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
