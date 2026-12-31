#!/usr/bin/env bash
set -euo pipefail

# ==============================================================================
# 无 Docker 裸容器 / Linux GPU 实例一键运行环境自举脚本 (bootstrap_inplace_linux.sh)
# 适配 Ubuntu 22.04 / 24.04 (优云智算容器实例 / AutoDL / 仙宫云 / 裸金属服务器)
#
# 自动完成：
#   1) APT 系统运行库 (ffmpeg, supervisor, dumb-init, fontconfig, CJK 字体)
#   2) Node.js 24 LTS + 前端静态产物构建 + HyperFrames 双渲染器依赖安装
#   3) 安全版 osslsigncode 2.13 编译安装
#   4) 独立 /opt/venv (Python 3.12) + PyTorch 2.8 cu128 + TensorRT 10.9 + ONNX GPU + Playwright Chromium
#   5) 算力平台 /start.d/kb-ai.sh 开机自启动钩子注册
# ==============================================================================


ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export KB_AI_APP_ROOT="${ROOT_DIR}"
source "${ROOT_DIR}/deploy/allinone/runtime_paths.sh"
load_kb_dotenv "${ROOT_DIR}/.env"
set_kb_platform_defaults

if [[ "${KB_VENV_DIR+x}" && -z "${KB_VENV_DIR}" ]]; then
  echo "[KB-Bootstrap] KB_VENV_DIR 不能为空，请指定虚拟环境目录或取消设置。" >&2
  exit 1
fi
VENV_DIR="$(python3 - "$(kb_absolute_path "${KB_VENV_DIR:-/opt/venv}")" "${ROOT_DIR}" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1]).resolve()
protected = {
    Path(p).resolve()
    for p in ("/", "/usr", "/usr/local", "/opt", "/opt/conda", "/usr/local/miniconda3",
              "/etc", "/etc/fonts", "/var", "/var/log",
              str(Path.home()), sys.argv[2])
}
if len(path.parts) < 3 or any(path == p or path in p.parents for p in protected):
    raise SystemExit(f"[KB-Bootstrap] KB_VENV_DIR 指向受保护的目录: {path}")
print(path)
PY
)"
PLAYWRIGHT_DIR="$(kb_absolute_path "${PLAYWRIGHT_BROWSERS_PATH:-/opt/kb-playwright}")"
USE_CN_MIRROR="${USE_CN_MIRROR:-true}"
KB_REWRITE_APT_MIRROR="${KB_REWRITE_APT_MIRROR:-false}"
STAMP_FILE="${VENV_DIR}/.kb_ai_bootstrapped_v1"
PIP_STAMP_FILE="${VENV_DIR}/.kb_ai_pip_done_v1"
OSSLSIGNCODE_COMMIT="97a9ade6ec71c4dd41e199079643465af3ee6096"
OSSLSIGNCODE_TAR_SHA256="e0973bfd605870c02ad9f6e8719263405a42e02d06cee6cf60c82e7f9c7e4927"
SUDO_READY=false

run_privileged() {
  if (( EUID == 0 )); then
    "$@"
    return
  fi
  if [[ "${SUDO_READY}" == false ]]; then
    if ! command -v sudo >/dev/null 2>&1 || ! sudo -v; then
      echo "[KB-Bootstrap] 安装系统依赖或写入系统目录需要 root 或 sudo 权限。请使用有权限的账号，或请管理员先安装所需依赖。" >&2
      return 1
    fi
    SUDO_READY=true
  fi
  sudo "$@"
}

has_ready_node() {
  command -v npm >/dev/null 2>&1 || return 1
  command -v node >/dev/null 2>&1 || return 1
  node -e 'const [major, minor] = process.versions.node.split(".").map(Number);
    process.exit(((major === 22 && minor >= 12) || major > 22) ? 0 : 1)'
}

has_ready_osslsigncode() {
  command -v osslsigncode >/dev/null 2>&1 || return 1
  osslsigncode --version 2>&1 | grep -Eq 'osslsigncode[[:space:]]+2\.(1[3-9]|[2-9][0-9])'
}

