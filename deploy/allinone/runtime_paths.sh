#!/usr/bin/env bash

load_kb_dotenv() {
  local file="$1" line key value
  [[ -f "${file}" ]] || return 0
  while IFS= read -r line || [[ -n "${line}" ]]; do
    line="${line#"${line%%[![:space:]]*}"}"
    [[ "${line}" == *=* ]] || continue
    key="${line%%=*}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "${key}" =~ ^[a-zA-Z_][a-zA-Z0-9_]*$ ]] || continue
    [[ -z "${!key+x}" ]] || continue
    value="${line#*=}"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    case "${value}" in
      \"*\") value="${value:1:${#value}-2}" ;;
      \'*\') value="${value:1:${#value}-2}" ;;
    esac
    export "${key}=${value}"
  done < "${file}"
}

kb_detect_xgc_instance_id() {
  if [[ -n "${XGC_INSTANCE_ID:-}" ]]; then
    printf '%s\n' "${XGC_INSTANCE_ID}"
    return 0
  fi
  if [[ -r /proc/1/environ ]]; then
    local val
    val="$(tr '\0' '\n' </proc/1/environ 2>/dev/null | sed -n 's/^XGC_INSTANCE_ID=//p' | head -n 1 || true)"
    if [[ -n "${val}" ]]; then
      printf '%s\n' "${val}"
      return 0
    fi
  fi
  return 1
}

kb_dir_avail_gib() {
  local target="$1"
  [[ -e "${target}" ]] || target="$(dirname "${target}")"
  df -Pk "${target}" 2>/dev/null | awk 'NR==2 {printf "%d", int($4 / 1048576)}'
}

kb_same_filesystem() {
  local a="$1" b="$2" dev_a dev_b
  [[ -e "${a}" && -e "${b}" ]] || return 1
  dev_a="$(df -P "${a}" 2>/dev/null | awk 'NR==2 {print $1}')"
  dev_b="$(df -P "${b}" 2>/dev/null | awk 'NR==2 {print $1}')"
  [[ -n "${dev_a}" && "${dev_a}" == "${dev_b}" ]]
}

kb_resolve_small_sysdisk_data_root() {
  local app_root="${1:-${KB_AI_APP_ROOT:-.}}" app_free cand cand_free
  app_free="$(kb_dir_avail_gib "${app_root}" || echo 999)"
  if [[ -n "${app_free}" ]] && (( app_free >= 42 )); then
    return 1
  fi
  for cand in /root/onethingai-tmp /root/autodl-tmp; do
    if [[ -d "${cand}" && -w "${cand}" ]] && ! kb_same_filesystem "${app_root}" "${cand}"; then
      cand_free="$(kb_dir_avail_gib "${cand}" || echo 0)"
      if [[ -n "${cand_free}" ]] && (( cand_free >= 45 )); then
        printf '%s\n' "${cand}/kb-ai"
        return 0
      fi
    fi
  done
  return 1
}

set_kb_platform_defaults() {
  if [[ -z "${KB_PLATFORM:-}" ]]; then
    if [[ -n "${AUTODL_INSTANCE_ID:-}" || -d /root/autodl-tmp ]]; then
      KB_PLATFORM=autodl
    elif [[ -n "${XGC_INSTANCE_ID:-}" || -d /.xgcos || -x /usr/bin/xgc-container-agent-v3 ]] || kb_detect_xgc_instance_id >/dev/null 2>&1; then
      KB_PLATFORM=xiangongyun
    elif [[ -n "${ONETHINGAI_INSTANCE_ID:-}" || -n "${XY_INSTANCE_ID:-}" || -d /.onething || -d /root/onethingai-tmp ]]; then
      KB_PLATFORM=onethingai
    elif [[ -d /start.d && ! -d /scripts/start.d ]]; then
      KB_PLATFORM=compshare
    else
      KB_PLATFORM=generic
    fi
  fi
  if [[ "${KB_PLATFORM}" == "autodl" ]]; then
    export KB_PORT="${KB_PORT:-6006}"
  else
    export KB_PORT="${KB_PORT:-8777}"
  fi
  if [[ "${KB_PLATFORM}" != "windows-local" ]]; then
    export APP_ENABLE_AUTO_PUBLISH="${APP_ENABLE_AUTO_PUBLISH:-false}"
  fi
  export KB_PLATFORM
}

kb_absolute_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    ./*) printf '%s/%s\n' "${KB_AI_APP_ROOT}" "${1#./}" ;;
    *) printf '%s/%s\n' "${KB_AI_APP_ROOT}" "$1" ;;
  esac
}

set_kb_runtime_paths() {
  local default_runtime_dir="${1:-}"
  if [[ "${KB_PLATFORM}" == "autodl" ]]; then
    default_runtime_dir=/root/autodl-tmp/kb-ai
  elif [[ "${KB_PLATFORM}" == "onethingai" && -z "${default_runtime_dir}" && -d /root/onethingai-tmp ]] \
    && ! kb_same_filesystem "${KB_AI_APP_ROOT:-/}" /root/onethingai-tmp; then
    default_runtime_dir=/root/onethingai-tmp/kb-ai/runtime
  fi
  if [[ -n "${KB_RUNTIME_DIR:-${default_runtime_dir}}" ]]; then
    export KB_RUNTIME_DIR="$(kb_absolute_path "${KB_RUNTIME_DIR:-${default_runtime_dir}}")"
  fi
  export KB_RUN_DIR="$(kb_absolute_path "${KB_RUN_DIR:-${KB_RUNTIME_DIR:-${KB_AI_APP_ROOT}/runtime}/run}")"
  local default_data_dir="${KB_AI_APP_ROOT}/backend/data"
  if [[ -n "${KB_RUNTIME_DIR:-}" ]]; then
    default_data_dir="${KB_RUNTIME_DIR}/data"
  fi
  export APP_DATA_DIR="$(kb_absolute_path "${APP_DATA_DIR:-${default_data_dir}}")"
  export APP_DB_PATH="$(kb_absolute_path "${APP_DB_PATH:-${APP_DATA_DIR}/app.db}")"
  export KB_LOG_DIR="$(kb_absolute_path "${KB_LOG_DIR:-${KB_RUNTIME_DIR:-${KB_AI_APP_ROOT}/backend}/logs}")"
}

kb_install_cloud_platform_hooks() {
  local app_root="$1" venv_dir="$2" playwright_dir="$3" force_packaging="${4:-false}"
  local launcher_body
  launcher_body="$(
    echo '#!/usr/bin/env bash'
    echo 'set -euo pipefail'
    printf 'export KB_AI_APP_ROOT=%q\n' "${app_root}"
    printf 'export KB_VENV_DIR=%q\n' "${venv_dir}"
    printf 'export PLAYWRIGHT_BROWSERS_PATH=%q\n' "${playwright_dir}"
    printf 'exec %q\n' "${app_root}/deploy/allinone/start_d_kb_ai.sh"
  )"

  # 1) 优云智算 (CompShare) & 通用云镜像统一启动入口 (/start.d/kb-ai.sh)
  if [[ "${force_packaging}" == "true" || -d /start.d || "${KB_PLATFORM:-}" == "onethingai" ]]; then
    mkdir -p /start.d
    printf '%s\n' "${launcher_body}" >/start.d/kb-ai.sh
    chmod 0755 /start.d/kb-ai.sh
  fi

  # 2) 仙宫云 (Xiangongyun) 容器开机自启钩子 (/scripts/start.d/kb-ai.sh) 与仙宫云OS一键网页图标
  if [[ -d /scripts/start.d ]]; then
    printf '%s\n' "${launcher_body}" >/scripts/start.d/kb-ai.sh
    chmod 0755 /scripts/start.d/kb-ai.sh
  fi
  if [[ -d /.xgcos/desktop ]]; then
    mkdir -p /.xgcos/desktop/kb-ai.app
    if [[ -f "${app_root}/frontend-b/public/kb-logo.png" ]]; then
      cp -f "${app_root}/frontend-b/public/kb-logo.png" /.xgcos/desktop/kb-ai.app/web.png
    fi
    cat >/.xgcos/desktop/kb-ai.app/info.yaml <<YAML
name: KB口播工作台
title: KB口播工作台
icon: web.png
type: browser
props:
  port: ${KB_PORT:-8777}
YAML
    chmod -R a+rX /.xgcos/desktop/kb-ai.app 2>/dev/null || true
  fi

  # 3) OneThingAI 系统 Supervisor 开机自启配置 (/etc/supervisor/conf.d/kb-ai-autostart.conf)
  if [[ -d /etc/supervisor/conf.d && ( "${KB_PLATFORM:-}" == "onethingai" || ( "${force_packaging}" == "true" && ! -d /scripts/start.d ) ) ]]; then
    mkdir -p /var/log
    cat >/etc/supervisor/conf.d/kb-ai-autostart.conf <<SUPCONF
[program:kb-ai-autostart]
command=/start.d/kb-ai.sh
directory=${app_root}
user=root
autostart=true
autorestart=false
startsecs=0
exitcodes=0
redirect_stderr=true
stdout_logfile=/var/log/kb-ai-autostart.log
SUPCONF
    chmod 0644 /etc/supervisor/conf.d/kb-ai-autostart.conf
  fi
}

use_kb_venv() {
  local venv_bin
  venv_bin="$(kb_absolute_path "${KB_VENV_DIR:-/opt/venv}/bin")"
  if [[ -d "${venv_bin}" && ":${PATH}:" != *":${venv_bin}:"* ]]; then
    export PATH="${venv_bin}:${PATH}"
  fi
}
