import sys
import os
import time
# 添加项目根目录到Python路径
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '../../../../')))

from cv2box import CVImage, MyFpsCounter
from tysync.model_lib import ModelBase
MODEL_ZOO = {"GFPGANv1.4": {"model_path": "models/GNv1.4.onnx"}}


def _env_flag(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _default_model_path(filename):
    model_dir = os.environ.get("SUPER_RES_TRT_MODEL_DIR")
    if model_dir:
        return os.path.abspath(os.path.join(model_dir, filename))
    cwd_path = os.path.abspath(os.path.join("models", filename))
    if os.path.exists(cwd_path):
        return cwd_path
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../../../models", filename))


class GFPGAN(ModelBase):

    def __init__(self, model_type='GFPGANv1.4', provider='gpu'):
        self.trt_engine = None
        use_trt_engine = provider in {"engine", "trt_engine", "tensorrt_engine"} or _env_flag("SUPER_RES_TRT_ENABLED", True)
        if use_trt_engine:
            try:
                from tysync.img_lib.super_res.gfpgan_onnx.gfpgan_trt import GFPGANTRTEngine
                engine_path = os.environ.get("SUPER_RES_TRT_ENGINE_PATH", _default_model_path("GNv1.4_fp32.engine"))
                if not os.path.exists(engine_path):
                    raise FileNotFoundError(f"GFPGAN TensorRT engine not found: {engine_path}")
                self.trt_engine = GFPGANTRTEngine(engine_path)
                self.runtime_provider = "trt_engine"
                print("[GFPGAN][TRT] 画质增强将使用 TensorRT engine 推理", flush=True)
            except Exception as trt_exc:
                if _env_flag("SUPER_RES_TRT_STRICT", False):
                    raise
                print(f"[GFPGAN][TRT] TensorRT engine 初始化失败，回退 ONNX: {trt_exc}", flush=True)
                self.trt_engine = None

        if self.trt_engine is None:
            fallback_provider = os.environ.get("SUPER_RES_FALLBACK_PROVIDER", provider)
            if fallback_provider in {"engine", "trt_engine", "tensorrt_engine"}:
                fallback_provider = "gpu"
            super().__init__(MODEL_ZOO[model_type], fallback_provider)
            self.runtime_provider = fallback_provider

        self.model_type = model_type
        self.input_std = self.input_mean = 127.5
        self.input_size = (512, 512)

    def forward(self, face_image):
        """
        Args:
            face_image: cv2 image 0-255 BGR
        Returns:
            BGR 512x512x3 0-1
        """
        image_in = CVImage(face_image).blob((self.input_size), (self.input_mean), (self.input_std), rgb=True)
        if self.trt_engine is not None:
            image_out = self.trt_engine.forward(image_in)
        else:
            image_out = self.model.forward(image_in)
        output_face = ((image_out[0][0] + 1) / 2)[::-1].transpose(1, 2, 0).clip(0, 1)
        return output_face


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="GFPGAN single-image benchmark")
    parser.add_argument("--input", required=True, help="Input face image path")
    parser.add_argument("--output", default="", help="Optional output image path")
    args = parser.parse_args()
    fa = GFPGAN(model_type="GFPGANv1.4", provider="gpu")
    start_time = time.time()
    face = fa.forward(args.input)
    print(f"Elapsed: {(time.time() - start_time) * 1000:.2f} ms")
    if args.output:
        CVImage(face, image_format="cv2").save(args.output)