has_ready_python() {
  [[ -x "${VENV_DIR}/bin/python" ]] && "${VENV_DIR}/bin/python" -c \
    'import sys; sys.exit(sys.version_info[:2] != (3, 12))'
}

ensure_writable_dir() {
  local dir="$1"
  if [[ ! -d "${dir}" ]] && ! mkdir -p -- "${dir}" 2>/dev/null; then
    run_privileged install -d -o "$(id -u)" -g "$(id -g)" -- "${dir}"
  fi
  if [[ ! -w "${dir}" ]]; then
    echo "[KB-Bootstrap] 目录不可写，请给当前账号配置写权限或换用可写目录：${dir}" >&2
    return 1
  fi
}

run_with_directory_access() {
  local dir="$1"
  shift
  if [[ -w "${dir}" ]]; then
    "$@"
  else
    run_privileged "$@"
  fi
}

if [[ "${KB_REWRITE_APT_MIRROR}" != true && -f "${STAMP_FILE}" ]] \
  && has_ready_python && has_ready_node && has_ready_osslsigncode \
  && [[ -x "${PUPPETEER_EXECUTABLE_PATH:-/usr/local/bin/kb-playwright-chromium}" ]] \
  && [[ -f "${ROOT_DIR}/frontend-b/dist/index.html" ]] \
  && [[ -d "${ROOT_DIR}/hyperframes-renderer/node_modules" ]]; then
  exit 0
fi

if ! has_ready_python && [[ -e "${VENV_DIR}" ]] && \
  [[ ! -f "${VENV_DIR}/pyvenv.cfg" && ! -f "${VENV_DIR}/conda-meta/history" && ! -d "${VENV_DIR}/conda-meta" && ! -f "${VENV_DIR}/.kb_venv_creating" ]] && \
  [[ ! -d "${VENV_DIR}" || -n "$(ls -A -- "${VENV_DIR}")" ]]; then
  echo "[KB-Bootstrap] KB_VENV_DIR 包含现有文件，且无法识别为虚拟环境：${VENV_DIR}" >&2
  exit 1
fi

echo "[KB-Bootstrap] 正在初始化无 Docker 环境的 GPU 推理与渲染依赖。"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf -- "${WORK_DIR}"' EXIT

select_fastest_pypi_mirror() {
  local best="https://mirror.nju.edu.cn/pypi/web/simple/" best_ms=999999 cand ms
  for cand in \
    "https://mirror.nju.edu.cn/pypi/web/simple/" \
    "https://mirrors.ustc.edu.cn/pypi/simple/" \
    "https://pypi.tuna.tsinghua.edu.cn/simple/" \
    "https://mirrors.cloud.tencent.com/pypi/simple/"; do
    ms="$(curl -sSLo /dev/null -w '%{time_total}' --connect-timeout 2 --max-time 4 "${cand}pip/" 2>/dev/null | awk '{printf "%d", $1*1000}' || echo 999999)"
    if [[ -n "${ms}" ]] && (( ms > 0 && ms < best_ms )); then
      best_ms="${ms}"
      best="${cand}"
    fi
  done
  printf '%s' "${best}"
}

if [[ "${USE_CN_MIRROR}" == true ]]; then
  if [[ -z "${PIP_INDEX_URL:-}" && -z "${UV_INDEX_URL:-}" ]]; then
    SELECTED_PYPI="$(select_fastest_pypi_mirror)"
    echo "[KB-Bootstrap] 自动测速选定最快 PyPI 源: ${SELECTED_PYPI}"
    export UV_INDEX_URL="${SELECTED_PYPI}"
  else
    export UV_INDEX_URL="${UV_INDEX_URL:-${PIP_INDEX_URL}}"
  fi
  export NPM_REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}"
  export PLAYWRIGHT_DOWNLOAD_HOST="${PLAYWRIGHT_DOWNLOAD_HOST:-https://registry.npmmirror.com/-/binary/playwright}"
  export HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
  export HF_HUB_DISABLE_XET="${HF_HUB_DISABLE_XET:-1}"
