# ==============================================================================
# KB-口播系统 · Windows (x64) 桌面客户端一键编译脚本
# 用法（在 Windows PowerShell 5.1 或 PowerShell 7 中运行）：
#   powershell -ExecutionPolicy Bypass -File desktop\scripts\build_win_oneclick.ps1
# 可选离线更新清单签名参数：
#   powershell -ExecutionPolicy Bypass -File desktop\scripts\build_win_oneclick.ps1 `
#     -SigningKeyId "kb-ai-open-release-2026" `
#     -SigningPrivateKeyPath "C:\safe-keys\kb-ai-open-release-2026.private.pem"
# ==============================================================================
param(
  [string]$SigningKeyId = $env:KB_DESKTOP_SIGN_KEY_ID,
  [string]$SigningPrivateKeyPath = $env:KB_DESKTOP_SIGN_PRIVATE_KEY,
  [switch]$UseGlobalMirrors
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Remove-Item Env:ELECTRON_SKIP_BINARY_DOWNLOAD -ErrorAction SilentlyContinue

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$DesktopDir = (Resolve-Path (Join-Path $ScriptDir "..")).Path
$RepoRoot = (Resolve-Path (Join-Path $DesktopDir "..")).Path

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  KB-口播系统 · Windows (x64) 桌面客户端一键打包" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  throw "未检测到 Node.js，请先安装 64 位 Node.js 20 或 22"
}

if ($env:CI -ne "true" -and -not $UseGlobalMirrors -and $env:KB_USE_GLOBAL_MIRRORS -ne "1") {
  if (-not $env:PIP_INDEX_URL) { $env:PIP_INDEX_URL = "https://pypi.tuna.tsinghua.edu.cn/simple" }
  if (-not $env:NPM_CONFIG_REGISTRY) { $env:NPM_CONFIG_REGISTRY = "https://registry.npmmirror.com" }
  if (-not $env:ELECTRON_MIRROR) { $env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/" }
  if (-not $env:ELECTRON_BUILDER_BINARIES_MIRROR) {
    $env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
  }
  Write-Host "[加速] 已自动启用国内 PyPI / npm / Electron 镜像源（海外网络可加 -UseGlobalMirrors）" -ForegroundColor Yellow
}

function Resolve-BasePython {
  if ($env:KB_DESKTOP_PYTHON -and (Test-Path $env:KB_DESKTOP_PYTHON)) {
    return $env:KB_DESKTOP_PYTHON
  }
  if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($ver in @("-3.12", "-3.11", "-3.10", "-3")) {
      try {
        $exe = & py $ver -c "import struct, sys; print(sys.executable if sys.version_info >= (3, 10) and struct.calcsize('P') == 8 else '')" 2>$null
        if ($exe -and (Test-Path $exe.Trim())) { return $exe.Trim() }
      } catch {}
    }
  }
  if (Get-Command python -ErrorAction SilentlyContinue) {
    $exe = & python -c "import struct, sys; print(sys.executable if sys.version_info >= (3, 10) and struct.calcsize('P') == 8 else '')" 2>$null
    if ($exe -and (Test-Path $exe.Trim())) { return $exe.Trim() }
  }
  throw "未检测到 64 位 Python 3.10+，请先安装 Python 3.11 (64-bit) 并勾选 Add to PATH"
}

$VenvDir = Join-Path $DesktopDir ".venv-build-win"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
  $BasePython = Resolve-BasePython
  Write-Host "[1/5] 创建独立 Python 构建虚拟环境 ($VenvDir)..."
  & $BasePython -m venv $VenvDir
  if ($LASTEXITCODE -ne 0) { throw "创建 Python 虚拟环境失败" }
} else {
  Write-Host "[1/5] 复用已有 Python 构建虚拟环境 ($VenvDir)..."
}

$env:PATH = "$(Join-Path $VenvDir 'Scripts');$env:PATH"

