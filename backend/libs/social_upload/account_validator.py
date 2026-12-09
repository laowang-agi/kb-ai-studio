"""
账号验证模块
验证已保存账号的 cookie 是否仍然有效
"""
import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

# 添加项目根目录到路径
_current_dir = Path(__file__).parent.parent
if str(_current_dir) not in sys.path:
    sys.path.insert(0, str(_current_dir))

from social_upload.conf import BASE_DIR
from social_upload.su_utils.base_social_media import set_init_script, launch_chromium_with_codecs
from social_upload.login_handlers import get_browser_launch_options, validate_login_candidate

# 平台类型映射（支持中英文）
PLATFORM_TYPE_MAP = {
    "小红书": 1,
    "xhs": 1,
    "视频号": 2,
    "tencent": 2,
    "抖音": 3,
    "douyin": 3,
    "快手": 4,
    "kuaishou": 4,
}

PLATFORM_NAME_MAP = {
    "xhs": "小红书",
    "tencent": "视频号",
    "douyin": "抖音",
    "kuaishou": "快手",
    1: "小红书",
    2: "视频号",
    3: "抖音",
    4: "快手",
}


async def _validate_account_with_shared_probe(account_file, platform_key: str, preview: bool = False) -> bool:
    """Validate a saved state through the same protected-page proof as login."""

    platform_name = PLATFORM_NAME_MAP.get(platform_key, platform_key)
    try:
        async with async_playwright() as playwright:
            launch_kwargs = {}
            if platform_key in {"kuaishou", "tencent"}:
                launch_kwargs["args"] = ["--lang=en-GB"]
            options = get_browser_launch_options(headless=not preview, **launch_kwargs)
            browser = await playwright.chromium.launch(**options)
            context = None
            try:
                context = await browser.new_context(storage_state=str(account_file))
                context = await set_init_script(context)
                valid = await validate_login_candidate(context, platform_key)
                print(f"[{platform_name}验证] cookie {'有效' if valid else '失效'}")
                return valid
            finally:
                if context is not None:
                    try:
                        await context.close()
                    except Exception:
                        pass
                try:
                    await browser.close()
                except Exception:
                    pass
    except Exception as exc:
        # Launch, navigation and DOM errors are not authentication evidence.
        print(f"[{platform_name}验证] 验证失败: {exc}")
        return False


async def cookie_auth_douyin(account_file, preview: bool = False):
    """验证抖音 cookie"""
    return await _validate_account_with_shared_probe(account_file, "douyin", preview)


async def cookie_auth_tencent(account_file, preview: bool = False):
    """验证视频号 cookie"""
    return await _validate_account_with_shared_probe(account_file, "tencent", preview)


async def cookie_auth_kuaishou(account_file, preview: bool = False):
    """验证快手 cookie"""
    return await _validate_account_with_shared_probe(account_file, "kuaishou", preview)


async def cookie_auth_xhs(account_file, preview: bool = False):
    """验证小红书 cookie"""
    return await _validate_account_with_shared_probe(account_file, "xhs", preview)


async def check_cookie(platform_type: int, cookie_file: Path, preview: bool = False):
    """
    验证 cookie 是否有效
    
    Args:
        platform_type: 平台类型 (1=小红书, 2=视频号, 3=抖音, 4=快手)
        cookie_file: cookie 文件路径
        preview: 是否显示浏览器预览
    
    Returns:
        bool: cookie 是否有效
    """
    if platform_type == 1:
        return await cookie_auth_xhs(cookie_file, preview)
    elif platform_type == 2:
        return await cookie_auth_tencent(cookie_file, preview)
    elif platform_type == 3:
        return await cookie_auth_douyin(cookie_file, preview)
    elif platform_type == 4:
        return await cookie_auth_kuaishou(cookie_file, preview)
    else:
        return False


async def validate_all_accounts(preview: bool = False):
    """
    验证所有账号的 cookie 是否有效
    
    Args:
        preview: 是否显示浏览器预览
    
    Returns:
        list: 账号验证结果列表，每个元素为 (account_id, is_valid)
    """
    from social_upload.account_manager import _load_accounts_config, _save_accounts_config
    
    print("\n[账号验证] 开始验证所有账号...")
    config = _load_accounts_config()
    accounts = config.get("accounts", [])
    
    results = []
    
    for account in accounts:
        account_id = account.get("id")
        platform = account.get("platform")
        account_name = account.get("account_name") or account.get("name")  # 兼容两种字段名
        cookie_file = account.get("cookie_file")
        
        platform_type = PLATFORM_TYPE_MAP.get(platform)
        if not platform_type:
            print(f"[账号验证] 跳过未知平台: {platform}")
            results.append((account_id, False))
            continue
        
        # 获取平台中文名称
        platform_display = PLATFORM_NAME_MAP.get(platform, platform)
        
        # 构建 cookie 文件完整路径
        cookie_path = Path(BASE_DIR) / "social_upload" / "cookies" / cookie_file
        
        if not cookie_path.exists():
            print(f"[账号验证] [{platform_display}] {account_name}: Cookie文件不存在")
            results.append((account_id, False))
            account["status"] = "失效"
            continue
        
        print(f"[账号验证] 正在验证 [{platform_display}] {account_name}...")
        
        try:
            # 直接调用异步函数（因为 validate_all_accounts 本身就是异步的）
            is_valid = await check_cookie(platform_type, cookie_path, preview)
            
            # 更新账号状态
            account["status"] = "正常" if is_valid else "失效"
            results.append((account_id, is_valid))
            
            print(f"[账号验证] [{platform_display}] {account_name}: {'正常' if is_valid else '失效'}")
        except Exception as e:
            print(f"[账号验证] [{platform_display}] {account_name}: 验证失败 - {e}")
            import traceback
            print(traceback.format_exc())
            account["status"] = "失效"
            results.append((account_id, False))
    
    # 保存更新后的状态
    _save_accounts_config(config)
    
    print(f"\n[账号验证] 验证完成！有效账号: {sum(1 for _, valid in results if valid)}/{len(results)}")
    
    return results