fi
if [[ -n "${NPM_REGISTRY:-}" ]]; then
  export npm_config_registry="${NPM_REGISTRY}"
fi
PIP_ARGS=()
if [[ -n "${PIP_INDEX_URL:-${UV_INDEX_URL:-}}" ]]; then
  PIP_ARGS=(--index-url "${PIP_INDEX_URL:-${UV_INDEX_URL}}")
fi

if [[ "${KB_REWRITE_APT_MIRROR}" == true ]]; then
  ubuntu_sources='https?://([[:alnum:]-]+\.)?(archive|security)\.ubuntu\.com/ubuntu'
  for source_file in /etc/apt/sources.list /etc/apt/sources.list.d/ubuntu.sources; do
    if [[ -f "${source_file}" ]] && grep -Eq "${ubuntu_sources}" "${source_file}"; then
      run_privileged cp -p -- "${source_file}" "${source_file}.bak"
      run_privileged sed -i -E \
        "s@${ubuntu_sources}@https://mirrors.aliyun.com/ubuntu@g" \
        "${source_file}"
    fi
  done
fi

APT_UPDATED_CLEAN=false
rewrite_ubuntu_apt_https_mirror() {
  local ubuntu_sources='https?://([[:alnum:]-]+\.)?(archive|security)\.ubuntu\.com/ubuntu'
  local changed=0 source_file
  for source_file in /etc/apt/sources.list /etc/apt/sources.list.d/ubuntu.sources; do
    if [[ -f "${source_file}" ]] && grep -Eq "${ubuntu_sources}" "${source_file}"; then
      [[ -f "${source_file}.bak" ]] || run_privileged cp -p -- "${source_file}" "${source_file}.bak"
      run_privileged sed -i -E \
        "s@${ubuntu_sources}@https://mirrors.aliyun.com/ubuntu@g" \
        "${source_file}"
      changed=1
    fi
  done
  (( changed == 1 ))
}

apt_update_resilient() {
  local log_file="${WORK_DIR}/kb-apt-update.log"
  if run_privileged apt-get -o Acquire::Retries=3 update >"${log_file}" 2>&1; then
    cat "${log_file}"
    rm -f "${log_file}"
    APT_UPDATED_CLEAN=true
    return 0
  fi
  cat "${log_file}" >&2
  local healed=0 bad_hosts src_file host
  bad_hosts="$(python3 - "${log_file}" <<'PY'
import re
import sys
import urllib.parse
from pathlib import Path

text = Path(sys.argv[1]).read_text(encoding="utf-8", errors="ignore")
hosts = []
for line in text.splitlines():
    s = line.strip()
    if not re.match(r"^(Err:\d+\s|E:\s|W:\s+GPG error:)", s):
        continue
    for m in re.findall(r"https?://[^\s'\"<>]+", s):
        h = urllib.parse.urlsplit(m).netloc.lower()
        if h and not h.endswith(("ubuntu.com", "debian.org")):
            hosts.append(h)
for h in dict.fromkeys(hosts):
    print(h)
PY
  )"
  if [[ -n "${bad_hosts}" && -d /etc/apt/sources.list.d ]]; then
    while IFS= read -r host; do
      [[ -n "${host}" ]] || continue
      for src_file in /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do
        [[ -f "${src_file}" ]] || continue
        if grep -Fqi "${host}" "${src_file}" 2>/dev/null; then
          echo "[KB-Bootstrap] 检测到基础镜像第三方 APT 源异常 (${host})，自动隔离: ${src_file}" >&2
          run_privileged mv -f "${src_file}" "${src_file}.kb-disabled"
          healed=1
        fi
      done
    done <<< "${bad_hosts}"
  fi
  if [[ "${USE_CN_MIRROR}" == "true" ]] && grep -Eq '(archive|security)\.ubuntu\.com' "${log_file}" 2>/dev/null; then
    if rewrite_ubuntu_apt_https_mirror; then
      echo "[KB-Bootstrap] 检测到默认 HTTP Ubuntu 源返回网关错误，已自动切换为阿里云 HTTPS Ubuntu 镜像源。" >&2
      healed=1
    fi
  fi
  rm -f "${log_file}"
  if (( healed == 1 )); then
    run_privileged apt-get -o Acquire::Retries=3 update
    APT_UPDATED_CLEAN=true
    return 0
  fi
  return 1
}

