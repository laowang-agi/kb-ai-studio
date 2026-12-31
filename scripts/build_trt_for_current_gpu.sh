#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 为当前显卡架构 (如 RTX 4090 sm89 / RTX 5090 sm120 / A100 sm80) 一键编译原生 TensorRT 引擎
# 编译产物自动写入 backend/models/smXX/，重启服务后 entrypoint 自动识别启用加速！
# ==============================================================================

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="${ROOT_DIR}/backend"
MODELS_DIR="${LIP_SYNC_TRT_MODEL_DIR:-${BACKEND_DIR}/models}"

export PYTHONPATH="${BACKEND_DIR}"

SM_TAG="$(python3 - <<'PY'
import torch
if not torch.cuda.is_available():
    raise SystemExit("未检测到可用 CUDA 显卡，无法编译 TensorRT 引擎。")
major, minor = torch.cuda.get_device_capability(0)
print(f"sm{major}{minor}")
PY
)"

OUT_DIR="${MODELS_DIR}/${SM_TAG}"
mkdir -p "${OUT_DIR}"

echo "[TRT-Builder] 检测到当前显卡架构: ${SM_TAG}，输出目录: ${OUT_DIR}"

EXTRA_EXPORT_FLAG=()
if [[ ! -f "${MODELS_DIR}/dinet_v1_from_dlp.onnx" ]]; then
  EXTRA_EXPORT_FLAG=(--export-from-protected)
fi

python3 "${BACKEND_DIR}/libs/tysync/tools/build_lip_sync_trt_engine.py" \
  --protected-model "${MODELS_DIR}/dlp.onnx" \
  --onnx "${MODELS_DIR}/dinet_v1_from_dlp.onnx" \
  --engine "${OUT_DIR}/dinet_v1_from_dlp_fp16.engine" \
  --metadata "${OUT_DIR}/dinet_v1_from_dlp.metadata.npz" \
  "${EXTRA_EXPORT_FLAG[@]}"

if [[ -f "${MODELS_DIR}/dinet_v1_from_dlp.metadata.npz" && ! -f "${OUT_DIR}/dinet_v1_from_dlp.metadata.npz" ]]; then
  cp -f "${MODELS_DIR}/dinet_v1_from_dlp.metadata.npz" "${OUT_DIR}/dinet_v1_from_dlp.metadata.npz"
fi

python3 "${BACKEND_DIR}/libs/tysync/tools/build_gfpgan_trt_engine.py" \
  --onnx "${MODELS_DIR}/GNv1.4.onnx" \
  --engine "${OUT_DIR}/GNv1.4_fp32.engine"

echo "[TRT-Builder] 编译完成！重启容器或 supervisord 后将自动进入 ${SM_TAG}-optimized 极速模式。"
