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

set_kb_platform_defaults() {
  if [[ -z "${KB_PLATFORM:-}" ]]; then
    if [[ -n "${AUTODL_INSTANCE_ID:-}" || -d /root/autodl-tmp ]]; then
      KB_PLATFORM=autodl
    else
      KB_PLATFORM=generic
    fi
  fi
  if [[ "${KB_PLATFORM}" == "autodl" ]]; then
    export KB_PORT="${KB_PORT:-6006}"
  else
    export KB_PORT="${KB_PORT:-8777}"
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

use_kb_venv() {
  local venv_bin
  venv_bin="$(kb_absolute_path "${KB_VENV_DIR:-/opt/venv}/bin")"
  if [[ -d "${venv_bin}" && ":${PATH}:" != *":${venv_bin}:"* ]]; then
    export PATH="${venv_bin}:${PATH}"
  fi
}