echo "[KB-Bootstrap 1/5] 检查系统级音视频与进程守护依赖。"
SYSTEM_PACKAGES=(
  build-essential ca-certificates cmake curl dumb-init ffmpeg fontconfig fonts-noto-cjk fonts-wqy-zenhei git
  libcurl4-openssl-dev libgl1 libglib2.0-0 libgomp1 libsm6 libssl-dev libxext6 libxrender1
  rsync supervisor util-linux xz-utils zlib1g-dev
)
MISSING_PACKAGES=()
for package in "${SYSTEM_PACKAGES[@]}"; do
  status="$(dpkg-query -W -f='${Status}' "${package}" 2>/dev/null || true)"
  if [[ "${package}" == libglib2.0-0 && "${status}" != "install ok installed" ]]; then
    status="$(dpkg-query -W -f='${Status}' libglib2.0-0t64 2>/dev/null || true)"
  fi
  if [[ "${status}" != "install ok installed" ]]; then
    MISSING_PACKAGES+=("${package}")
  fi
done
if (( ${#MISSING_PACKAGES[@]} > 0 )); then
  apt_update_resilient
  run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "${MISSING_PACKAGES[@]}"
fi

echo "[KB-Bootstrap 2/5] 检查 Node.js 与 osslsigncode。"
if ! has_ready_node; then
  run_privileged true
  case "$(uname -m)" in
    x86_64) node_arch=x64 ;;
    aarch64|arm64) node_arch=arm64 ;;
    *) echo "[KB-Bootstrap] 请为当前 CPU 架构手动安装 Node.js 24 与 npm。" >&2; exit 1 ;;
  esac
  NODE_TAR_URL="$(python3 - "${node_arch}" "${USE_CN_MIRROR}" <<'PY'
import re
import sys
import urllib.request

arch, use_cn = sys.argv[1], sys.argv[2] == "true"
bases = (
    ["https://npmmirror.com/mirrors/node/latest-v24.x/", "https://nodejs.org/dist/latest-v24.x/"]
    if use_cn
    else ["https://nodejs.org/dist/latest-v24.x/"]
)
last_err = None
for base in bases:
    try:
        with urllib.request.urlopen(base + "SHASUMS256.txt", timeout=15) as response:
            index = response.read().decode()
        match = re.search(rf"\bnode-v24\.[\d.]+-linux-{arch}\.tar\.xz\b", index)
        if match:
            print(base + match.group())
            raise SystemExit(0)
    except SystemExit:
        raise
    except Exception as exc:
        last_err = exc
raise SystemExit(f"Node.js 24 Linux archive was not found: {last_err}")
PY
)"
  curl -fsSL "${NODE_TAR_URL}" -o "${WORK_DIR}/node24.tar.xz"
  run_privileged rm -rf -- /usr/local/lib/node_modules/npm
  run_privileged tar -xJf "${WORK_DIR}/node24.tar.xz" -C /usr/local --strip-components=1
  export PATH="/usr/local/bin:${PATH}"
  hash -r
  has_ready_node
fi

