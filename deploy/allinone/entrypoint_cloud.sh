#!/usr/bin/env bash
set -euo pipefail

# Unified cloud-queue entrypoint for:
# 1) Slim Docker deployment (12GB pure-code runtime image + mounted /models:ro & /runtime:rw)
# 2) Serverless GPU Cloud Platform containers (优云智算 port 8777 / AutoDL port 6006 + /root/autodl-tmp)
# 3) Zero-Docker in-place Linux GPU deployment (KB_AI_APP_ROOT=<repo>)

DAEMON_MODE=false
if [[ "${1:-}" == "--daemon" ]]; then
  DAEMON_MODE=true
  shift
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_APP_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
export KB_AI_APP_ROOT="${KB_AI_APP_ROOT:-${DEFAULT_APP_ROOT}}"
source "${SCRIPT_DIR}/runtime_paths.sh"
source "${SCRIPT_DIR}/supervisor_lifecycle.sh"

if [[ ! -f "${KB_AI_APP_ROOT}/.env" && -f "${KB_AI_APP_ROOT}/.env.example" ]]; then
  cp "${KB_AI_APP_ROOT}/.env.example" "${KB_AI_APP_ROOT}/.env"
fi
load_kb_dotenv "${KB_AI_APP_ROOT}/.env"
set_kb_platform_defaults
export KB_BIND_INNER_HOST="${KB_BIND_INNER_HOST:-${KB_BIND_HOST:-0.0.0.0}}"
use_kb_venv

default_runtime_dir=""
if [[ -d /runtime && -w /runtime ]]; then
  default_runtime_dir=/runtime
elif [[ -d "${KB_AI_APP_ROOT}/runtime/data" ]]; then
  default_runtime_dir="${KB_AI_APP_ROOT}/runtime"
fi
set_kb_runtime_paths "${default_runtime_dir}"

export KB_RUN_DIR="$(python3 - <<'PY'
import os
from pathlib import Path

run_dir = Path(os.environ["KB_RUN_DIR"]).resolve()
protected = ("/usr/local", "/var/run", "/etc/fonts", os.environ["KB_AI_APP_ROOT"],
             os.environ["APP_DATA_DIR"], os.environ["KB_LOG_DIR"], Path.home())
if len(run_dir.parts) < 3 or any(run_dir == Path(p).resolve() for p in protected):
    raise SystemExit(f"[entrypoint] KB_RUN_DIR 必须指向专用运行目录: {run_dir}")
run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
run_dir.chmod(0o700)
print(run_dir)
PY
)"
SUPERVISOR_CONF="${KB_RUN_DIR}/kb-supervisord.rendered.conf"
if [[ "${DAEMON_MODE}" == "true" ]]; then
  exec 9>"${KB_RUN_DIR}/kb-supervisord.lock"
  flock -w 60 9
  if [[ -S "${KB_RUN_DIR}/kb-supervisor.sock" ]] \
    && kb_supervisorctl "${KB_RUN_DIR}" pid >/dev/null 2>&1; then
    echo "[entrypoint] KB-AI supervisord is already running."
    exit 0
  fi
fi

# --- 0.1) Unified External Model Directory Mapping (KB_MODELS_ROOT, e.g. /models) ---
if [[ -z "${KB_MODELS_ROOT:-}" ]]; then
  if [[ -d "/models/core" || -f "/models/dlp.onnx" ]]; then
    export KB_MODELS_ROOT="/models"
  elif [[ -n "${KB_MODELS_DIR:-}" || -d "${KB_AI_APP_ROOT}/models" ]]; then
    export KB_MODELS_ROOT="${KB_MODELS_DIR:-models}"
  fi
fi
if [[ -n "${KB_MODELS_ROOT:-}" ]]; then
  export KB_MODELS_ROOT="$(kb_absolute_path "${KB_MODELS_ROOT}")"
fi

link_model_subdir() {
  local src="$1"
  local dst="$2"
  if [[ ! -e "${src}" || "${src}" -ef "${dst}" ]]; then
    return 0
  fi
  mkdir -p "$(dirname "${dst}")"
  if [[ -L "${dst}" ]]; then
    ln -sfn "${src}" "${dst}"
  elif [[ ! -e "${dst}" ]]; then
    ln -s "${src}" "${dst}"
  elif [[ -d "${dst}" && -z "$(ls -A "${dst}" 2>/dev/null || true)" ]]; then
    rmdir "${dst}"
    ln -s "${src}" "${dst}"
  fi
}

