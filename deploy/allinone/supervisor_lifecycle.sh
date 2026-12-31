#!/usr/bin/env bash

kb_supervisorctl() {
  local run_dir="$1"
  shift
  if command -v timeout >/dev/null 2>&1; then
    timeout 5 supervisorctl -s "unix://${run_dir}/kb-supervisor.sock" "$@"
  else
    supervisorctl -s "unix://${run_dir}/kb-supervisor.sock" "$@"
  fi
}

kb_supervisor_pid_alive() {
  local pid="$1" state record
  [[ "${1:-}" =~ ^[1-9][0-9]*$ ]] || return 1
  if [[ -r "/proc/${pid}/stat" ]] && read -r record < "/proc/${pid}/stat"; then
    state="${record##*) }"
  else
    kill -0 "${pid}" 2>/dev/null || return 1
    state="$(ps -p "${pid}" -o stat= 2>/dev/null || true)"
  fi
  [[ "${state}" != Z* && "${state}" != X* ]]
}

kb_supervisor_pid_args() {
  local pid="$1"
  if [[ -r "/proc/${pid}/cmdline" ]]; then
    tr '\0' ' ' < "/proc/${pid}/cmdline"
  else
    ps -ww -p "${pid}" -o args= 2>/dev/null
  fi
}

kb_remove_stale_supervisor_socket() {
  python3 - "$1" <<'PY'
import errno
import socket
import sys
from pathlib import Path

path = Path(sys.argv[1])
with socket.socket(socket.AF_UNIX) as client:
    client.settimeout(1)
    try:
        client.connect(str(path))
    except OSError as exc:
        if exc.errno in (errno.ECONNREFUSED, errno.ENOENT):
            path.unlink(missing_ok=True)
            sys.exit(0)
sys.exit(1)
PY
}

kb_wait_for_supervisor_exit() {
  local pid="$1" socket_path="$2" deadline=$((SECONDS + $3))
  while kb_supervisor_pid_alive "${pid}" || [[ -S "${socket_path}" ]]; do
    if ! kb_supervisor_pid_alive "${pid}" && kb_remove_stale_supervisor_socket "${socket_path}"; then
      return 0
    fi
    (( SECONDS < deadline )) || return 1
    sleep 0.5
  done
}

kb_stop_supervisor() {
  local run_dir="$1" socket_path pid_file pid="" rpc_pid="" args
  socket_path="${run_dir}/kb-supervisor.sock"
  pid_file="${run_dir}/kb-supervisord.pid"
  [[ -S "${socket_path}" || -f "${pid_file}" ]] || return 0

  if [[ -f "${pid_file}" ]]; then
    read -r pid < "${pid_file}" || true
  fi
  if kb_supervisor_pid_alive "${pid}"; then
    args="$(kb_supervisor_pid_args "${pid}" || true)"
    if [[ -n "${args}" && "${args}" != *supervisord*"${run_dir}/kb-supervisord.rendered.conf"* ]]; then
      pid=""
    fi
  fi
  if [[ -S "${socket_path}" ]] && command -v supervisorctl >/dev/null 2>&1; then
    rpc_pid="$(kb_supervisorctl "${run_dir}" pid 2>/dev/null || true)"
    if [[ "${rpc_pid}" =~ ^[1-9][0-9]*$ ]]; then
      pid="${rpc_pid}"
    fi
    kb_supervisorctl "${run_dir}" shutdown || true
  fi

  if ! kb_wait_for_supervisor_exit "${pid}" "${socket_path}" 60; then
    if kb_supervisor_pid_alive "${pid}"; then
      args="$(kb_supervisor_pid_args "${pid}" || true)"
      if [[ "${args}" == *supervisord*"${run_dir}/kb-supervisord.rendered.conf"* ]]; then
        echo "[KB-AI] Supervisor 等待关闭超时，向 PID ${pid} 发送 SIGTERM。" >&2
        kill -TERM "${pid}" || true
      fi
    fi
    if ! kb_wait_for_supervisor_exit "${pid}" "${socket_path}" 10; then
      echo "[KB-AI] Supervisor 仍未退出，控制目录 ${run_dir}。" >&2
      return 1
    fi
  fi
  rm -f -- "${pid_file}"
}

kb_stop_inplace_supervisor() (
  if [[ -d "${KB_RUN_DIR}" ]] && command -v flock >/dev/null 2>&1; then
    exec 9>>"${KB_RUN_DIR}/kb-supervisord.lock"
    flock -w 60 9 || exit 1
  fi
  # An older deployment may still be running with the legacy socket.
  if [[ "${KB_RUN_DIR}" != /tmp && -S /tmp/kb-supervisor.sock ]]; then
    kb_stop_supervisor /tmp || return
  fi
  kb_stop_supervisor "${KB_RUN_DIR}"
)