if ! has_ready_osslsigncode; then
  run_privileged true
  OSSLSIGNCODE_SRC="${WORK_DIR}/osslsigncode"
  mkdir -p "${OSSLSIGNCODE_SRC}"
  OSSLSIGNCODE_TAR="${WORK_DIR}/osslsigncode.tar.gz"
  ossl_fetched=0
  for ossl_url in \
    "https://ghfast.top/https://github.com/mtrojnar/osslsigncode/archive/${OSSLSIGNCODE_COMMIT}.tar.gz" \
    "https://gh-proxy.com/https://github.com/mtrojnar/osslsigncode/archive/${OSSLSIGNCODE_COMMIT}.tar.gz" \
    "https://codeload.github.com/mtrojnar/osslsigncode/tar.gz/${OSSLSIGNCODE_COMMIT}"; do
    if curl -fsSL --connect-timeout 8 --max-time 60 --retry 2 "${ossl_url}" -o "${OSSLSIGNCODE_TAR}" \
      && printf '%s  %s\n' "${OSSLSIGNCODE_TAR_SHA256}" "${OSSLSIGNCODE_TAR}" | sha256sum -c -; then
      tar -xzf "${OSSLSIGNCODE_TAR}" -C "${OSSLSIGNCODE_SRC}" --strip-components=1
      rm -f "${OSSLSIGNCODE_TAR}"
      ossl_fetched=1
      break
    fi
  done
  if (( ossl_fetched == 0 )); then
    git init "${OSSLSIGNCODE_SRC}"
    git -C "${OSSLSIGNCODE_SRC}" remote add origin https://github.com/mtrojnar/osslsigncode.git
    git -C "${OSSLSIGNCODE_SRC}" fetch --depth 1 origin "${OSSLSIGNCODE_COMMIT}"
    git -C "${OSSLSIGNCODE_SRC}" checkout --detach FETCH_HEAD
  fi
  cmake -S "${OSSLSIGNCODE_SRC}" -B "${OSSLSIGNCODE_SRC}/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local
  cmake --build "${OSSLSIGNCODE_SRC}/build" --parallel
  run_privileged cmake --install "${OSSLSIGNCODE_SRC}/build"
fi

echo "[KB-Bootstrap 3/5] 检查 Python 3.12 环境 ${VENV_DIR}。"
if ! has_ready_python; then
  if [[ -d "${VENV_DIR}" ]]; then
    if [[ -w "$(dirname "${VENV_DIR}")" && -w "${VENV_DIR}" ]]; then
      rm -rf -- "${VENV_DIR}"
    else
      run_privileged rm -rf -- "${VENV_DIR}"
    fi
  fi
  ensure_writable_dir "${VENV_DIR}"
  touch "${VENV_DIR}/.kb_venv_creating"
  if command -v python3.12 >/dev/null 2>&1; then
    if ! python3.12 -m venv "${VENV_DIR}"; then
      run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3.12-venv
      python3.12 -m venv "${VENV_DIR}"
    fi
  else
    CONDA_BIN=""
    for candidate in "$(command -v conda || true)" /usr/local/miniconda3/bin/conda /root/miniconda3/bin/conda /opt/conda/bin/conda; do
      if [[ -n "${candidate}" && -x "${candidate}" ]]; then
        CONDA_BIN="${candidate}"
        break
      fi
    done
    CONDA_OK=false
    if [[ -n "${CONDA_BIN}" ]]; then
      CONDA_CHANNEL="conda-forge"
      if [[ "${USE_CN_MIRROR}" == "true" ]]; then
        CONDA_CHANNEL="https://mirrors.tuna.tsinghua.edu.cn/anaconda/cloud/conda-forge"
      fi
      if CONDA_PLUGINS_AUTO_ACCEPT_TOS=yes "${CONDA_BIN}" create -y --override-channels -c "${CONDA_CHANNEL}" -p "${VENV_DIR}" python=3.12 pip \
        || CONDA_PLUGINS_AUTO_ACCEPT_TOS=yes "${CONDA_BIN}" create -y --override-channels -c conda-forge -p "${VENV_DIR}" python=3.12 pip; then
        CONDA_OK=true
      else
        echo "[KB-Bootstrap] Conda 创建 Python 3.12 环境未成功，自动回退使用 uv 构建虚拟环境..." >&2
        rm -rf -- "${VENV_DIR}"
        ensure_writable_dir "${VENV_DIR}"
        touch "${VENV_DIR}/.kb_venv_creating"
      fi
    fi
    if [[ "${CONDA_OK}" != "true" ]]; then
      UV_BIN="$(command -v uv || true)"
      if [[ -z "${UV_BIN}" ]]; then
        PY_FOR_UV="python3"
        if [[ -n "${CONDA_BIN}" && -x "$(dirname "${CONDA_BIN}")/python3" ]]; then
          PY_FOR_UV="$(dirname "${CONDA_BIN}")/python3"
        fi
        if ! "${PY_FOR_UV}" -m pip --version >/dev/null 2>&1; then
          apt_update_resilient
          run_privileged env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends python3-pip
        fi
        "${PY_FOR_UV}" -m pip install ${PIP_ARGS[@]+"${PIP_ARGS[@]}"} --target "${WORK_DIR}/uv" uv
        UV_BIN="${WORK_DIR}/uv/bin/uv"
      fi
      "${UV_BIN}" venv "${VENV_DIR}" --python 3.12 --seed --allow-existing
    fi
  fi
