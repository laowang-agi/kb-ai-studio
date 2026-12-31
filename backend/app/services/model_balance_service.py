"""Administrator model-provider balance queries.

Only the server's shared credentials are considered here.  In particular, a
DeepSeek key is sent to the official balance endpoint only when the currently
configured text Base URL also belongs to ``api.deepseek.com``.  This prevents a
key intended for an OpenAI-compatible proxy from ever being disclosed to a
different provider.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import re
import threading
import time
from typing import Any
from urllib.parse import urlparse

import requests

from app.settings import settings


DEEPSEEK_BALANCE_URL = "https://api.deepseek.com/user/balance"
DEEPSEEK_CONSOLE_URL = "https://platform.deepseek.com/usage"
YOUYUN_CONSOLE_URL = "https://console.compshare.cn"
BALANCE_CACHE_TTL_SECONDS = 60
_DECIMAL_AMOUNT_PATTERN = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _server_deepseek_api_key() -> str:
    """Return only the shared server credential, never a request user's key."""

    return str(
        getattr(settings, "SERVER_DEEPSEEK_API_KEY", "")
        or getattr(settings, "DEEPSEEK_API_KEY", "")
        or ""
    ).strip()


def _server_youyun_api_key() -> str:
    """Return only the shared server credential for configuration status."""

    return str(
        getattr(settings, "SERVER_YOUYUN_API_KEY", "")
        or getattr(settings, "YOUYUN_API_KEY", "")
        or ""
    ).strip()


def _is_official_deepseek_base_url(base_url: str) -> bool:
    try:
        return (urlparse(str(base_url or "").strip()).hostname or "").lower() == "api.deepseek.com"
    except ValueError:
        return False


def _safe_amount(value: Any) -> str:
    """Normalize fixed-decimal amounts without accepting non-finite values."""

    if isinstance(value, bool) or value is None or isinstance(value, (dict, list, tuple, set)):
        raise ValueError("invalid balance amount")
    normalized = str(value).strip()
    if not _DECIMAL_AMOUNT_PATTERN.fullmatch(normalized):
        raise ValueError("invalid balance amount")
    return normalized


