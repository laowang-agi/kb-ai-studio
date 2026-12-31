#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# KB 全自动智能口播系统 — 统一一键启动与管理脚本 (start_server.sh)
# 支持：
#   1) 标准 Docker 单容器 9 进程并发模式 (推荐独立 GPU 服务器 / 云主机)
#   2) 无 Docker 原地 9 进程并发模式 (自动回退，适配无特权租卡容器实例)
#
# 用法：
#   ./start_server.sh              # 自动拉齐缺失模型/现成镜像，选择 Docker 或原地模式后台启动
#   ./start_server.sh pull-models  # 单独自动测速拉取/断点续传离线模型与桌面安装包
#   ./start_server.sh build        # 本地从源码构建精简运行镜像并启动
#   ./start_server.sh inplace      # 强制无 Docker 原地启动
#   ./start_server.sh check        # 运行宿主机/模型环境自检向导
#   ./start_server.sh status       # 查看 9 个内部服务进程状态与聚合健康度
#   ./start_server.sh logs         # 实时查看内部角色日志
#   ./start_server.sh stop         # 优雅停止服务
#   ./start_server.sh restart      # 重启服务
# ==============================================================================

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${ROOT_DIR}"
export KB_AI_APP_ROOT="${ROOT_DIR}"
source "${ROOT_DIR}/deploy/allinone/runtime_paths.sh"
source "${ROOT_DIR}/deploy/allinone/supervisor_lifecycle.sh"

COMPOSE_FILE="docker-compose.quickstart.yml"
ACTION=""
FORCE_INPLACE=false

usage() {
  echo "用法: $0 {up|pull-models|build|inplace|install-docker|check|status|logs|stop|restart} [--inplace]" >&2
}

for arg in "$@"; do
  if [[ "${arg}" == --inplace ]]; then
    FORCE_INPLACE=true
  elif [[ -z "${ACTION}" ]]; then
    ACTION="${arg}"
  else
    usage
    exit 1
  fi
done
ACTION="${ACTION:-up}"

if [[ -f .env ]]; then
  load_kb_dotenv .env
else
  load_kb_dotenv .env.example
fi
set_kb_platform_defaults
if [[ "${KB_PLATFORM}" == autodl ]]; then
  default_runtime_host_dir=/root/autodl-tmp/kb-ai
else
  default_runtime_host_dir=./runtime
fi
export KB_RUNTIME_HOST_DIR="${KB_RUNTIME_HOST_DIR:-${default_runtime_host_dir}}"

DOCKER_PREFIX=()

resolve_docker_prefix() {
  DOCKER_PREFIX=()
  command -v docker >/dev/null 2>&1 || return 1
  if docker info >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    DOCKER_PREFIX=(docker)
    return 0
  fi
  if (( EUID != 0 )) && command -v sudo >/dev/null 2>&1 \
    && sudo -n docker info >/dev/null 2>&1 && sudo -n docker compose version >/dev/null 2>&1; then
    DOCKER_PREFIX=(sudo -E env HOME=/root docker)
    return 0
  fi
  return 1
}

has_usable_docker() {
  [[ "${FORCE_INPLACE}" == false ]] && resolve_docker_prefix
}