fi

if [[ ! -f "${PIP_STAMP_FILE}" ]]; then
  REQUIREMENTS="${WORK_DIR}/requirements.txt"
  "${VENV_DIR}/bin/python" - "${ROOT_DIR}/backend/requirements.linux.txt" "${REQUIREMENTS}" <<'PY'
import sys
from pathlib import Path
src, dst = Path(sys.argv[1]), Path(sys.argv[2])
skip = {
    "torch", "torchaudio", "torchvision",
    "onnxruntime", "onnxruntime-gpu",
    "opencv", "opencv-python", "opencv-python-headless",
    "tensorrt", "tensorrt-cu12", "tensorrt-cu12-libs", "tensorrt-cu12-bindings",
    "typeguard",
}
out = []
for raw in src.read_text(encoding="utf-8").splitlines():
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    pkg = line.lower().replace("_", "-").split("==", 1)[0].split("@", 1)[0].strip()
    if pkg in skip:
        continue
    out.append(line)
dst.write_text("\n".join(dict.fromkeys(out)) + "\n", encoding="utf-8")
PY
  echo "[KB-Bootstrap 4/5] 安装 PyTorch 2.8+cu128、TensorRT 10.9、ONNX GPU 与 Playwright。"
  run_with_directory_access "${VENV_DIR}" "${VENV_DIR}/bin/pip" install ${PIP_ARGS[@]+"${PIP_ARGS[@]}"} --upgrade pip setuptools wheel
  TORCH_INDEX_ARGS=(--index-url https://download.pytorch.org/whl/cu128)
  if [[ "${USE_CN_MIRROR}" == "true" ]]; then
    TORCH_INDEX_ARGS=(
      --index-url https://mirror.nju.edu.cn/pytorch/whl/cu128
      --extra-index-url "${PIP_INDEX_URL:-${UV_INDEX_URL:-https://mirror.nju.edu.cn/pypi/web/simple/}}"
      --extra-index-url https://download.pytorch.org/whl/cu128
    )
  fi
  run_with_directory_access "${VENV_DIR}" "${VENV_DIR}/bin/pip" install "${TORCH_INDEX_ARGS[@]}" \
    torch==2.8.0+cu128 torchaudio==2.8.0+cu128 torchvision==0.23.0+cu128
  run_with_directory_access "${VENV_DIR}" "${VENV_DIR}/bin/pip" install --retries 15 --timeout 120 ${PIP_ARGS[@]+"${PIP_ARGS[@]}"} \
    --extra-index-url https://pypi.nvidia.com \
    tensorrt==10.9.0.34 pytest==8.3.5 -r "${REQUIREMENTS}"
  run_with_directory_access "${VENV_DIR}" "${VENV_DIR}/bin/pip" uninstall -y \
    opencv opencv-python opencv-python-headless onnxruntime onnxruntime-gpu
  run_with_directory_access "${VENV_DIR}" rm -rf -- "${VENV_DIR}"/lib/python3.12/site-packages/cv2 \
    "${VENV_DIR}"/lib/python3.12/site-packages/opencv*.dist-info \
    "${VENV_DIR}"/lib/python3.12/site-packages/opencv*.libs
  run_with_directory_access "${VENV_DIR}" "${VENV_DIR}/bin/pip" install ${PIP_ARGS[@]+"${PIP_ARGS[@]}"} --no-deps \
    opencv-python-headless==4.12.0.88 onnxruntime-gpu==1.21.0
  run_with_directory_access "${VENV_DIR}" touch "${PIP_STAMP_FILE}"
fi

if [[ ! -x "${PUPPETEER_EXECUTABLE_PATH:-/usr/local/bin/kb-playwright-chromium}" ]]; then
  if [[ "${APT_UPDATED_CLEAN}" != "true" ]]; then
    apt_update_resilient
  fi
  run_privileged "${VENV_DIR}/bin/python" -m playwright install-deps chromium
  if [[ ! -d "${PLAYWRIGHT_DIR}" ]]; then
    ensure_writable_dir "${PLAYWRIGHT_DIR}"
  fi
  if ! run_with_directory_access "${PLAYWRIGHT_DIR}" env \
    "PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_DIR}" "PLAYWRIGHT_DOWNLOAD_HOST=${PLAYWRIGHT_DOWNLOAD_HOST:-}" \
    "${VENV_DIR}/bin/python" -m playwright install chromium; then
    if [[ "${PLAYWRIGHT_DOWNLOAD_HOST:-}" != https://registry.npmmirror.com/-/binary/playwright ]]; then
      exit 1
    fi
    run_with_directory_access "${PLAYWRIGHT_DIR}" env -u PLAYWRIGHT_DOWNLOAD_HOST \
      "PLAYWRIGHT_BROWSERS_PATH=${PLAYWRIGHT_DIR}" "${VENV_DIR}/bin/python" -m playwright install chromium
  fi
  CHROME_BIN="$(find "${PLAYWRIGHT_DIR}" \( -path '*/chrome-linux/chrome' -o -path '*/chrome-linux64/chrome' \) -print -quit)"
  test -n "${CHROME_BIN}"
  run_privileged ln -sfn "${CHROME_BIN}" /usr/local/bin/kb-playwright-chromium
fi

echo "[KB-Bootstrap 5/5] 构建前端与渲染器并配置字体。"
if [[ ! -f "${ROOT_DIR}/frontend-b/dist/index.html" ]]; then
  (cd "${ROOT_DIR}/frontend-b" && npm ci && VITE_DEPLOYMENT_MODE=server npm run build)
fi
if [[ ! -d "${ROOT_DIR}/hyperframes-renderer/node_modules" ]]; then
  (cd "${ROOT_DIR}/hyperframes-renderer" && PUPPETEER_SKIP_DOWNLOAD=true npm ci --omit=dev)
fi

cat >"${WORK_DIR}/kb-ai-fonts.conf" <<EOF
<?xml version="1.0"?>
<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
<fontconfig>
  <dir>/models/fonts</dir>
  <dir>${ROOT_DIR}/models/fonts</dir>
  <dir>${ROOT_DIR}/backend/libs/assets/font</dir>
</fontconfig>
EOF
if ! cmp -s "${WORK_DIR}/kb-ai-fonts.conf" /etc/fonts/conf.d/99-kb-ai-fonts.conf; then
  run_privileged install -D -m 0644 "${WORK_DIR}/kb-ai-fonts.conf" /etc/fonts/conf.d/99-kb-ai-fonts.conf
  fc-cache -f >/dev/null 2>&1 || true
fi

if (( EUID == 0 )); then
  kb_install_cloud_platform_hooks "${ROOT_DIR}" "${VENV_DIR}" "${PLAYWRIGHT_DIR}" false
elif [[ -d /start.d && -w /start.d ]]; then
  kb_install_cloud_platform_hooks "${ROOT_DIR}" "${VENV_DIR}" "${PLAYWRIGHT_DIR}" false
fi

run_with_directory_access "${VENV_DIR}" touch "${STAMP_FILE}"
echo "[KB-Bootstrap] 无 Docker 运行环境已就绪。"
