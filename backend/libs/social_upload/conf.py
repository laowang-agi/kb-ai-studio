"""
配置文件 - 视频发布模块
"""
from pathlib import Path

from social_upload.browser_runtime import (
    get_default_local_browser_path,
    get_playwright_browser_dir,
    get_runtime_base_dir,
)

# 项目根目录（backend/libs/social_upload的父目录的父目录）
BASE_DIR = Path(__file__).parent.parent.parent
RUNTIME_BASE_DIR = get_runtime_base_dir(default_dir=BASE_DIR)

# 浏览器配置
USE_SYSTEM_BROWSER = False  # 使用项目内置浏览器

# 本地Chrome路径（带H.264 codecs）
LOCAL_CHROME_PATH = get_default_local_browser_path()

# Playwright浏览器目录
PLAYWRIGHT_BROWSER_DIR = get_playwright_browser_dir()

# Cookie存储目录
COOKIES_DIR = BASE_DIR / "libs" / "social_upload" / "cookies"

# 小红书服务器（如果需要）
XHS_SERVER = None