docker_cli() {
  if (( ${#DOCKER_PREFIX[@]} == 0 )); then
    resolve_docker_prefix || DOCKER_PREFIX=(docker)
  fi
  "${DOCKER_PREFIX[@]}" "$@"
}

compose() {
  docker_cli compose -f "${COMPOSE_FILE}" "$@"
}

docker_service_running() {
  has_usable_docker && [[ -n "$(compose ps --status running -q 2>/dev/null)" ]]
}

ensure_env_and_model_dirs() {
  if [[ ! -f .env && -f .env.example ]]; then
    cp .env.example .env
    echo "[KB-AI] 已从 .env.example 初始化 .env 配置文件。"
  fi
  local models_dir="$1"
  if [[ ! -d "${models_dir}" ]]; then
    mkdir -p "${models_dir}/"{core,indextts2,clearvoice,sensevoice}
  fi
}

set_inplace_paths() {
  local runtime_dir="${ROOT_DIR}/runtime" data_root=""
  if [[ ! -f "${runtime_dir}/data/.runtime.env" && -f /runtime/data/.runtime.env ]]; then
    runtime_dir=/runtime
  elif data_root="$(kb_resolve_small_sysdisk_data_root "${ROOT_DIR}")"; then
    echo "[KB-AI] 检测到系统盘剩余空间较小，自动将运行目录与重型环境分流至大容量数据盘: ${data_root}"
    runtime_dir="${data_root}/runtime"
    if [[ -z "${KB_MODELS_ROOT:-}" && -z "${KB_MODELS_DIR:-}" && ! -d "${ROOT_DIR}/models/core" && ! -d /models/core ]]; then
      export KB_MODELS_ROOT="${data_root}/models"
    fi
    if [[ -z "${KB_VENV_DIR:-}" && ! -x /opt/venv/bin/python ]]; then
      export KB_VENV_DIR="${data_root}/venv"
    fi
    if [[ -z "${PLAYWRIGHT_BROWSERS_PATH:-}" && ! -d /opt/kb-playwright ]]; then
      export PLAYWRIGHT_BROWSERS_PATH="${data_root}/playwright"
    fi
  fi
  set_kb_runtime_paths "${runtime_dir}"
  export KB_MODELS_ROOT="$(kb_absolute_path "${KB_MODELS_ROOT:-${KB_MODELS_DIR:-models}}")"
  use_kb_venv
}

run_preflight() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "[KB-AI] 环境自检需要 Python 3，请先安装 python3。" >&2
    return 1
  fi
  python3 "${ROOT_DIR}/scripts/preflight_check.py" "$@"
}

ensure_models_ready() {
  local models_dir="$1"
  local auto_dl
  auto_dl="$(printf '%s' "${KB_AUTO_DOWNLOAD_MODELS:-true}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')"
  if python3 "${ROOT_DIR}/scripts/download_models.py" --target-dir "${models_dir}" --check-only >/dev/null 2>&1; then
    return 0
  fi
  case "${auto_dl}" in
    0|false|no|off)
      return 0
      ;;
  esac
  echo "[KB-AI] 检测到 ${models_dir} 尚未配齐核心模型，正在自动测速从国内外免费百兆源（魔搭 ModelScope / Hugging Face）拉取..."
  python3 "${ROOT_DIR}/scripts/download_models.py" --target-dir "${models_dir}"
}

try_pull_default_prebuilt_image() {
  local local_tag="$1"
  local ghcr_official="${KB_PREBUILT_GHCR_IMAGE:-ghcr.io/laowang-agi/kb-ai-studio:latest}"
  local ghcr_cn="${KB_PREBUILT_GHCR_CN_IMAGE:-ghcr.m.daocloud.io/laowang-agi/kb-ai-studio:latest}"
  local t_cn t_off ordered=()

  t_cn="$(curl -sS -o /dev/null -w '%{time_total}' --connect-timeout 3 --max-time 4 https://ghcr.m.daocloud.io/v2/ 2>/dev/null || echo 99)"
  t_off="$(curl -sS -o /dev/null -w '%{time_total}' --connect-timeout 3 --max-time 4 https://ghcr.io/v2/ 2>/dev/null || echo 99)"

  if awk "BEGIN {exit !(${t_cn} <= ${t_off})}" 2>/dev/null; then
    ordered=("${ghcr_cn}" "${ghcr_official}")
  else
    ordered=("${ghcr_official}" "${ghcr_cn}")
  fi

  local candidate
  for candidate in "${ordered[@]}"; do
    echo "[KB-AI] 正在尝试拉取现成预编译运行镜像 ${candidate}（免本地编译）..."
    if docker_cli pull "${candidate}"; then
      docker_cli tag "${candidate}" "${local_tag}"
      echo "[KB-AI] 预编译运行镜像拉取就绪 -> ${local_tag}"
      return 0
    fi
  done
  return 1
}

wait_for_api_and_show_summary() {
  local mode="$1" bind_host="$2" data_dir="$3" health_host public_host host_ips
  case "${bind_host}" in
    0.0.0.0|::)
      health_host=127.0.0.1
      [[ "${bind_host}" != :: ]] || health_host='[::1]'
      host_ips="$(hostname -I 2>/dev/null || true)"
      read -r public_host _ <<< "${host_ips}"
      public_host="${public_host:-${health_host}}"
      ;;
    *)
      health_host="${bind_host}"
      public_host="${bind_host}"
      ;;
  esac
  case "${health_host}" in *:*) [[ "${health_host}" == \[*\] ]] || health_host="[${health_host}]" ;; esac
  case "${public_host}" in *:*) [[ "${public_host}" == \[*\] ]] || public_host="[${public_host}]" ;; esac

  local deadline=$((SECONDS + 180))
  until curl --noproxy '*' -fsS --max-time 2 "http://${health_host}:${KB_PORT}/health" >/dev/null 2>&1; do
    if (( SECONDS >= deadline )); then
      echo "[KB-AI] API 在 180 秒内未就绪，请运行 ./start_server.sh status 或 logs 排查。" >&2
      return 1
    fi
    sleep 1
  done

  printf '\n%s\n' "=================================================================="
  printf '  KB 全自动智能口播系统已就绪（%s · 平台: %s）\n' "${mode}" "${KB_PLATFORM:-generic}"
  printf '  网页工作台   http://%s:%s\n' "${public_host}" "${KB_PORT}"
  local xgc_id=""
  if [[ "${KB_PLATFORM:-}" == "xiangongyun" ]] && xgc_id="$(kb_detect_xgc_instance_id 2>/dev/null || true)" && [[ -n "${xgc_id}" ]]; then
    printf '  仙宫云直连   https://%s-%s.container.x-gpu.com\n' "${xgc_id}" "${KB_PORT}"
  elif [[ "${KB_PLATFORM:-}" == "onethingai" ]]; then
    printf '  公网网页访问 请在 OneThingAI 控制台实例右侧「公网访问」绑定 HTTP 端口 %s\n' "${KB_PORT}"
  fi
  case "$(printf '%s' "${APP_AUTH_REQUIRED:-true}" | tr '[:upper:]' '[:lower:]' | tr -d '[:space:]')" in
    0|false|no|off)
      echo "  当前为免登录模式。公网部署请设置 APP_AUTH_REQUIRED=true 后重新启动。"
      ;;
    *)
      printf '  默认管理员账号   %s\n' "${APP_ADMIN_USERNAME:-admin}"
      printf '  默认初始密码     %s（登录后可在网页右上角点击「改密」自行修改）\n' "${APP_ADMIN_PASSWORD:-admin123456}"
      ;;
  esac
  echo "  查看状态   ./start_server.sh status"
  echo "  查看日志   ./start_server.sh logs"
  echo "  重启服务   ./start_server.sh restart"
  echo "  停止服务   ./start_server.sh stop"
  echo "=================================================================="
}

