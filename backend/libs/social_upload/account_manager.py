"""
账号管理模块
负责账号登录、Cookie存储、账号验证
"""
import json
import asyncio
import uuid
from pathlib import Path
from typing import Optional, List, Dict
from datetime import datetime

from social_upload.browser_runtime import (
    get_default_local_browser_path,
    get_playwright_browser_dir,
    get_runtime_base_dir,
)

# 项目根目录
BASE_DIR = Path(__file__).parent
RUNTIME_BASE_DIR = get_runtime_base_dir(default_dir=BASE_DIR)

# 浏览器配置（使用相对路径，不用环境变量）
LOCAL_CHROME_PATH = get_default_local_browser_path()
PLAYWRIGHT_BROWSER_DIR = get_playwright_browser_dir()

# Cookie存放目录
COOKIES_DIR = RUNTIME_BASE_DIR / "cookies"
COOKIES_DIR.mkdir(parents=True, exist_ok=True)

# 账号配置文件（JSON格式，不用数据库）
ACCOUNTS_CONFIG_FILE = RUNTIME_BASE_DIR / "accounts.json"


def _load_accounts_config() -> Dict:
    """加载账号配置"""
    if ACCOUNTS_CONFIG_FILE.exists():
        try:
            with open(ACCOUNTS_CONFIG_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
        except:
            return {"accounts": []}
    return {"accounts": []}


def _save_accounts_config(config: Dict):
    """保存账号配置"""
    ACCOUNTS_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(ACCOUNTS_CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


def get_all_accounts() -> List[List]:
    """
    获取所有账号列表
    
    Returns:
        List[List]: [[平台, 账号名, 状态, ID], ...]
    """
    config = _load_accounts_config()
    accounts = config.get("accounts", [])
    
    result = []
    for acc in accounts:
        platform_name = {
            'douyin': '抖音',
            'kuaishou': '快手',
            'xhs': '小红书',
            'tencent': '视频号'
        }.get(acc['platform'], acc['platform'])
        
        # 获取状态（兼容数字和字符串格式）
        status = acc.get('status', 0)
        if isinstance(status, str):
            # 字符串格式（验证后的状态）
            status_text = status
        else:
            # 数字格式（旧格式）
            status_text = {
                0: '未验证',
                1: '正常',
                2: '失效'
            }.get(status, '未知')
        
        result.append([
            platform_name, 
            acc['account_name'], 
            status_text,
            acc['id']  # 添加ID列
        ])
    
    return result


async def login_account(platform: str, account_name: str) -> tuple[bool, str]:
    """
    登录账号
    
    Args:
        platform: 平台标识 (抖音/快手/小红书/视频号)
        account_name: 账号备注名
    
    Returns:
        tuple[bool, str]: (是否成功, 消息)
    """
    platform_map = {
        '抖音': 'douyin',
        '快手': 'kuaishou',
        '小红书': 'xhs',
        '视频号': 'tencent'
    }
    
    platform_key = platform_map.get(platform)
    if not platform_key:
        return False, f"不支持的平台: {platform}"
    
    # 检查账号名称是否已存在
    config = _load_accounts_config()
    existing_accounts = config.get("accounts", [])
    for acc in existing_accounts:
        if acc['account_name'] == account_name:
            return False, f"账号名称 '{account_name}' 已存在，请使用其他名称"
    
    try:
        # 生成Cookie文件名
        account_id = str(uuid.uuid4())[:8]
        cookie_file = f"{platform_key}_{account_id}.json"
        cookie_path = COOKIES_DIR / cookie_file
        
        # 根据平台调用不同的登录逻辑
        if platform_key == 'douyin':
            from social_upload.login_handlers import douyin_login
            success = await douyin_login(str(cookie_path))
        elif platform_key == 'kuaishou':
            from social_upload.login_handlers import kuaishou_login
            success = await kuaishou_login(str(cookie_path))
        elif platform_key == 'xhs':
            from social_upload.login_handlers import xhs_login
            success = await xhs_login(str(cookie_path))
        elif platform_key == 'tencent':
            from social_upload.login_handlers import tencent_login
            success = await tencent_login(str(cookie_path))
        else:
            return False, f"平台 {platform} 登录功能开发中"
        
        if success:
            # 保存到配置文件（重新加载以防止并发问题）
            config = _load_accounts_config()
            new_account = {
                "id": account_id,
                "platform": platform_key,
                "account_name": account_name,
                "cookie_file": cookie_file,
                "status": "未验证",  # 登录成功，但未验证
                "create_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            }
            config["accounts"].append(new_account)
            _save_accounts_config(config)
            
            return True, f"账号 {account_name} 登录成功！"
        else:
            # 登录失败，删除Cookie文件
            if cookie_path.exists():
                cookie_path.unlink()
            return False, f"账号 {account_name} 登录失败"
    
    except Exception as e:
        return False, f"登录失败：{str(e)}"


def delete_account(account_id: str) -> tuple[bool, str]:
    """
    删除账号
    
    Args:
        account_id: 账号ID
    
    Returns:
        tuple[bool, str]: (是否成功, 消息)
    """
    try:
        config = _load_accounts_config()
        accounts = config.get("accounts", [])
        
        # 查找账号
        account_to_delete = None
        for acc in accounts:
            if acc['id'] == account_id:
                account_to_delete = acc
                break
        
        if account_to_delete:
            # 删除Cookie文件
            cookie_file = COOKIES_DIR / account_to_delete['cookie_file']
            if cookie_file.exists():
                cookie_file.unlink()
            
            # 从配置中移除
            accounts.remove(account_to_delete)
            config["accounts"] = accounts
            _save_accounts_config(config)
            
            return True, "账号已删除"
        else:
            return False, "账号不存在"
    
    except Exception as e:
        return False, f"删除失败：{str(e)}"


def get_account_cookie(platform: str, account_name: str) -> Optional[str]:
    """
    获取账号Cookie文件路径
    
    Args:
        platform: 平台标识
        account_name: 账号名称
    
    Returns:
        Cookie文件完整路径，如果不存在返回None
    """
    config = _load_accounts_config()
    accounts = config.get("accounts", [])
    
    for acc in accounts:
        if acc['platform'] == platform and acc['account_name'] == account_name:
            cookie_path = COOKIES_DIR / acc['cookie_file']
            if cookie_path.exists():
                return str(cookie_path)
    
    return None


def clear_all_accounts() -> tuple[bool, str]:
    """
    清空所有账号
    
    Returns:
        tuple[bool, str]: (是否成功, 消息)
    """
    try:
        config = _load_accounts_config()
        accounts = config.get("accounts", [])
        
        # 删除所有Cookie文件
        for acc in accounts:
            cookie_file = COOKIES_DIR / acc['cookie_file']
            if cookie_file.exists():
                cookie_file.unlink()
        
        # 清空配置
        config["accounts"] = []
        _save_accounts_config(config)
        
        return True, f"已清空所有账号（共{len(accounts)}个）"
    
    except Exception as e:
        return False, f"清空失败：{str(e)}"


def get_account_by_id(account_id: str) -> Optional[Dict]:
    """
    根据ID获取账号信息
    
    Args:
        account_id: 账号ID
    
    Returns:
        账号信息字典，如果不存在返回None
    """
    config = _load_accounts_config()
    accounts = config.get("accounts", [])
    
    for acc in accounts:
        if acc['id'] == account_id:
            return acc
    
    return None