if [[ -n "${KB_MODELS_ROOT:-}" && -d "${KB_MODELS_ROOT}" ]]; then
  if [[ -d "${KB_MODELS_ROOT}/core" ]]; then
    link_model_subdir "${KB_MODELS_ROOT}/core" "${KB_AI_APP_ROOT}/backend/models"
  else
    link_model_subdir "${KB_MODELS_ROOT}" "${KB_AI_APP_ROOT}/backend/models"
  fi
  link_model_subdir "${KB_MODELS_ROOT}/indextts2" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/indextts2/checkpoints"
  link_model_subdir "${KB_MODELS_ROOT}/clearvoice" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/cvStudio/checkpoints"
  link_model_subdir "${KB_MODELS_ROOT}/sensevoice" "${KB_AI_APP_ROOT}/backend/libs/models/sensevoice"
  link_model_subdir "${KB_MODELS_ROOT}/fonts" "${KB_AI_APP_ROOT}/backend/libs/assets/font"
  if [[ -d "${KB_MODELS_ROOT}/indextts2_aux" ]]; then
    link_model_subdir "${KB_MODELS_ROOT}/indextts2_aux/JDC/bst.t7" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/indextts2/indextts/utils/maskgct/models/codec/facodec/modules/JDC/bst.t7"
    link_model_subdir "${KB_MODELS_ROOT}/indextts2_aux/ckpt/wav2vec2bert_stats.pt" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/indextts2/indextts/utils/maskgct/models/tts/maskgct/ckpt/wav2vec2bert_stats.pt"
    link_model_subdir "${KB_MODELS_ROOT}/indextts2_aux/tagger_cache/zh_tn_tagger.fst" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_tagger.fst"
    link_model_subdir "${KB_MODELS_ROOT}/indextts2_aux/tagger_cache/zh_tn_verbalizer.fst" "${KB_AI_APP_ROOT}/backend/libs/voicevloning/indextts2/indextts/utils/tagger_cache/zh_tn_verbalizer.fst"
  fi
  if [[ -d "${KB_MODELS_ROOT}/fonts" ]]; then
    mkdir -p /usr/local/share/fonts 2>/dev/null || true
    ln -sfn "${KB_MODELS_ROOT}/fonts" /usr/local/share/fonts/kb-ai 2>/dev/null || true
    if command -v fc-cache >/dev/null 2>&1; then
      fc-cache -f /usr/local/share/fonts/kb-ai >/dev/null 2>&1 || true
    fi
  fi
fi

# --- 0.2) Unified Writable Runtime Directory Mapping (KB_RUNTIME_DIR) ---
if [[ -n "${KB_RUNTIME_DIR:-}" ]]; then
  mkdir -p \
    "${KB_RUNTIME_DIR}/data" \
    "${KB_RUNTIME_DIR}/logs" \
    "${KB_RUNTIME_DIR}/downloads" \
    "${KB_RUNTIME_DIR}/results" \
    "${KB_RUNTIME_DIR}/temp_audio" \
    "${KB_RUNTIME_DIR}/temp_gradio" \
    "${KB_RUNTIME_DIR}/temp_uploads" \
    "${KB_RUNTIME_DIR}/engines"
  export KB_TRT_ENGINE_CACHE_DIR="${KB_TRT_ENGINE_CACHE_DIR:-${KB_RUNTIME_DIR}/engines}"
  for sub in data logs downloads results temp_audio temp_gradio temp_uploads; do
    dst="${KB_AI_APP_ROOT}/backend/${sub}"
    if [[ "${dst}" == "${KB_RUNTIME_DIR}/${sub}" ]]; then
      continue
    fi
    if [[ -L "${dst}" ]]; then
      ln -sfn "${KB_RUNTIME_DIR}/${sub}" "${dst}"
    elif [[ ! -e "${dst}" ]]; then
      ln -s "${KB_RUNTIME_DIR}/${sub}" "${dst}"
    elif [[ -d "${dst}" && -z "$(ls -A "${dst}" 2>/dev/null || true)" ]]; then
      rmdir "${dst}"
      ln -s "${KB_RUNTIME_DIR}/${sub}" "${dst}"
    fi
  done
fi