show_docker_summary() {
  wait_for_api_and_show_summary "Docker" "${KB_BIND_HOST:-0.0.0.0}" "$(kb_absolute_path "${KB_RUNTIME_HOST_DIR}")/data"
}

start_docker_mode() {
  local force_build="${1:-false}"
  export KB_MODELS_DIR="${KB_MODELS_DIR:-./models}"
  ensure_env_and_model_dirs "${KB_MODELS_DIR}"
  mkdir -p "${KB_RUNTIME_HOST_DIR}"
  ensure_models_ready "${KB_MODELS_DIR}"
  run_preflight --mode host
  local image_name="${KB_ALLINONE_IMAGE:-kb-ai/runtime-slim:latest}"

  if ! curl -sSI --connect-timeout 3 https://registry-1.docker.io/v2/ >/dev/null 2>&1; then
    export KB_UBUNTU_BASE_IMAGE="${KB_UBUNTU_BASE_IMAGE:-docker.m.daocloud.io/library/ubuntu:24.04}"
    export KB_NODE_BASE_IMAGE="${KB_NODE_BASE_IMAGE:-docker.m.daocloud.io/library/node:24-bookworm-slim}"
  fi

  local should_pull="${KB_PULL_IMAGE:-auto}"

  if [[ "${force_build}" == "true" ]]; then
    echo "[KB-AI] 正在构建并启动镜像 ${image_name}..."
    DOCKER_BUILDKIT=1 COMPOSE_DOCKER_CLI_BUILD=1 compose up -d --build
  elif docker_cli image inspect "${image_name}" >/dev/null 2>&1; then
    compose up -d --no-build
  elif [[ "${should_pull}" != "false" && "${should_pull}" != "0" && "${image_name}" != "kb-ai/runtime-slim:latest" && "${image_name}" == *"/"* ]] \
    && { echo "[KB-AI] 正在从远程镜像仓库拉取现成运行镜像 ${image_name}..."; compose pull; }; then
    compose up -d --no-build
  elif [[ "${should_pull}" != "false" && "${should_pull}" != "0" && "${image_name}" == "kb-ai/runtime-slim:latest" ]] \
    && try_pull_default_prebuilt_image "${image_name}"; then
    compose up -d --no-build
  else
    echo "[KB-AI] 未能拉取现成预编译镜像，回退为从本地源码构建并启动 ${image_name}..."
    DOCKER_BUILDKIT=1 COMPOSE_DOCKER_CLI_BUILD=1 compose up -d --build
  fi
  show_docker_summary
}

