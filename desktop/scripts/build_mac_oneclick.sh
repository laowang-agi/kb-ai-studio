#!/usr/bin/env bash
# ==============================================================================
# KB-口播系统 · 苹果 macOS (Apple Silicon arm64) 桌面客户端一键编译脚本
# 用法：
#   bash desktop/scripts/build_mac_oneclick.sh
# ==============================================================================
set -euo pipefail
unset ELECTRON_SKIP_BINARY_DOWNLOAD || true

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "============================================================"
echo "  KB-口播系统 · macOS (Apple Silicon arm64) 桌面端一键打包"
echo "============================================================"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "❌ 错误：苹果 macOS 安装包（.dmg）只能在 macOS 主机或 GitHub Actions macos-14 上编译。" >&2
  exit 1
fi

if [[ "$(uname -m)" != "arm64" ]]; then
  echo "❌ 错误：当前构建通道要求 Apple Silicon (arm64) 架构，检测到 $(uname -m)。" >&2
  exit 1
fi

if ! command -v node >/dev/null 2>&1; then
  echo "❌ 错误：未检测到 Node.js，请先安装 Node.js 20 或 22（arm64 版本）。" >&2
  exit 1
fi

NODE_ARCH="$(node -p 'process.arch')"
if [[ "${NODE_ARCH}" != "arm64" ]]; then
  echo "❌ 错误：当前 Node.js 为 ${NODE_ARCH}（可能是 Rosetta x64 版本），请切换为原生 arm64 Node.js。" >&2
  exit 1
fi

# 非 CI 环境下默认启用国内高速镜像源（设置 KB_USE_GLOBAL_MIRRORS=1 可强制走海外官方源）
if [[ "${CI:-}" != "true" && "${KB_USE_GLOBAL_MIRRORS:-0}" != "1" ]]; then
  export PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
  export NPM_CONFIG_REGISTRY="${NPM_CONFIG_REGISTRY:-https://registry.npmmirror.com}"
  export ELECTRON_MIRROR="${ELECTRON_MIRROR:-https://npmmirror.com/mirrors/electron/}"
  export ELECTRON_BUILDER_BINARIES_MIRROR="${ELECTRON_BUILDER_BINARIES_MIRROR:-https://npmmirror.com/mirrors/electron-builder-binaries/}"
  echo "⚡ 已自动启用国内 PyPI / npm / Electron 镜像加速（如需海外源可设 KB_USE_GLOBAL_MIRRORS=1）"
fi

# 自动准备独立 arm64 Python 构建虚拟环境，避免污染系统环境或触发 Homebrew PEP 668 限制
if [[ -z "${KB_DESKTOP_PYTHON:-}" ]]; then
  BASE_PYTHON=""
  for candidate in python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 python3; do
    if command -v "${candidate}" >/dev/null 2>&1; then
      if "${candidate}" -c 'import platform, sys; raise SystemExit(0 if platform.machine() in ("arm64", "aarch64") and sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        BASE_PYTHON="$(command -v "${candidate}")"
        break
      fi
    fi
  done

  if [[ -z "${BASE_PYTHON}" ]]; then
    echo "❌ 错误：未找到原生 arm64 的 Python 3.10+，请先执行 brew install python@3.11" >&2
    exit 1
  fi

  VENV_DIR="${DESKTOP_DIR}/.venv-build-mac"
  if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
    echo "📦 [1/4] 创建独立 Python 构建环境 (${VENV_DIR})..."
    "${BASE_PYTHON}" -m venv "${VENV_DIR}"
  else
    echo "📦 [1/4] 复用已有 Python 构建环境 (${VENV_DIR})..."
  fi
  export KB_DESKTOP_PYTHON="${VENV_DIR}/bin/python"
else
  echo "📦 [1/4] 使用指定的 KB_DESKTOP_PYTHON=${KB_DESKTOP_PYTHON}"
fi

echo "📥 安装本机扫码发布助手所需 Python 依赖..."
"${KB_DESKTOP_PYTHON}" -m pip install --upgrade pip >/dev/null
"${KB_DESKTOP_PYTHON}" -m pip install \
  pyinstaller playwright loguru opencv-python requests cryptography pillow "numpy<2"

cd "${DESKTOP_DIR}"

echo "📦 [2/4] 安装 Electron 与打包工具链依赖..."
if [[ "${CI:-}" == "true" || ! -d "${DESKTOP_DIR}/node_modules" ]]; then
  if [[ -f "${DESKTOP_DIR}/package-lock.json" ]]; then
    npm ci
  else
    npm install
  fi
fi
if [[ ! -f "${DESKTOP_DIR}/node_modules/electron/path.txt" && -f "${DESKTOP_DIR}/node_modules/electron/install.js" ]]; then
  echo "📦 [Electron] 补执行 Electron 二进制下载脚本..."
  node "${DESKTOP_DIR}/node_modules/electron/install.js"
fi

echo "🧪 [3/4] 运行桌面客户端全套单元测试..."
(
  unset KB_DESKTOP_UPDATE_TRUST_MODE
  unset KB_DESKTOP_REQUIRE_SIGNING
  npm test
)

echo "🔨 [4/4] 开始编译并封装 macOS arm64 安装包（含内置 Chromium 与零隐私残留扫描）..."
rm -rf "${DESKTOP_DIR}/dist"
npm run dist:mac

DMG_PATH="$(ls -1 "${DESKTOP_DIR}"/dist/KB-AI-Desktop-*-mac-arm64.dmg 2>/dev/null | head -n 1 || true)"
if [[ -z "${DMG_PATH}" || ! -f "${DMG_PATH}" ]]; then
  echo "❌ 错误：未在 desktop/dist/ 下找到生成的 .dmg 安装包。" >&2
  exit 1
fi

DMG_SHA256="$(shasum -a 256 "${DMG_PATH}" | awk '{print $1}')"
DMG_SIZE="$(ls -lh "${DMG_PATH}" | awk '{print $5}')"

echo ""
echo "✅ macOS 桌面客户端打包完成！"
echo "   安装包路径: ${DMG_PATH}"
echo "   文件大小  : ${DMG_SIZE}"
echo "   SHA256    : ${DMG_SHA256}"
echo ""
echo "👉 放到服务端开启网页「PC桌面版」一键下载："
echo "   将上述 .dmg 文件放入服务器项目目录的 ./models/desktop/macos/arm64/ 下，"
echo "   然后执行 ./start_server.sh restart 即可自动识别挂载。"