# --- 0.2b) Auto-discover Desktop Client Installers across Cloud Mirror / Docker / No-Docker ---
has_desktop_binaries() {
  local root="$1"
  [[ -d "${root}" ]] || return 1
  compgen -G "${root}/update/*.exe" >/dev/null 2>&1 \
    || compgen -G "${root}/macos/arm64/*.dmg" >/dev/null 2>&1
}

resolved_desktop_root="${APP_DESKTOP_PUBLIC_ROOT:-}"
if [[ -z "${resolved_desktop_root}" ]]; then
  for candidate_desktop_root in \
    "${KB_RUNTIME_DIR:+${KB_RUNTIME_DIR}/public-downloads/desktop}" \
    "${KB_MODELS_ROOT:+${KB_MODELS_ROOT}/desktop}" \
    "${KB_AI_APP_ROOT}/downloads/desktop" \
    "/opt/kb-desktop-downloads"; do
    [[ -n "${candidate_desktop_root}" ]] || continue
    if has_desktop_binaries "${candidate_desktop_root}"; then
      resolved_desktop_root="${candidate_desktop_root}"
      break
    fi
  done
  if [[ -z "${resolved_desktop_root}" && -n "${KB_RUNTIME_DIR:-}" && -d "${KB_RUNTIME_DIR}/public-downloads/desktop" ]]; then
    resolved_desktop_root="${KB_RUNTIME_DIR}/public-downloads/desktop"
  fi
fi

if [[ -n "${resolved_desktop_root}" && -d "${resolved_desktop_root}" ]]; then
  if [[ -d "${resolved_desktop_root}/update" ]]; then
    link_model_subdir "${resolved_desktop_root}/update" "${KB_AI_APP_ROOT}/backend/desktop-releases"
  fi
  if [[ -d "${resolved_desktop_root}/macos/arm64" ]]; then
    link_model_subdir "${resolved_desktop_root}/macos/arm64" "${KB_AI_APP_ROOT}/backend/desktop-releases-macos-arm64"
  fi
  export APP_DESKTOP_PUBLIC_ROOT="${resolved_desktop_root}"
  export APP_DESKTOP_RELEASE_DIR="${APP_DESKTOP_RELEASE_DIR:-${KB_AI_APP_ROOT}/backend/desktop-releases}"
  export APP_DESKTOP_MACOS_ARM64_RELEASE_DIR="${APP_DESKTOP_MACOS_ARM64_RELEASE_DIR:-${KB_AI_APP_ROOT}/backend/desktop-releases-macos-arm64}"
  export APP_DESKTOP_RELEASE_URL_PREFIX="${APP_DESKTOP_RELEASE_URL_PREFIX:-/downloads/desktop/windows/update}"
  export APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX="${APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX:-/downloads/desktop/macos/arm64}"
fi

export KB_TRT_ENGINE_CACHE_DIR="${KB_TRT_ENGINE_CACHE_DIR:-${APP_DATA_DIR}/engines}"
export TZ="${TZ:-Asia/Shanghai}"
export HF_HOME="$(kb_absolute_path "${HF_HOME:-${APP_DATA_DIR}/hf}")"
export MODELSCOPE_CACHE="${MODELSCOPE_CACHE:-${APP_DATA_DIR}/modelscope}"
export TRANSFORMERS_CACHE="${TRANSFORMERS_CACHE:-${HF_HOME}/transformers}"
export TORCH_HOME="${TORCH_HOME:-${APP_DATA_DIR}/torch}"
export MPLCONFIGDIR="${MPLCONFIGDIR:-${APP_DATA_DIR}/matplotlib}"
export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
export PYTHONPATH="${KB_AI_APP_ROOT}/backend"
DYNAMIC_PY_LD="$(python3 - <<'PY'
import glob, os, site
dirs = []
for sp in site.getsitepackages():
    for pat in ("tensorrt_libs", "nvidia/*/lib", "torch/lib", "torch_tensorrt/lib"):
        dirs.extend(sorted(d for d in glob.glob(os.path.join(sp, pat)) if os.path.isdir(d)))
print(":".join(dict.fromkeys(dirs)))
PY
)"
BASE_SYS_LD="/usr/local/cuda/compat/lib:/usr/local/nvidia/lib:/usr/local/nvidia/lib64:/usr/lib/x86_64-linux-gnu"
export LD_LIBRARY_PATH="${DYNAMIC_PY_LD:+${DYNAMIC_PY_LD}:}${BASE_SYS_LD}${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
if [[ -z "${PUPPETEER_EXECUTABLE_PATH:-}" && -x /usr/local/bin/kb-playwright-chromium ]]; then
  export PUPPETEER_EXECUTABLE_PATH="/usr/local/bin/kb-playwright-chromium"