start_inplace_mode() {
  set_inplace_paths
  ensure_env_and_model_dirs "${KB_MODELS_ROOT}"
  ensure_models_ready "${KB_MODELS_ROOT}"
  run_preflight --mode inplace --before-bootstrap
  bash "${ROOT_DIR}/scripts/bootstrap_inplace_linux.sh"
  use_kb_venv
  run_preflight --mode inplace
  bash "${ROOT_DIR}/deploy/allinone/entrypoint_cloud.sh" --daemon
  wait_for_api_and_show_summary "无 Docker 原地运行" "${KB_BIND_INNER_HOST:-${KB_BIND_HOST:-0.0.0.0}}" "${APP_DATA_DIR}"
}

case "${ACTION}" in
  pull-models|download-models)
    target_models="${KB_MODELS_DIR:-./models}"
    ensure_env_and_model_dirs "${target_models}"
    python3 "${ROOT_DIR}/scripts/download_models.py" --target-dir "${target_models}"
    ;;
  check)
    if has_usable_docker; then
      run_preflight --mode host
    else
      set_inplace_paths
      if [[ ! -f "${KB_VENV_DIR:-/opt/venv}/.kb_ai_bootstrapped_v1" ]]; then
        echo "[KB-AI] 尚未执行首次环境安装，当前先校验显卡驱动、磁盘与离线模型完整性（运行 ./start_server.sh 将自动安装 Python / CUDA / FFmpeg）。"
        run_preflight --mode inplace --before-bootstrap
      else
        run_preflight --mode inplace
      fi
    fi
    ;;
  up|start)
    if has_usable_docker; then
      start_docker_mode
    else
      echo "[KB-AI] 启用无 Docker 原地运行模式。"
      start_inplace_mode
    fi
    ;;
  build)
    if ! has_usable_docker; then
      echo "[KB-AI] 当前尚未安装或启动 Docker，请先运行 ./start_server.sh install-docker 一键安装 Docker 与显卡容器运行时。" >&2
      exit 1
    fi
    start_docker_mode true
    ;;
  install-docker)
    bash "${ROOT_DIR}/scripts/install_docker_nvidia_linux.sh"
    ;;
  inplace)
    start_inplace_mode
    ;;
  status)
    if docker_service_running; then
      compose exec -T kb-ai-allinone bash -c '
        supervisorctl -s "unix://${KB_RUN_DIR:-${KB_RUNTIME_DIR:-/app/runtime}/run}/kb-supervisor.sock" status
      ' || [[ $? -eq 3 ]]
      compose exec -T kb-ai-allinone python3 /app/scripts/healthcheck_allinone.py
    else
      set_inplace_paths
      kb_supervisorctl "${KB_RUN_DIR}" status || [[ $? -eq 3 ]]
      python3 "${ROOT_DIR}/scripts/healthcheck_allinone.py"
    fi
    ;;
  logs)
    if docker_service_running; then
      compose exec -T kb-ai-allinone bash -c 'dir="${KB_LOG_DIR:-${KB_RUNTIME_DIR:-/runtime}/logs}"; tail -n 50 -f "${dir}/supervisord.log" "${dir}"/role-*.log'
    else
      set_inplace_paths
      tail -n 50 -f "${KB_LOG_DIR}/supervisord.log" "${KB_LOG_DIR}"/role-*.log
    fi
    ;;
  stop|down)
    if has_usable_docker && [[ -n "$(compose ps -a -q 2>/dev/null)" ]]; then
      compose down --timeout 60
    fi
    set_inplace_paths
    kb_stop_inplace_supervisor
    ;;
  restart)
    if docker_service_running; then
      compose up -d --no-build --force-recreate
      show_docker_summary
    else
      set_inplace_paths
      kb_stop_inplace_supervisor
      start_inplace_mode
    fi
    ;;
  *)
    usage
    exit 1
    ;;
esac
