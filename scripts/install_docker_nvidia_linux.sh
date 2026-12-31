#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# Ubuntu / Debian 一键安装 Docker Engine + Compose v2 + NVIDIA Container Toolkit
# 适配：全新云主机 / 独立物理机（自动识别国内镜像源加速，支持非 root 用户调用 sudo）
# 用法：sudo bash scripts/install_docker_nvidia_linux.sh
# ==============================================================================

if (( EUID != 0 )); then
  if command -v sudo >/dev/null 2>&1; then
    exec sudo -E bash "$0" "$@"
  fi
  echo "[KB-Docker] 请使用 root 或 sudo 权限运行本脚本。" >&2
  exit 1
fi

if [[ ! -f /etc/os-release ]]; then
  echo "[KB-Docker] 未检测到 /etc/os-release，暂不支持当前系统。" >&2
  exit 1
fi
source /etc/os-release
OS_ID="${ID:-ubuntu}"
OS_CODENAME="${VERSION_CODENAME:-jammy}"
if [[ "${OS_ID}" != "ubuntu" && "${OS_ID}" != "debian" ]]; then
  echo "[KB-Docker] 本脚本仅面向 Ubuntu / Debian 系统（当前: ${OS_ID}）。" >&2
  exit 1
fi

USE_CN_MIRROR="${USE_CN_MIRROR:-auto}"
if [[ "${USE_CN_MIRROR}" == "auto" ]]; then
  if curl -sSI --connect-timeout 3 --max-time 5 https://registry-1.docker.io/v2/ >/dev/null 2>&1; then
    USE_CN_MIRROR="false"
  else
    USE_CN_MIRROR="true"
  fi
fi

echo "[KB-Docker 1/4] 安装基础证书与 GPG 工具 (国内加速: ${USE_CN_MIRROR})..."
export DEBIAN_FRONTEND=noninteractive
apt_log="$(mktemp /tmp/kb-docker-apt.XXXXXX)"
if ! apt-get -o Acquire::Retries=3 update -y >"${apt_log}" 2>&1; then
  cat "${apt_log}" >&2
  if command -v python3 >/dev/null 2>&1 && [[ -d /etc/apt/sources.list.d ]]; then
    while IFS= read -r bad_host; do
      [[ -n "${bad_host}" ]] || continue
      for sf in /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
        [[ -f "${sf}" ]] || continue
        if grep -Fqi "${bad_host}" "${sf}" 2>/dev/null; then
          echo "[KB-Docker] 自动隔离失效第三方 APT 源 (${bad_host}): ${sf}" >&2
          mv -f "${sf}" "${sf}.kb-disabled"
        fi
      done
    done < <(python3 - "${apt_log}" <<'PY'
import re, sys, urllib.parse
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="ignore")
hosts = []
for line in text.splitlines():
    s = line.strip()
    if re.match(r"^(Err:\d+\s|E:\s|W:\s+GPG error:)", s):
        for m in re.findall(r"https?://[^\s'\"<>]+", s):
            h = urllib.parse.urlsplit(m).netloc.lower()
            if h and not h.endswith(("ubuntu.com", "debian.org")):
                hosts.append(h)
for h in dict.fromkeys(hosts):
    print(h)
PY
    )
    if [[ "${USE_CN_MIRROR}" == "true" ]] && grep -Eq '(archive|security)\.ubuntu\.com' "${apt_log}" 2>/dev/null; then
      ubuntu_re='https?://([[:alnum:]-]+\.)?(archive|security)\.ubuntu\.com/ubuntu'
      for uf in /etc/apt/sources.list /etc/apt/sources.list.d/ubuntu.sources; do
        if [[ -f "${uf}" ]] && grep -Eq "${ubuntu_re}" "${uf}"; then
          [[ -f "${uf}.bak" ]] || cp -p -- "${uf}" "${uf}.bak"
          sed -i -E "s@${ubuntu_re}@https://mirrors.aliyun.com/ubuntu@g" "${uf}"
        fi
      done
    fi
    rm -f "${apt_log}"
    apt-get -o Acquire::Retries=3 update -y
  else
    rm -f "${apt_log}"
    exit 1
  fi
else
  cat "${apt_log}"
  rm -f "${apt_log}"
fi
apt-get install -y --no-install-recommends ca-certificates curl gnupg lsb-release python3
install -m 0755 -d /etc/apt/keyrings /etc/apt/sources.list.d /usr/share/keyrings

