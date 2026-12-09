import sys
from pathlib import Path
from typing import List, Optional

# 添加项目根目录到路径
_current_dir = Path(__file__).parent.parent.parent
if str(_current_dir) not in sys.path:
    sys.path.insert(0, str(_current_dir))

from social_upload.browser_runtime import (
    configure_playwright_browser_path,
    get_browser_launch_options,
    normalize_platform,
    resolve_browser_executable,
    resolve_social_upload_resource,
)
from social_upload.conf import USE_SYSTEM_BROWSER, LOCAL_CHROME_PATH

SOCIAL_MEDIA_DOUYIN = "douyin"
SOCIAL_MEDIA_TENCENT = "tencent"
SOCIAL_MEDIA_TIKTOK = "tiktok"
SOCIAL_MEDIA_BILIBILI = "bilibili"
SOCIAL_MEDIA_KUAISHOU = "kuaishou"

PERMISSION_BLOCKER_SCRIPT = """
(() => {
  const deniedState = { state: 'denied', onchange: null };
  const originalQuery = navigator.permissions && navigator.permissions.query
    ? navigator.permissions.query.bind(navigator.permissions)
    : null;

  if (originalQuery) {
    navigator.permissions.query = (parameters) => {
      const name = parameters && parameters.name;
      if (name === 'geolocation' || name === 'notifications') {
        return Promise.resolve({ ...deniedState, name });
      }
      return originalQuery(parameters);
    };
  }

  const permissionError = { code: 1, message: 'Blocked by automation' };
  const geolocation = {
    getCurrentPosition: (_success, error) => {
      if (typeof error === 'function') {
        error(permissionError);
      }
    },
    watchPosition: (_success, error) => {
      if (typeof error === 'function') {
        error(permissionError);
      }
      return 0;
    },
    clearWatch: () => {},
  };

  Object.defineProperty(navigator, 'geolocation', {
    configurable: true,
    value: geolocation,
  });

  if (typeof Notification !== 'undefined') {
    try {
      Object.defineProperty(Notification, 'permission', {
        configurable: true,
        value: 'denied',
      });
    } catch (error) {
      void error;
    }

    if (typeof Notification.requestPermission === 'function') {
      Notification.requestPermission = () => Promise.resolve('denied');
    }
  }
})();
"""


def get_supported_social_media() -> List[str]:
    return [
        SOCIAL_MEDIA_DOUYIN,
        SOCIAL_MEDIA_TENCENT,
        SOCIAL_MEDIA_TIKTOK,
        SOCIAL_MEDIA_BILIBILI,
        SOCIAL_MEDIA_KUAISHOU,
    ]


def get_cli_action() -> List[str]:
    return ["upload", "login", "watch"]


async def set_init_script(context):
    stealth_js_path = resolve_social_upload_resource("su_utils", "stealth.min.js")
    await context.add_init_script(path=stealth_js_path)
    await context.add_init_script(script=PERMISSION_BLOCKER_SCRIPT)
    return context


async def launch_chromium_with_codecs(playwright, headless: bool = False, executable_path: Optional[str] = None):
    """
    Prefer launching with system Chrome/Edge for proprietary codecs (H.264) and stable media playback.
    Falls back to bundled Chromium if neither is available.
    """
    launch_args = [
        "--autoplay-policy=no-user-gesture-required",
        "--enable-gpu",
        "--ignore-gpu-blocklist",
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--deny-permission-prompts",
        "--disable-geolocation",
        "--disable-notifications",
        "--mute-audio",
        "--lang=zh-CN",
    ]

    configure_playwright_browser_path()
    platform = normalize_platform()

    async def launch_browser(*, resolve_executable: bool = False, **overrides):
        explicit = overrides.pop("executable_path", None)
        options = get_browser_launch_options(
            headless=headless,
            explicit_path=explicit,
            platform=platform,
            resolve_executable=resolve_executable,
            args=launch_args,
            **overrides,
        )
        return await playwright.chromium.launch(**options)

    # Bundled/runtime mode is the desktop default. Windows keeps using the
    # codec-enabled portable Chrome; macOS prefers packaged Playwright Chromium
    # and only then falls back to an installed Chrome.
    if not USE_SYSTEM_BROWSER:
        configured_path = executable_path or (None if headless else LOCAL_CHROME_PATH)
        resolved = resolve_browser_executable(
            explicit_path=configured_path,
            platform=platform,
            # Preserve the existing Windows split: background cookie checks use
            # Playwright Chromium, while headed publishing uses codec Chrome.
            prefer_playwright=platform == "darwin" or headless,
            allow_system_fallback=platform == "darwin",
        )
        if resolved:
            try:
                print(f"[launch] Using resolved browser: {resolved}")
                browser = await launch_browser(
                    resolve_executable=True,
                    executable_path=str(resolved),
                )
                try:
                    context = await browser.new_context()
                    await context.close()
                    print(f"[launch] Browser ready: {resolved}")
                except Exception as e:
                    print(f"[launch] Browser probe failed: {e}")
                return browser
            except Exception as e:
                print(f"[launch] resolved executable failed {resolved}: {e}")

        if platform == "darwin":
            try:
                print("[launch] Packaged Chromium unavailable; trying system Chrome on macOS...")
                return await launch_browser(
                    channel="chrome",
                )
            except Exception as e:
                print(f"[launch] macOS system Chrome failed: {e}")

        print("[launch] Forcing bundled Chromium (no system browser). H.264 may be unavailable.")
        return await launch_browser()

    # 1) Explicit executable path wins
    try:
        if executable_path and executable_path.strip():
            return await launch_browser(
                resolve_executable=True,
                executable_path=executable_path,
            )
    except Exception as e:
        print(f"[launch] executable_path failed: {e}")

    # 2) Try installed Chrome
    try:
        print("[launch] 尝试启动系统 Chrome...")
        browser = await launch_browser(
            channel="chrome",
        )
        print("[launch] ✅ 成功启动系统 Chrome (支持 H.264)")
        return browser
    except Exception as e:
        print(f"[launch] ❌ 系统 Chrome 启动失败: {e}")

    # 3) Edge is a Windows-only fallback.
    if platform == "win32":
        try:
            print("[launch] 尝试启动系统 Edge...")
            browser = await launch_browser(
                channel="msedge",
            )
            print("[launch] ✅ 成功启动系统 Edge (支持 H.264)")
            return browser
        except Exception as e:
            print(f"[launch] ❌ 系统 Edge 启动失败: {e}")

    # 4) Fallback to bundled Chromium (may lack H.264)
    print("[launch] ⚠️  警告: 回退到开源 Chromium，不支持 H.264!")
    print("[launch] ⚠️  视频号上传可能会失败!")
    print("[launch] 💡 建议: 安装 Chrome 或 Edge 浏览器")
    return await launch_browser()
