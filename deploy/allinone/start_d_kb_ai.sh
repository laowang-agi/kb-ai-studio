#!/usr/bin/env bash
set -euo pipefail

# Cloud GPU platform (/start.d/kb-ai.sh or /etc/profile.d) idempotent auto-start hook.
# Automatically adapts to 优云智算 (port 8777) and AutoDL (port 6006 + /root/autodl-tmp).

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -z "${KB_AI_APP_ROOT:-}" ]]; then
  if [[ -x "/app/deploy/allinone/entrypoint_cloud.sh" ]]; then
    export KB_AI_APP_ROOT="/app"
  else
    export KB_AI_APP_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
  fi
fi

exec "${KB_AI_APP_ROOT}/deploy/allinone/entrypoint_cloud.sh" --daemon
