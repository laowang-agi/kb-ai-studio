#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 一线 GPU 算力平台（优云智算 / 仙宫云 / OneThingAI / AutoDL）开机即用镜像封包前安全清洗与自检脚本
#
# 功能：
# 1. 停止当前运行中的 supervisord 九进程服务，防止写锁残留；
# 2. 裁剪历史废弃/重复模型权重（Fun-CosyVoice3-0.5B 9.1GB + cvStudio/iic 2.3GB），保留全部现役核心模型；
# 3. 调用 reset_release_clean.py --yes 清空全部用户数据、密钥、Cookie、会话与任务记录并压缩空库；
# 4. 安装算力平台通用自启动与快捷网页钩子（优云 /start.d、仙宫云 /scripts/start.d + 仙宫云OS桌面图标、OneThingAI Supervisor）；
# 5. 清空 apt/pip/tmp/模型仓令牌缓存与命令历史，并执行严格的「零私人数据残留」终审断言。
#
# 用法：
#   bash scripts/package_cloud_platform_image.sh --dry-run   # 仅预览清理计划
#   bash scripts/package_cloud_platform_image.sh --yes       # 正式执行封包前清洗（不可逆！）
# ==============================================================================

MODE="${1:---dry-run}"
SCRIPT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_ROOT="${KB_AI_APP_ROOT:-${SCRIPT_ROOT}}"
cd "${APP_ROOT}"
export KB_AI_APP_ROOT="${APP_ROOT}"
source "${SCRIPT_ROOT}/deploy/allinone/runtime_paths.sh"
source "${SCRIPT_ROOT}/deploy/allinone/supervisor_lifecycle.sh"
load_kb_dotenv "${APP_ROOT}/.env"
set_kb_platform_defaults
use_kb_venv

default_runtime_dir=""
if [[ -f "${APP_ROOT}/runtime/data/.runtime.env" || -S "${APP_ROOT}/runtime/run/kb-supervisor.sock" ]]; then
  default_runtime_dir="${APP_ROOT}/runtime"
elif [[ -d /runtime && -w /runtime ]]; then
  default_runtime_dir=/runtime
fi
set_kb_runtime_paths "${default_runtime_dir}"
if [[ -z "${KB_MODELS_ROOT:-}" && ( -d /models/core || -f /models/dlp.onnx ) ]]; then
  export KB_MODELS_ROOT=/models
fi

reset_runtime_data() {
  local mode="$1" reset="${APP_ROOT}/scripts/reset_release_clean.py"
  python3 "${reset}" "${mode}"
  if [[ -f "${APP_DATA_DIR}/app.db" && ! "${APP_DATA_DIR}/app.db" -ef "${APP_DB_PATH}" ]]; then
    APP_DB_PATH="${APP_DATA_DIR}/app.db" python3 "${reset}" "${mode}"
  fi
  local legacy_data="${APP_ROOT}/backend/data"
  if [[ -d "${legacy_data}" && ! -L "${legacy_data}" && ! "${legacy_data}" -ef "${APP_DATA_DIR}" ]]; then
    APP_DATA_DIR="${legacy_data}" APP_DB_PATH="${legacy_data}/app.db" python3 "${reset}" "${mode}"
  fi
}

if [[ "${MODE}" != "--yes" ]]; then
  echo "[Cloud-Packager] 当前为预览模式 (--dry-run)，不会删除任何文件。"
  reset_runtime_data --dry-run
  echo ""
  echo "[Cloud-Packager] 预览待裁剪冗余权重目录："
  for redundant in \
    "${APP_ROOT}/backend/libs/voicevloning/cosyvoice3" \
    "${APP_ROOT}/backend/libs/voicevloning/cvStudio/iic" \
    "${APP_ROOT}/backend/libs/voicevloning/cvStudio/train"; do
    if [[ -e "${redundant}" ]]; then
      du -sh "${redundant}" || true
    fi
  done
  echo ""
  echo "确认无误后请执行: bash ${APP_ROOT}/scripts/package_cloud_platform_image.sh --yes"
  exit 0
fi

echo "[Cloud-Packager] 1/5 停止运行中的 supervisord 服务..."
kb_stop_inplace_supervisor