echo "[KB-Docker 2/4] 安装 Docker Engine 与 Docker Compose v2..."
if ! command -v docker >/dev/null 2>&1 || ! docker compose version >/dev/null 2>&1; then
  if [[ "${USE_CN_MIRROR}" == "true" ]]; then
    DOCKER_REPO_BASE="https://mirrors.cloud.tencent.com/docker-ce/linux/${OS_ID}"
    best_speed=0
    for candidate in \
      "https://mirrors.cloud.tencent.com/docker-ce/linux/${OS_ID}" \
      "https://mirrors.ustc.edu.cn/docker-ce/linux/${OS_ID}" \
      "https://mirrors.tuna.tsinghua.edu.cn/docker-ce/linux/${OS_ID}" \
      "https://mirrors.aliyun.com/docker-ce/linux/${OS_ID}"; do
      spd="$(curl -sSLo /dev/null -w '%{speed_download}' --connect-timeout 2 --max-time 4 "${candidate}/gpg" 2>/dev/null | cut -d. -f1 || echo 0)"
      if [[ -n "${spd}" ]] && (( spd > best_speed )); then
        best_speed="${spd}"
        DOCKER_REPO_BASE="${candidate}"
      fi
    done
    echo "[KB-Docker] 自动选定最快 Docker 软件源: ${DOCKER_REPO_BASE}"
  else
    DOCKER_REPO_BASE="https://download.docker.com/linux/${OS_ID}"
  fi
  curl -fsSL "${DOCKER_REPO_BASE}/gpg" | gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
  chmod a+r /etc/apt/keyrings/docker.gpg
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.gpg] %s %s stable\n' \
    "$(dpkg --print-architecture)" "${DOCKER_REPO_BASE}" "${OS_CODENAME}" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y --no-install-recommends \
    docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
  echo "[KB-Docker] Docker 与 Compose v2 已安装，跳过。"
fi

echo "[KB-Docker 3/4] 安装并绑定 NVIDIA Container Toolkit..."
if ! command -v nvidia-ctk >/dev/null 2>&1; then
  NV_GPG="/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg"
  NV_LIST="/etc/apt/sources.list.d/nvidia-container-toolkit.list"
  if [[ "${USE_CN_MIRROR}" == "true" ]] && curl -fsSL --connect-timeout 5 https://mirrors.ustc.edu.cn/libnvidia-container/gpgkey | gpg --dearmor --yes -o "${NV_GPG}" 2>/dev/null; then
    curl -fsSL https://mirrors.ustc.edu.cn/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed -e 's#https://nvidia.github.io/libnvidia-container#https://mirrors.ustc.edu.cn/libnvidia-container#g' \
            -e "s#deb https://#deb [signed-by=${NV_GPG}] https://#g" \
      > "${NV_LIST}"
  else
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o "${NV_GPG}"
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed "s#deb https://#deb [signed-by=${NV_GPG}] https://#g" \
      > "${NV_LIST}"
  fi
  apt-get update -y
  apt-get install -y --no-install-recommends nvidia-container-toolkit
fi

nvidia-ctk runtime configure --runtime=docker >/dev/null

echo "[KB-Docker 4/4] 配置镜像加速与启动 Docker 守护进程..."
if [[ "${USE_CN_MIRROR}" == "true" ]]; then
  python3 - <<'PY'
import json
from pathlib import Path

p = Path("/etc/docker/daemon.json")
data = {}
if p.is_file():
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        data = {}
mirrors = list(data.get("registry-mirrors") or [])
for m in ("https://docker.m.daocloud.io",):
    if m not in mirrors:
        mirrors.append(m)
data["registry-mirrors"] = mirrors
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
PY
fi

systemctl enable --now docker
systemctl restart docker

TARGET_USER="${SUDO_USER:-}"
if [[ -n "${TARGET_USER}" && "${TARGET_USER}" != "root" ]] && id "${TARGET_USER}" >/dev/null 2>&1; then
  usermod -aG docker "${TARGET_USER}" || true
fi

echo "=================================================================="
echo "  [OK] Docker 与 NVIDIA 容器显卡运行时已安装就绪！"
docker --version
docker compose version
if command -v nvidia-smi >/dev/null 2>&1; then
  nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
fi
echo "  下一步：直接运行 ./start_server.sh 即可自动构建并拉起服务。"
echo "=================================================================="