fi
if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" && -d /opt/kb-playwright ]]; then
  export PLAYWRIGHT_BROWSERS_PATH=/opt/kb-playwright
fi

mkdir -p \
  "${APP_DATA_DIR}" \
  "${KB_LOG_DIR}" \
  "${KB_TRT_ENGINE_CACHE_DIR}" \
  "${HF_HOME}" \
  "${MODELSCOPE_CACHE}" \
  "${TORCH_HOME}" \
  "${MPLCONFIGDIR}" \
  "${KB_AI_APP_ROOT}/backend/downloads" \
  "${KB_AI_APP_ROOT}/backend/temp_audio" \
  "${KB_AI_APP_ROOT}/backend/temp_gradio" \
  "${KB_AI_APP_ROOT}/backend/temp_uploads" \
  "${KB_AI_APP_ROOT}/backend/results" \
  "${KB_RUN_DIR}/kb-supervisord.d"

if [[ -n "${KB_MODELS_ROOT:-}" && -d "${KB_MODELS_ROOT}/content_safety/hf/hub" ]]; then
  offline_hub="${KB_MODELS_ROOT}/content_safety/hf/hub"
  mkdir -p "${HF_HOME}/hub"
  if [[ ! "${offline_hub}" -ef "${HF_HOME}/hub" ]]; then
    for model in "${offline_hub}"/models--*; do
      [[ -d "${model}" ]] || continue
      cached_model="${HF_HOME}/hub/${model##*/}"
      if [[ -d "${cached_model}" && ! -L "${cached_model}" ]]; then
        for snapshot in "${model}"/snapshots/*; do
          [[ -d "${snapshot}" ]] || continue
          cached_snapshot="${cached_model}/snapshots/${snapshot##*/}"
          link_model_subdir "${snapshot}" "${cached_snapshot}"
          if [[ -d "${cached_snapshot}" && ! -L "${cached_snapshot}" ]]; then
            for artifact in "${snapshot}"/*; do
              [[ -f "${artifact}" ]] || continue
              cached_artifact="${cached_snapshot}/${artifact##*/}"
              if [[ ! -s "${cached_artifact}" && ! -d "${cached_artifact}" ]]; then
                ln -sfn "${artifact}" "${cached_artifact}"
              fi
            done
          fi
        done
      else
        link_model_subdir "${model}" "${cached_model}"
      fi
    done
  fi
fi

# 1. Initialize runtime secrets, smart GPU TensorRT/auto-build profile, multi-GPU workers, and SQLite WAL
PYTHONPATH="${SCRIPT_DIR}:${PYTHONPATH}" python3 - <<'PY'
import base64
import json
import os
import secrets
import stat
from pathlib import Path

from run_role import write_runtime_env_file

app_root = Path(os.environ["KB_AI_APP_ROOT"]).resolve()
data_dir = Path(os.environ["APP_DATA_DIR"]).resolve()
log_dir = Path(os.environ["KB_LOG_DIR"]).resolve()
run_dir = Path(os.environ["KB_RUN_DIR"]).resolve()
engine_cache_root = Path(os.environ["KB_TRT_ENGINE_CACHE_DIR"]).resolve()
models_dir = Path(os.environ.get("LIP_SYNC_TRT_MODEL_DIR") or (app_root / "backend" / "models")).resolve()


def write_secret_file(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), stat.S_IRUSR | stat.S_IWUSR)
        stream.truncate()
        stream.write(text)


# --- 1) First-boot APP_ENCRYPTION_KEY & APP_DESKTOP_EVENT_HMAC_KEY persistence ---
key_file = data_dir / ".app_encryption_key"
enc_key = os.environ.get("APP_ENCRYPTION_KEY", "").strip()
if not enc_key:
    if key_file.is_file():
        enc_key = key_file.read_text(encoding="utf-8").strip()
    if not enc_key:
        enc_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
        write_secret_file(key_file, enc_key + "\n")
        print(f"[entrypoint] Generated and persisted new APP_ENCRYPTION_KEY at {key_file}", flush=True)
os.environ["APP_ENCRYPTION_KEY"] = enc_key