Write-Host "[依赖] 安装本机扫码发布助手所需 Python 依赖..."
& $VenvPython -m pip install --upgrade pip | Out-Null
& $VenvPython -m pip install pyinstaller playwright loguru opencv-python requests cryptography pillow "numpy<2"
if ($LASTEXITCODE -ne 0) { throw "安装 Python 打包依赖失败" }

$SocialThirdParty = Join-Path $RepoRoot "backend\libs\social_upload\third_party"
$PlaywrightDir = Join-Path $SocialThirdParty "playwright"
$ExistingWinChrome = @()
if (Test-Path $PlaywrightDir) {
  $ExistingWinChrome = @(Get-ChildItem -Path $PlaywrightDir -Recurse -Filter "chrome.exe" -ErrorAction SilentlyContinue)
}
if ($ExistingWinChrome.Count -eq 0) {
  Write-Host "[2/5] 准备内置 Playwright Chromium 浏览器运行时 ($PlaywrightDir)..."
  New-Item -ItemType Directory -Force -Path $PlaywrightDir | Out-Null
  $PrevPwPath = $env:PLAYWRIGHT_BROWSERS_PATH
  try {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PlaywrightDir
    & $VenvPython -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw "安装内置 Playwright Chromium 失败" }
  } finally {
    $env:PLAYWRIGHT_BROWSERS_PATH = $PrevPwPath
  }
} else {
  Write-Host "[2/5] 已检测到内置 Playwright Chromium 运行时 ($($ExistingWinChrome[0].FullName))"
}

$CodecChrome = Join-Path $SocialThirdParty "chromium-with-codecs\chrome.exe"
if (Test-Path $CodecChrome) {
  Write-Host "[H.264] 已检测到内置便携版 H.264 浏览器 ($CodecChrome)，将一并打入安装包" -ForegroundColor Green
} else {
  Write-Host "[提示] 未放置可选的 third_party\chromium-with-codecs\chrome.exe，安装包使用内置 Playwright Chromium（视频号预览可自动回退调用系统 Chrome 或 Edge）" -ForegroundColor DarkGray
}