class ModelBalanceService:
    """Fetch and briefly cache a secret-free balance overview."""

    def __init__(self, *, timeout_seconds: float = 10.0) -> None:
        self._timeout_seconds = timeout_seconds
        self._cache_lock = threading.Lock()
        self._cached_response: dict[str, Any] | None = None
        self._cached_at_monotonic = 0.0
        self._cached_config_signature = ""

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cached_response = None
            self._cached_at_monotonic = 0.0
            self._cached_config_signature = ""

    def get_balances(self, *, force_refresh: bool = False) -> dict[str, Any]:
        """Return all provider states; one provider failure never fails the aggregate."""

        with self._cache_lock:
            now_monotonic = time.monotonic()
            signature = self._config_signature()
            cache_is_fresh = (
                self._cached_response is not None
                and signature == self._cached_config_signature
                and now_monotonic - self._cached_at_monotonic < BALANCE_CACHE_TTL_SECONDS
            )
            if cache_is_fresh and not force_refresh:
                cached = deepcopy(self._cached_response)
                cached["cached"] = True
                return cached

            checked_at = _utc_now()
            providers = [
                self._query_deepseek(checked_at),
                self._youyun_status(checked_at),
            ]
            response = {
                "checked_at": checked_at,
                "cached": False,
                "providers": providers,
            }
            self._cached_response = deepcopy(response)
            self._cached_at_monotonic = time.monotonic()
            self._cached_config_signature = signature
            return response

    @staticmethod
    def _config_signature() -> str:
        """Hash the effective config so cache metadata never retains raw credentials."""

        values = (
            _server_deepseek_api_key(),
            str(getattr(settings, "DEEPSEEK_BASE_URL", "") or ""),
            str(getattr(settings, "DEFAULT_TEXT_MODEL", "") or ""),
            _server_youyun_api_key(),
            str(getattr(settings, "YOUYUN_VISION_BASE_URL", "") or ""),
            str(getattr(settings, "YOUYUN_VISION_MODEL", "") or ""),
        )
        return hashlib.sha256("\0".join(values).encode("utf-8")).hexdigest()

    def _query_deepseek(self, checked_at: str) -> dict[str, Any]:
        api_key = _server_deepseek_api_key()
        base_url = str(getattr(settings, "DEEPSEEK_BASE_URL", "") or "").strip()
        model = str(getattr(settings, "DEFAULT_TEXT_MODEL", "") or "").strip()
        base = {
            "provider": "deepseek",
            "provider_name": "DeepSeek",
            "kind": "text",
            "model": model,
            "configured": bool(api_key),
            "balance_query_supported": True,
            "is_available": None,
            "balances": [],
            "checked_at": checked_at,
            "console_url": DEEPSEEK_CONSOLE_URL,
        }
        if not api_key:
            return {
                **base,
                "status": "unconfigured",
                "message": "服务器尚未配置 DeepSeek 公共 API Key。",
            }
        if not _is_official_deepseek_base_url(base_url):
            return {
                **base,
                "balance_query_supported": False,
                "status": "unsupported",
                "message": "当前文本模型使用自定义代理，无法安全查询 DeepSeek 官方余额。",
            }

        try:
            response = requests.get(
                DEEPSEEK_BALANCE_URL,
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {api_key}",
                },
                timeout=self._timeout_seconds,
                allow_redirects=False,
            )
        except requests.RequestException:
            return {
                **base,
                "status": "error",
                "message": "DeepSeek 余额服务暂时无法连接，请稍后重试。",
            }
        except Exception:
            # Test doubles and alternate HTTP transports can raise errors that
            # are not requests subclasses.  Never relay those raw messages.
            return {
                **base,
                "status": "error",
                "message": "DeepSeek 余额查询失败，请稍后重试。",
            }

        status_code = int(getattr(response, "status_code", 0) or 0)
        if status_code != 200:
            return {
                **base,
                "status": "error",
                "message": self._deepseek_http_error_message(status_code),
            }

        try:
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("is_available"), bool):
                raise ValueError("invalid DeepSeek balance response")
            raw_balances = payload.get("balance_infos")
            if not isinstance(raw_balances, list) or not raw_balances:
                raise ValueError("invalid DeepSeek balance list")
            balances = []
            for item in raw_balances:
                if not isinstance(item, dict):
                    raise ValueError("invalid DeepSeek balance item")
                currency = str(item.get("currency") or "").strip()
                if not currency:
                    raise ValueError("missing balance currency")
                balances.append(
                    {
                        "currency": currency,
                        "total_balance": _safe_amount(item.get("total_balance")),
                        "granted_balance": _safe_amount(item.get("granted_balance")),
                        "topped_up_balance": _safe_amount(item.get("topped_up_balance")),
                    }
                )
            return {
                **base,
                "status": "ok",
                "is_available": payload["is_available"],
                "balances": balances,
                "message": "DeepSeek 余额查询成功。",
            }
        except Exception:
            return {
                **base,
                "status": "error",
                "message": "DeepSeek 返回了无法识别的余额数据，请稍后重试。",
            }

    @staticmethod
    def _deepseek_http_error_message(status_code: int) -> str:
        if status_code == 401:
            return "DeepSeek 余额查询认证失败，请检查服务器公共 API Key。"
        if status_code == 402:
            return "DeepSeek 账户余额不足或存在账单问题，请前往官方控制台查看。"
        if status_code == 403:
            return "DeepSeek 拒绝了余额查询，请检查账户权限或账单状态。"
        if status_code == 429:
            return "DeepSeek 余额查询过于频繁，请稍后重试。"
        if 500 <= status_code <= 599:
            return "DeepSeek 余额服务暂时不可用，请稍后重试。"
        return "DeepSeek 余额查询失败，请前往官方控制台检查账户状态。"

    @staticmethod
    def _youyun_status(checked_at: str) -> dict[str, Any]:
        configured = bool(_server_youyun_api_key())
        return {
            "provider": "youyun",
            "provider_name": "优云智算",
            "kind": "vision",
            "model": str(getattr(settings, "YOUYUN_VISION_MODEL", "") or "").strip(),
            "configured": configured,
            "balance_query_supported": False,
            "status": "unsupported",
            "is_available": None,
            "balances": [],
            "message": "优云智算暂未提供公开余额查询接口，请前往官方控制台查看。",
            "checked_at": checked_at,
            "console_url": YOUYUN_CONSOLE_URL,
        }


model_balance_service = ModelBalanceService()