hmac_file = data_dir / ".desktop_event_hmac_key"
hmac_key = os.environ.get("APP_DESKTOP_EVENT_HMAC_KEY", "").strip()
if not hmac_key:
    if hmac_file.is_file():
        hmac_key = hmac_file.read_text(encoding="utf-8").strip()
    if not hmac_key:
        hmac_key = secrets.token_hex(32)
        write_secret_file(hmac_file, hmac_key + "\n")
os.environ["APP_DESKTOP_EVENT_HMAC_KEY"] = hmac_key

# Auto-configure desktop update trust & public keys when public desktop installers are mounted
desktop_public_root = os.environ.get("APP_DESKTOP_PUBLIC_ROOT", "").strip()
if desktop_public_root and Path(desktop_public_root).is_dir():
    os.environ.setdefault("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", "true")
    if Path("/etc/ssl/certs/ca-certificates.crt").is_file():
        os.environ.setdefault("APP_DESKTOP_SIGNATURE_CA_FILE", "/etc/ssl/certs/ca-certificates.crt")

keys_json = os.environ.get("APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON", "").strip()
if not keys_json:
    for pub_keys_file in (
        data_dir / ".desktop_update_public_keys.json",
        app_root / "desktop" / "src" / "updatePublicKeys.json",
    ):
        try:
            parsed_keys = json.loads(pub_keys_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(parsed_keys, dict) and parsed_keys:
            keys_json = json.dumps(parsed_keys, ensure_ascii=False, separators=(",", ":"))
            os.environ["APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON"] = keys_json
            break
try:
    configured_keys = json.loads(keys_json) if keys_json else {}
except ValueError:
    configured_keys = {}
if isinstance(configured_keys, dict) and configured_keys and not os.environ.get(
    "APP_DESKTOP_RELEASE_TRUST_MODE", ""
).strip():
    os.environ["APP_DESKTOP_RELEASE_TRUST_MODE"] = "detached_ed25519"

# --- 2) Auth & cookie defaults ---
auth_required = os.environ.get("APP_AUTH_REQUIRED", "true").strip().lower()
os.environ["APP_AUTH_REQUIRED"] = "false" if auth_required in {"0", "false", "no", "off"} else "true"
os.environ.setdefault("APP_AUTH_COOKIE_SECURE", "false")

if os.environ["APP_AUTH_REQUIRED"] == "true":
    admin_user = os.environ.get("APP_ADMIN_USERNAME", "").strip() or "admin"
    admin_pass = os.environ.get("APP_ADMIN_PASSWORD", "").strip()
    cred_file = data_dir / ".initial_admin_credentials"
    if not admin_pass and cred_file.is_file():
        for line in cred_file.read_text(encoding="utf-8").splitlines():
            if line.startswith("APP_ADMIN_PASSWORD="):
                admin_pass = line.split("=", 1)[1].strip()
    if not admin_pass:
        admin_pass = "admin123456"
    os.environ["APP_ADMIN_USERNAME"] = admin_user
    os.environ["APP_ADMIN_PASSWORD"] = admin_pass

# --- 3) Check /dev/shm ---
shm_path = Path("/dev/shm")
if shm_path.exists():
    st = os.statvfs(shm_path)
    shm_gb = (st.f_frsize * st.f_blocks) / (1024 ** 3)
    if shm_gb < 1.9:
        print(
            f"[entrypoint] WARNING: /dev/shm is only {shm_gb:.2f} GiB (< 2 GiB recommended for Chromium & PyTorch).",
            flush=True,
        )
    else:
        print(f"[entrypoint] /dev/shm capacity={shm_gb:.1f} GiB", flush=True)

# --- 4) Detect GPU architecture & resolve prebuilt or background-auto-build TensorRT profile ---
gpu_count = 0
sm_tag = ""
gpu_name = "none"
trt_available = False
trt_ver_tag = "none"

try:
    import torch

    if torch.cuda.is_available():
        gpu_count = torch.cuda.device_count()
        major, minor = torch.cuda.get_device_capability(0)
        sm_tag = f"sm{major}{minor}"
        gpu_name = torch.cuda.get_device_name(0)
except Exception as exc:
    print(f"[entrypoint] GPU probe warning: {exc}", flush=True)

trt_runtime = None
try:
    import tensorrt as trt

    trt_available = True
    trt_ver_tag = "_".join(str(trt.__version__).split(".")[:2])
    trt_runtime = trt.Runtime(trt.Logger(trt.Logger.ERROR))
except Exception:
    trt_available = False


def engine_usable(path: Path | None) -> bool:
    if not path or not path.is_file() or path.stat().st_size < 1024 or trt_runtime is None:
        return False
    try:
        eng = trt_runtime.deserialize_cuda_engine(path.read_bytes())
        return eng is not None
    except Exception:
        return False


auto_build_trt = os.environ.get("KB_AUTO_BUILD_TRT", "true").strip().lower() in {"1", "true", "yes", "on"}
lip_trt_enabled = os.environ.get("LIP_SYNC_TRT_ENABLED", "").strip()
super_trt_enabled = os.environ.get("SUPER_RES_TRT_ENABLED", "").strip()
trt_mode = "portable"

if not lip_trt_enabled and not super_trt_enabled:
    if gpu_count > 0 and sm_tag and trt_available:
        cache_dir = engine_cache_root / f"{sm_tag}-trt{trt_ver_tag}"
        candidates: list[tuple[Path, Path, Path]] = [
            (
                cache_dir / "dinet_v1_from_dlp_fp16.engine",
                cache_dir / "dinet_v1_from_dlp.metadata.npz",
                cache_dir / "GNv1.4_fp32.engine",
            ),
            (
                models_dir / sm_tag / "dinet_v1_from_dlp_fp16.engine",
                (
                    models_dir / sm_tag / "dinet_v1_from_dlp.metadata.npz"
                    if (models_dir / sm_tag / "dinet_v1_from_dlp.metadata.npz").is_file()
                    else models_dir / "dinet_v1_from_dlp.metadata.npz"
                ),
                models_dir / sm_tag / "GNv1.4_fp32.engine",
            ),
        ]
        if sm_tag == "sm86":
            candidates.append(
                (
                    models_dir / "dinet_v1_from_dlp_fp16.engine",
                    models_dir / "dinet_v1_from_dlp.metadata.npz",
                    models_dir / "GNv1.4_fp32.engine",
                )
            )

        matched = None
        for lip_eng, lip_meta, gfp_eng in candidates:
            if lip_meta.is_file() and engine_usable(lip_eng) and engine_usable(gfp_eng):
                matched = (lip_eng, lip_meta, gfp_eng)
                break

        if matched is not None:
            lip_eng, lip_meta, gfp_eng = matched
            trt_mode = f"{sm_tag}-optimized"
            os.environ["LIP_SYNC_TRT_ENABLED"] = "true"
            os.environ["LIP_SYNC_TRT_STRICT"] = "false"
            os.environ["LIP_SYNC_TRT_ENGINE_PATH"] = str(lip_eng)
            os.environ["LIP_SYNC_TRT_METADATA_PATH"] = str(lip_meta)
            os.environ["SUPER_RES_TRT_ENABLED"] = "true"
            os.environ["SUPER_RES_TRT_STRICT"] = "false"
            os.environ["SUPER_RES_TRT_ENGINE_PATH"] = str(gfp_eng)
        elif auto_build_trt:
            # Instant startup on PyTorch/ONNX CUDA while auto_trt_builder compiles into cache_dir!
            cache_dir.mkdir(parents=True, exist_ok=True)
            trt_mode = f"{sm_tag}-auto-building"
            os.environ["LIP_SYNC_TRT_ENABLED"] = "true"
            os.environ["LIP_SYNC_TRT_STRICT"] = "false"
            os.environ["LIP_SYNC_TRT_ENGINE_PATH"] = str(cache_dir / "dinet_v1_from_dlp_fp16.engine")
            os.environ["LIP_SYNC_TRT_METADATA_PATH"] = str(cache_dir / "dinet_v1_from_dlp.metadata.npz")
            os.environ["SUPER_RES_TRT_ENABLED"] = "true"
            os.environ["SUPER_RES_TRT_STRICT"] = "false"
            os.environ["SUPER_RES_TRT_ENGINE_PATH"] = str(cache_dir / "GNv1.4_fp32.engine")
            os.environ.setdefault("SUPER_RES_FALLBACK_PROVIDER", "gpu")
        else:
            trt_mode = "portable"
            os.environ["LIP_SYNC_TRT_ENABLED"] = "false"
            os.environ["LIP_SYNC_TRT_STRICT"] = "false"
            os.environ["SUPER_RES_TRT_ENABLED"] = "false"
            os.environ["SUPER_RES_TRT_STRICT"] = "false"
            os.environ.setdefault("SUPER_RES_FALLBACK_PROVIDER", "gpu")
    else:
        trt_mode = "portable"
        os.environ["LIP_SYNC_TRT_ENABLED"] = "false"
        os.environ["LIP_SYNC_TRT_STRICT"] = "false"
        os.environ["SUPER_RES_TRT_ENABLED"] = "false"
        os.environ["SUPER_RES_TRT_STRICT"] = "false"
        os.environ.setdefault("SUPER_RES_FALLBACK_PROVIDER", "gpu")

print(
    f"[entrypoint] platform={os.environ['KB_PLATFORM']} port={os.environ['KB_PORT']} "
    f"GPU={gpu_name} count={gpu_count} arch={sm_tag or 'n/a'} acceleration_profile={trt_mode}",
    flush=True,
)

# --- 5) GPU workers and queue capacity share the same device/slot count ---
multi_gpu_auto = os.environ.get("KB_MULTI_GPU_AUTO", "true").strip().lower() in {"1", "true", "yes", "on"}
device_count = max(gpu_count, 1) if multi_gpu_auto else 1
slots_per_gpu = max(int(os.environ.get("APP_GPU_SLOTS_PER_DEVICE") or "2"), 1)
os.environ["APP_GPU_SLOTS_PER_DEVICE"] = str(slots_per_gpu)
if not os.environ.get("APP_TASK_QUEUE_CAPACITY_GPU"):
    os.environ["APP_TASK_QUEUE_CAPACITY_GPU"] = str(device_count * slots_per_gpu)
worker_configs = []
for gpu_idx in range(device_count):
    for slot_idx in range(1, slots_per_gpu + 1):
        prog = f"worker-gpu-{gpu_idx}-{slot_idx}"
        worker_configs.append(
            f"""[program:{prog}]
command=python3 "{app_root}/deploy/allinone/run_role.py" --role worker-gpu --gpu-index {gpu_idx} --worker-slot {slot_idx}
priority=30
autostart=true
autorestart=unexpected
exitcodes=0,78
startsecs=8
startretries=5
stopsignal=TERM
stopwaitsecs=120
stopasgroup=true
killasgroup=true
redirect_stderr=true
stdout_logfile={log_dir}/role-{prog}.log
stdout_logfile_maxbytes=20MB
stdout_logfile_backups=3
"""
        )
(run_dir / "kb-supervisord.d" / "gpu-workers.conf").write_text(
    "\n".join(worker_configs), encoding="utf-8"
)
print(f"[entrypoint] GPU workers: {device_count} device(s), {slots_per_gpu} slot(s) per device", flush=True)

# --- 6) Single-process SQLite schema migration + WAL + quick_check BEFORE workers start ---
from app.core.local_db import get_connection, init_local_db
from app.services.auth_service import get_auth_service

init_local_db()
with get_connection() as conn:
    journal_mode = conn.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    quick_check = conn.execute("PRAGMA quick_check").fetchone()[0]
    if str(quick_check).lower() != "ok":
        raise RuntimeError(f"SQLite quick_check failed: {quick_check}")
    print(f"[entrypoint] SQLite ready path={os.environ['APP_DB_PATH']} journal={journal_mode} quick_check={quick_check}", flush=True)

get_auth_service().ensure_bootstrap_admin()
try:
    from app.services.release_service import (
        ensure_bundled_desktop_releases_registered,
        ensure_legacy_changelog_imported,
    )

    ensure_legacy_changelog_imported()
    registered_desktop = ensure_bundled_desktop_releases_registered()
    if registered_desktop:
        print(f"[entrypoint] Auto-registered {registered_desktop} bundled desktop client package(s)", flush=True)
except Exception as exc:
    print(f"[entrypoint] Desktop release bootstrap warning: {exc}", flush=True)

# --- 7) Render dynamic Supervisor config & write resolved runtime env file (0600) ---
template_conf = (app_root / "deploy" / "allinone" / "supervisord.kb-ai.conf").read_text(encoding="utf-8")
rendered_conf = (
    template_conf
    .replace("__KB_AI_APP_ROOT__", str(app_root))
    .replace("__KB_LOG_DIR__", str(log_dir))
    .replace("__KB_RUN_DIR__", str(run_dir))
)
(run_dir / "kb-supervisord.rendered.conf").write_text(rendered_conf, encoding="utf-8")

persisted_keys = [
    "KB_AI_APP_ROOT",
    "KB_PLATFORM",
    "KB_PORT",
    "KB_BIND_INNER_HOST",
    "KB_LOG_DIR",
    "KB_MODELS_ROOT",
    "KB_RUNTIME_DIR",
    "KB_RUN_DIR",
    "KB_TRT_ENGINE_CACHE_DIR",
    "KB_AUTO_BUILD_TRT",
    "TZ",
    "APP_DATA_DIR",
    "APP_DB_PATH",
    "APP_ENCRYPTION_KEY",
    "APP_AUTH_REQUIRED",
    "APP_AUTH_COOKIE_SECURE",
    "APP_ENABLE_AUTO_PUBLISH",
    "APP_ADMIN_USERNAME",
    "APP_ADMIN_PASSWORD",
    "APP_DESKTOP_PUBLIC_ROOT",
    "APP_DESKTOP_RELEASE_DIR",
    "APP_DESKTOP_MACOS_ARM64_RELEASE_DIR",
    "APP_DESKTOP_RELEASE_URL_PREFIX",
    "APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX",
    "APP_DESKTOP_RELEASE_TRUST_MODE",
    "APP_DESKTOP_REQUIRE_CODE_SIGNATURE",
    "APP_DESKTOP_SIGNATURE_CA_FILE",
    "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON",
    "APP_DESKTOP_EVENT_HMAC_KEY",
    "APP_GPU_SLOT_MODE",
    "APP_GPU_SLOTS_PER_DEVICE",
    "APP_TASK_QUEUE_CAPACITY_GPU",
    "LIP_SYNC_CUDNN_ENABLED",
    "LIP_SYNC_TRT_ENABLED",
    "LIP_SYNC_TRT_STRICT",
    "LIP_SYNC_TRT_MODEL_DIR",
    "LIP_SYNC_TRT_ENGINE_PATH",
    "LIP_SYNC_TRT_METADATA_PATH",
    "SUPER_RES_TRT_ENABLED",
    "SUPER_RES_TRT_STRICT",
    "SUPER_RES_TRT_MODEL_DIR",
    "SUPER_RES_TRT_ENGINE_PATH",
    "SUPER_RES_FALLBACK_PROVIDER",
    "HF_HOME",
    "MODELSCOPE_CACHE",
    "TRANSFORMERS_CACHE",
    "TORCH_HOME",
    "MPLCONFIGDIR",
    "HF_ENDPOINT",
    "LD_LIBRARY_PATH",
    "PLAYWRIGHT_BROWSERS_PATH",
    "PUPPETEER_EXECUTABLE_PATH",
    "PUPPETEER_SKIP_DOWNLOAD",
]
defaults = {
    "APP_GPU_SLOT_MODE": "sqlite",
    "LIP_SYNC_CUDNN_ENABLED": "false",
    "LIP_SYNC_TRT_MODEL_DIR": str(models_dir),
    "SUPER_RES_TRT_MODEL_DIR": str(models_dir),
    "PUPPETEER_SKIP_DOWNLOAD": "true",
}
for k, v in defaults.items():
    os.environ.setdefault(k, v)

write_runtime_env_file(data_dir, os.environ, persisted_keys)
PY

if [[ "${DAEMON_MODE}" == "true" ]]; then
  echo "[entrypoint] Starting KB-AI in background daemon mode on port ${KB_PORT}..."
  nohup setsid supervisord -c "${SUPERVISOR_CONF}" -n </dev/null >"${KB_LOG_DIR}/supervisord-daemon.out" 2>&1 9>&- &
  daemon_pid=$!
  deadline=$((SECONDS + 15))
  while kill -0 "${daemon_pid}" 2>/dev/null && (( SECONDS < deadline )); do
    if [[ -S "${KB_RUN_DIR}/kb-supervisor.sock" ]] \
      && kb_supervisorctl "${KB_RUN_DIR}" pid >/dev/null 2>&1; then
      exit 0
    fi
    sleep 0.5
  done
  echo "[entrypoint] Supervisor 未就绪，请检查 ${KB_LOG_DIR}/supervisord-daemon.out。" >&2
  exit 1
fi

echo "[entrypoint] Starting KB-AI on port ${KB_PORT}..."
if command -v dumb-init >/dev/null 2>&1; then
  exec dumb-init -- supervisord -n -c "${SUPERVISOR_CONF}" "$@"
else
  exec supervisord -n -c "${SUPERVISOR_CONF}" "$@"
fi