Push-Location $DesktopDir
try {
  Write-Host "[3/5] 安装 Electron 与打包工具链依赖..."
  if ($env:CI -eq "true" -or -not (Test-Path (Join-Path $DesktopDir "node_modules"))) {
    if (Test-Path (Join-Path $DesktopDir "package-lock.json")) {
      & npm.cmd ci
    } else {
      & npm.cmd install
    }
    if ($LASTEXITCODE -ne 0) { throw "npm 依赖安装失败" }
  }
  $ElectronPathTxt = Join-Path $DesktopDir "node_modules\electron\path.txt"
  $ElectronExe = Join-Path $DesktopDir "node_modules\electron\dist\electron.exe"
  if (-not (Test-Path $ElectronPathTxt) -or -not (Test-Path $ElectronExe)) {
    Write-Host "[Electron] 补执行 Electron 二进制下载与解压（兼容 Node 24 Windows）..."
    & node -e "const {downloadArtifact}=require('@electron/get'); const fs=require('fs'); const path=require('path'); const edir=path.resolve('node_modules/electron'); const {version}=require(path.join(edir,'package.json')); downloadArtifact({version, artifactName:'electron', platform:'win32', arch:'x64', checksums:require(path.join(edir,'checksums.json'))}).then(z=>fs.writeFileSync(path.join(edir,'_cached_zip.txt'), z)).catch(e=>{console.error(e); process.exit(1);});"
    if ($LASTEXITCODE -ne 0) { throw "Electron 二进制包下载失败" }
    & $VenvPython -c "import shutil, zipfile; from pathlib import Path; edir=Path('node_modules/electron'); z=Path((edir/'_cached_zip.txt').read_text('utf-8').strip()); d=edir/'dist'; shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True, exist_ok=True); zipfile.ZipFile(z).extractall(d); (edir/'path.txt').write_text('electron.exe', encoding='utf-8'); (edir/'_cached_zip.txt').unlink(missing_ok=True)"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $ElectronExe)) { throw "Electron 二进制运行时解压失败" }
  }

  Write-Host "[4/5] 运行桌面客户端全套单元测试..."
  $SavedTrustMode = $env:KB_DESKTOP_UPDATE_TRUST_MODE
  $SavedRequireSigning = $env:KB_DESKTOP_REQUIRE_SIGNING
  try {
    Remove-Item Env:KB_DESKTOP_UPDATE_TRUST_MODE -ErrorAction SilentlyContinue
    Remove-Item Env:KB_DESKTOP_REQUIRE_SIGNING -ErrorAction SilentlyContinue
    & npm.cmd test
    if ($LASTEXITCODE -ne 0) { throw "桌面客户端单元测试未通过，已中止打包" }
  } finally {
    if ($null -ne $SavedTrustMode) { $env:KB_DESKTOP_UPDATE_TRUST_MODE = $SavedTrustMode }
    if ($null -ne $SavedRequireSigning) { $env:KB_DESKTOP_REQUIRE_SIGNING = $SavedRequireSigning }
  }

  Write-Host "[5/5] 开始编译并封装 Windows x64 安装包（含零隐私残留扫描）..."
  $DistDir = Join-Path $DesktopDir "dist"
  if (Test-Path $DistDir) {
    Remove-Item -Recurse -Force $DistDir
  }
  if ($env:KB_DESKTOP_REQUIRE_SIGNING -ne "1" -and -not $env:KB_DESKTOP_UPDATE_TRUST_MODE) {
    $env:KB_DESKTOP_UPDATE_TRUST_MODE = "detached_ed25519"
  }
  & npm.cmd run dist:win
  if ($LASTEXITCODE -ne 0) { throw "Windows 安装包编译失败" }

  $ExeFile = Get-ChildItem -Path $DistDir -Filter "KB-AI-Desktop-Setup-*.exe" | Select-Object -First 1
  if (-not $ExeFile) {
    throw "未在 desktop\dist\ 下找到生成的 KB-AI-Desktop-Setup-*.exe 安装包"
  }
  $LatestYml = Join-Path $DistDir "latest.yml"

  if ($SigningKeyId -and $SigningPrivateKeyPath) {
    if (-not (Test-Path $SigningPrivateKeyPath)) {
      throw "指定的离线更新私钥不存在: $SigningPrivateKeyPath"
    }
    Write-Host "[签名] 使用离线私钥 ($SigningKeyId) 对 latest.yml 执行 Ed25519 签名与完整性校验..."
    & npm.cmd run sign:update-manifest -- --metadata $LatestYml --signer "$SigningKeyId=$SigningPrivateKeyPath"
    if ($LASTEXITCODE -ne 0) { throw "latest.yml 离线签名失败" }
    & npm.cmd run verify:update-manifest -- --metadata $LatestYml --installer $ExeFile.FullName
    if ($LASTEXITCODE -ne 0) { throw "latest.yml 离线签名校验失败" }
  }

  $ExeHash = (Get-FileHash -Algorithm SHA256 -Path $ExeFile.FullName).Hash.ToLowerInvariant()
  $ExeSizeMB = [math]::Round($ExeFile.Length / 1MB, 1)

  Write-Host ""
  Write-Host "[完成] Windows 桌面客户端打包成功！" -ForegroundColor Green
  Write-Host "   安装包路径: $($ExeFile.FullName)"
  Write-Host "   文件大小  : $ExeSizeMB MB"
  Write-Host "   SHA256    : $ExeHash"
  Write-Host ""
  Write-Host "[服务端挂载] 开启网页右上角 PC桌面版 一键下载：" -ForegroundColor Cyan
  Write-Host "   将 $($ExeFile.Name)（以及同目录的 .blockmap 与 latest.yml）放入服务器项目目录的"
  Write-Host "   ./models/desktop/update/ 下，然后执行 ./start_server.sh restart 即可自动识别挂载"
} finally {
  Pop-Location
}