echo "[Cloud-Packager] 2/5 裁剪废弃与重复权重目录（保留 OmniVoice V3 + IndexTTS2 V2 + ClearVoice + Whisper + 唇形全套）..."
rm -rf \
  "${APP_ROOT}/backend/libs/voicevloning/cosyvoice3" \
  "${APP_ROOT}/backend/libs/voicevloning/cvStudio/iic" \
  "${APP_ROOT}/backend/libs/voicevloning/cvStudio/train"

echo "[Cloud-Packager] 3/5 执行数据库与运行态隐私彻底清零..."
reset_runtime_data --yes

echo "[Cloud-Packager] 4/5 安装云平台容器开机自启动钩子与快捷网页入口..."
kb_install_cloud_platform_hooks "${APP_ROOT}" "${KB_VENV_DIR:-/opt/venv}" "${PLAYWRIGHT_BROWSERS_PATH:-/opt/kb-playwright}" true

cat >/etc/profile.d/kb-ai-banner.sh <<BANNER
if [ -n "\${PS1:-}" ]; then
  echo "=================================================================="
  echo "  KB 全自动智能口播系统 (老王讲AI · AI实战圈 开源作品)"
  echo "  算力云一键镜像 · 优云智算 / 仙宫云 / OneThingAI 8777 自适应"
  if [ -r /proc/1/environ ]; then
    _xgc_id="\$(tr '\\0' '\\n' </proc/1/environ 2>/dev/null | sed -n 's/^XGC_INSTANCE_ID=//p' | head -n 1)"
    if [ -n "\${_xgc_id}" ]; then
      echo "  仙宫云网页直连: https://\${_xgc_id}-${KB_PORT:-8777}.container.x-gpu.com"
    fi
    unset _xgc_id
  fi
  echo "  默认管理员账号: admin   默认初始密码: admin123456 (登录后右上角可改密)"
  echo "  查看状态: python3 \"${APP_ROOT}/scripts/healthcheck_allinone.py\""
  echo "  手动拉起: /start.d/kb-ai.sh"
  echo "=================================================================="
fi
BANNER
chmod 0644 /etc/profile.d/kb-ai-banner.sh

echo "[Cloud-Packager] 5/5 清理临时缓存并执行零隐私终审..."
if [[ -f "${APP_ROOT}/.env" ]]; then
  sed -i -E '/^(KB_MODELSCOPE_TOKEN|MODELSCOPE_API_TOKEN|KB_HF_TOKEN|HF_TOKEN|HUGGING_FACE_HUB_TOKEN)=/d' "${APP_ROOT}/.env" || true
fi
rm -rf \
  "${KB_RUN_DIR}/kb-hf-cover" \
  "${KB_RUN_DIR}/kb-hf-caption" \
  "${KB_RUN_DIR}/kb-supervisord.d" \
  "${KB_RUN_DIR}/kb-supervisord.rendered.conf" \
  "${KB_RUN_DIR}/kb-gpu-queue.lock" \
  /tmp/kb-hf-cover \
  /tmp/kb-hf-caption \
  /tmp/kb-supervisord.d \
  /tmp/kb-supervisord.rendered.conf \
  /tmp/kb-supervisor.sock \
  /tmp/kb-supervisord.pid \
  "${APP_ROOT}/frontend-b/node_modules" \
  /root/.cache/pip \
  /root/.cache/uv \
  /root/.cache/huggingface \
  /root/.cache/modelscope \
  /root/.modelscope \
  /root/.huggingface \
  /root/.npm \
  /var/log/kb-ai-autostart.log \
  /start.d/log/* \
  /var/lib/apt/lists/*
apt-get clean >/dev/null 2>&1 || true
rm -f /root/.bash_history /home/*/.bash_history 2>/dev/null || true
if [[ "${KEEP_SSH_AUTHORIZED_KEYS:-false}" != "true" ]]; then
  rm -f /root/.ssh/authorized_keys /root/.ssh/known_hosts /home/*/.ssh/authorized_keys /home/*/.ssh/known_hosts 2>/dev/null || true
  echo "[Cloud-Packager] 已清除 /root/.ssh/authorized_keys（防止密码模式新开实例残留作者公钥）。"
fi

python3 "${APP_ROOT}/scripts/preflight_check.py" --mode container --strict-models
echo "[Cloud-Packager] 运行态清洗与环境自检已通过，可在算力平台控制台保存镜像。"
