"""抖音 Web 会话凭证池（Argus 风控需要的 ``ttwid`` + ``UIFID``）。

为什么需要它
------------
``/aweme/v1/web/*`` 的 Argus 网关要求请求携带一个**真实浏览器会话**产生的
``uifid``，并且该 ``uifid`` 必须与同一次会话的 ``ttwid`` 配对：

* 随机伪造的 ``uifid`` 会被判 ``Validate Error``（实测）；
* 换一个新的 ``ttwid`` 搭配旧 ``uifid`` 会得到 HTTP 200 但**空 body**（实测）。

但生成 ``uifid`` 的是 secsdk（JS），纯 HTTP 拿不到，因此这里保留**唯一**一处
浏览器依赖：低频地用无头 Chromium 打开一次抖音页面，把会话 cookie 取回来缓存
到数据库。之后每一次抓取都走纯 HTTP + 纯 Python 签名，不需要浏览器。

刷新策略
--------
* 启动后首次使用时铸造；
* 缓存超过 TTL（默认 12 小时）时后台重铸；
* 抓取遇到 403 / 空 body 时由调用方 ``invalidate_credentials()`` 立即作废，
  下一次调用重新铸造并重试一次。

存储
----
SQLite 表 ``douyin_web_credentials``，cookie 串及重复保存的 ``ttwid`` 字段
复用本项目 ``sensitive_crypto``（Fernet，``APP_ENCRYPTION_KEY``）加密。
本地未配置密钥时沿用现有发布账号的明文回退行为，生产必须配置密钥。
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.core.sensitive_crypto import decrypt_sensitive_text, encrypt_sensitive_text
from app.core.local_db import get_connection

CREDENTIAL_SCOPE = "douyin_web"

DEFAULT_TTL_SECONDS = 12 * 60 * 60
DEFAULT_MINT_TIMEOUT_MS = 45_000
DEFAULT_PAGE_SETTLE_MS = 9_000

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)

# 铸造时打开的页面。用公开主页而不是首页：主页一定会初始化 Argus 并写入 UIFID。
MINT_TARGET_URL = "https://www.douyin.com/"
MINT_FALLBACK_URL = "https://www.douyin.com/"

# 需要保留的会话 cookie（其余不落库，减小敏感面）
_KEEP_COOKIE_NAMES = (
    "ttwid",
    "UIFID",
    "UIFID_TEMP",
    "s_v_web_id",
    "odin_tt",
    "__ac_nonce",
    "__ac_signature",
)

_TABLE_READY = False
_TABLE_LOCK = threading.Lock()
_MINT_LOCK = threading.Lock()


class DouyinCredentialError(RuntimeError):
    """凭证铸造或读取失败。"""


@dataclass(frozen=True)
class DouyinCredentials:
    """一次抓取所需的会话凭证快照。"""

    cookie_header: str
    uifid: str
    ttwid: str
    minted_at: str
    source: str = "cache"

    @property
    def usable(self) -> bool:
        return bool(self.uifid and self.ttwid)


def _env_bool(name: str, default: bool) -> bool:
    raw = str(os.getenv(name, "") or "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = str(os.getenv(name, "") or "").strip()
    if not raw:
        return default
    try:
        return max(int(raw), minimum)
    except ValueError:
        return default


def credentials_enabled() -> bool:
    return _env_bool("APP_DOUYIN_CREDENTIAL_ENABLED", True)


def _ttl_seconds() -> int:
    return _env_int("APP_DOUYIN_CREDENTIAL_TTL_SECONDS", DEFAULT_TTL_SECONDS, minimum=60)


def _mint_timeout_ms() -> int:
    return _env_int("APP_DOUYIN_CREDENTIAL_MINT_TIMEOUT_MS", DEFAULT_MINT_TIMEOUT_MS, minimum=5_000)


def _page_settle_ms() -> int:
    return _env_int("APP_DOUYIN_CREDENTIAL_SETTLE_MS", DEFAULT_PAGE_SETTLE_MS, minimum=1_000)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


# --------------------------------------------------------------------------- #
# 存储
# --------------------------------------------------------------------------- #
def _ensure_table() -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    with _TABLE_LOCK:
        if _TABLE_READY:
            return
        with get_connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS douyin_web_credentials (
                    scope TEXT PRIMARY KEY,
                    cookie_cipher TEXT NOT NULL DEFAULT '',
                    uifid TEXT NOT NULL DEFAULT '',
                    ttwid TEXT NOT NULL DEFAULT '',
                    minted_at TEXT NOT NULL DEFAULT '',
                    last_ok_at TEXT NOT NULL DEFAULT '',
                    failure_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS douyin_web_credential_leases (
                    scope TEXT PRIMARY KEY,
                    lease_token TEXT NOT NULL,
                    expires_at INTEGER NOT NULL
                )
                """
            )
        _TABLE_READY = True


def _read_row() -> dict[str, Any] | None:
    _ensure_table()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT scope, cookie_cipher, uifid, ttwid, minted_at, last_ok_at,
                   failure_count, last_error, created_at, updated_at
            FROM douyin_web_credentials WHERE scope = ?
            """,
            (CREDENTIAL_SCOPE,),
        ).fetchone()
    return dict(row) if row else None


def _write_credentials(
    cookies: dict[str, str], *, uifid: str, ttwid: str, lease_token: str = ""
) -> bool:
    _ensure_table()
    payload = json.dumps(cookies, ensure_ascii=False)
    now = _now_iso()
    with get_connection() as conn:
        lease_condition = ""
        parameters: tuple[Any, ...] = (
            CREDENTIAL_SCOPE, encrypt_sensitive_text(payload), uifid, encrypt_sensitive_text(ttwid), now, now, now
        )
        if lease_token:
            lease_condition = """
                WHERE EXISTS (
                    SELECT 1 FROM douyin_web_credential_leases
                    WHERE scope = ? AND lease_token = ? AND expires_at > ?
                )
            """
            parameters += (CREDENTIAL_SCOPE, lease_token, int(time.time()))
        result = conn.execute(
            f"""
            INSERT INTO douyin_web_credentials
                (scope, cookie_cipher, uifid, ttwid, minted_at, last_ok_at,
                 failure_count, last_error, created_at, updated_at)
            SELECT ?, ?, ?, ?, ?, '', 0, '', ?, ?
            {lease_condition or 'WHERE 1 = 1'}
            ON CONFLICT(scope) DO UPDATE SET
                cookie_cipher = excluded.cookie_cipher,
                uifid = excluded.uifid,
                ttwid = excluded.ttwid,
                minted_at = excluded.minted_at,
                last_ok_at = '',
                failure_count = 0,
                last_error = '',
                updated_at = excluded.updated_at
            """,
            parameters,
        )
        return result.rowcount == 1


def _decode_cookies(row: dict[str, Any]) -> dict[str, str]:
    raw = str(row.get("cookie_cipher") or "")
    if not raw:
        return {}
    try:
        plain = decrypt_sensitive_text(raw)
    except RuntimeError as exc:  # 密钥缺失或更换
        raise DouyinCredentialError(f"凭据无法解密：{exc}") from exc
    try:
        value = json.loads(plain or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if str(k) and str(v)}


def _filter_cookies(cookies: dict[str, Any]) -> dict[str, str]:
    """只保留白名单内的会话 cookie（落库与请求头共用）。"""
    return {
        str(name): str(value).strip()
        for name, value in dict(cookies or {}).items()
        if str(name) in _KEEP_COOKIE_NAMES and str(value or "").strip()
    }


def _cookie_header_from(cookies: dict[str, str]) -> str:
    return "; ".join(f"{name}={cookies[name]}" for name in _KEEP_COOKIE_NAMES if cookies.get(name))


def _pick_uifid(cookies: dict[str, str]) -> str:
    return str(cookies.get("UIFID") or cookies.get("UIFID_TEMP") or "").strip()


def _row_is_fresh(row: dict[str, Any]) -> bool:
    minted_at = str(row.get("minted_at") or "")
    if not minted_at:
        return False
    try:
        minted = datetime.fromisoformat(minted_at)
    except ValueError:
        return False
    return (datetime.now() - minted).total_seconds() < _ttl_seconds()


def _credentials_from_row(row: dict[str, Any], *, source: str) -> DouyinCredentials:
    cookies = _decode_cookies(row)
    return DouyinCredentials(
        cookie_header=_cookie_header_from(cookies),
        uifid=_pick_uifid(cookies),
        ttwid=str(cookies.get("ttwid") or ""),
        minted_at=str(row.get("minted_at") or ""),
        source=source,
    )


def _reusable_credentials(row: dict[str, Any] | None) -> DouyinCredentials | None:
    # A blank minted_at is an explicit invalidation, not ordinary TTL expiry.
    if not row or not str(row.get("minted_at") or ""):
        return None
    credentials = _credentials_from_row(row, source="cache")
    return credentials if credentials.usable else None


def _claim_mint_lease(token: str, lease_seconds: int) -> bool:
    now = int(time.time())
    with get_connection() as conn:
        result = conn.execute(
            """
            INSERT INTO douyin_web_credential_leases (scope, lease_token, expires_at)
            VALUES (?, ?, ?)
            ON CONFLICT(scope) DO UPDATE SET
                lease_token = excluded.lease_token,
                expires_at = excluded.expires_at
            WHERE douyin_web_credential_leases.expires_at <= ?
            """,
            (CREDENTIAL_SCOPE, token, now + lease_seconds, now),
        )
        return result.rowcount == 1


def _release_mint_lease(token: str) -> None:
    with get_connection() as conn:
        conn.execute(
            "DELETE FROM douyin_web_credential_leases WHERE scope = ? AND lease_token = ?",
            (CREDENTIAL_SCOPE, token),
        )


# --------------------------------------------------------------------------- #
# 铸造（唯一的浏览器依赖，低频）
# --------------------------------------------------------------------------- #
def _harvest_cookies_with_browser(timeout_ms: int, settle_ms: int) -> dict[str, str]:
    from playwright.sync_api import sync_playwright

    from social_upload.browser_runtime import get_browser_launch_options

    launch_options = get_browser_launch_options(
        headless=_env_bool("APP_DOUYIN_CREDENTIAL_HEADLESS", True),
        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled"],
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(**launch_options)
        try:
            context = browser.new_context(
                viewport={"width": 1536, "height": 864},
                user_agent=USER_AGENT,
                locale="zh-CN",
            )
            try:
                page = context.new_page()
                page.goto(MINT_TARGET_URL, wait_until="domcontentloaded", timeout=timeout_ms)
                page.wait_for_timeout(settle_ms)
                cookies = {item["name"]: item["value"] for item in context.cookies()}
                try:
                    document_cookie = page.evaluate("() => document.cookie")
                except Exception:
                    document_cookie = ""
                for part in str(document_cookie or "").split(";"):
                    part = part.strip()
                    if "=" in part:
                        name, value = part.split("=", 1)
                        cookies.setdefault(name.strip(), value.strip())
            finally:
                context.close()
        finally:
            browser.close()
    return {
        name: value
        for name, value in cookies.items()
        if name in _KEEP_COOKIE_NAMES and str(value or "").strip()
    }


def mint_credentials(
    *, force_refresh: bool = False, expected_uifid: str | None = None
) -> DouyinCredentials:
    """铸造一份新凭证（低频；串行执行，避免并发拉起多个浏览器）。"""
    if not credentials_enabled():
        raise DouyinCredentialError("抖音凭证铸造已被 APP_DOUYIN_CREDENTIAL_ENABLED 关闭")
    initial = _read_row()
    original_cookie = str((initial or {}).get("cookie_cipher") or "")
    timeout_ms = _mint_timeout_ms()
    lease_seconds = max(60, (timeout_ms + _page_settle_ms()) // 1000 + 60)
    deadline = time.monotonic() + lease_seconds + 5
    with _MINT_LOCK:
        token = uuid.uuid4().hex
        while True:
            row = _read_row()
            cached = _reusable_credentials(row)
            changed = str((row or {}).get("cookie_cipher") or "") != original_cookie
            already_refreshed = bool(
                expected_uifid is not None and cached and cached.uifid != expected_uifid
            )
            if cached and (not force_refresh or changed or already_refreshed):
                return cached
            if _claim_mint_lease(token, lease_seconds):
                break
            if time.monotonic() >= deadline:
                raise DouyinCredentialError("抖音凭证正在刷新，请稍后重试")
            time.sleep(0.2)

        try:
            # Re-read after acquiring the lease: the prior holder may have just
            # finished. No connection or transaction is held while Chromium runs.
            current = _read_row()
            cached = _reusable_credentials(current)
            changed = str((current or {}).get("cookie_cipher") or "") != original_cookie
            already_refreshed = bool(
                expected_uifid is not None and cached and cached.uifid != expected_uifid
            )
            if cached and (not force_refresh or changed or already_refreshed):
                return cached
            if force_refresh and cached:
                invalidate_credentials("refresh requested", expected_uifid=cached.uifid)
            try:
                harvested = _harvest_cookies_with_browser(timeout_ms, _page_settle_ms())
            except DouyinCredentialError:
                raise
            except Exception as exc:  # noqa: BLE001 - playwright 各层异常都要转成可读错误
                raise DouyinCredentialError(f"抖音凭证铸造失败：{type(exc).__name__}: {exc}") from exc
            cookies = _filter_cookies(harvested)
            uifid = _pick_uifid(cookies)
            ttwid = str(cookies.get("ttwid") or "").strip()
            if not uifid:
                raise DouyinCredentialError("抖音凭证铸造失败：页面未下发 UIFID（可能被风控拦截）")
            if not ttwid:
                raise DouyinCredentialError("抖音凭证铸造失败：页面未下发 ttwid")
            if not _write_credentials(cookies, uifid=uifid, ttwid=ttwid, lease_token=token):
                raise DouyinCredentialError("抖音凭证刷新租约已失效，请稍后重试")
            return DouyinCredentials(
                cookie_header=_cookie_header_from(cookies),
                uifid=uifid,
                ttwid=ttwid,
                minted_at=_now_iso(),
                source="minted",
            )
        finally:
            _release_mint_lease(token)


def get_credentials(
    *, force_refresh: bool = False, expected_uifid: str | None = None
) -> DouyinCredentials:
    """取当前可用凭证。

    策略（把浏览器启动降到最低）：

    * 库里已有可用凭证 → 直接复用，**不再看 TTL**（凭证是否有效由请求结果证明）；
    * 没有凭证 / 凭证不完整 → 铸造；
    * ``force_refresh=True``（请求被拒后调用）→ 立即重新铸造。

    TTL 只用于诊断与定时巡检（见 :func:`credentials_stale`），不参与每次请求的判断。
    ``minted_at`` 在铸造成功与使用成功时都会刷新，表示"最近一次被确认可用"。

    **这是阻塞调用**，异步环境请用 ``asyncio.to_thread`` 包裹。
    """
    if not credentials_enabled():
        return DouyinCredentials(cookie_header="", uifid="", ttwid="", minted_at="", source="disabled")
    if not force_refresh:
        row = _read_row()
        credentials = _reusable_credentials(row)
        if credentials:
            return credentials
        return mint_credentials()
    return mint_credentials(force_refresh=True, expected_uifid=expected_uifid)


def invalidate_credentials(reason: str = "", *, expected_uifid: str | None = None) -> None:
    """作废当前凭证（403 / 空 body 时调用），下一次访问会重新铸造。"""
    _ensure_table()
    now = _now_iso()
    with get_connection() as conn:
        condition = " AND uifid = ?" if expected_uifid is not None else ""
        parameters: tuple[Any, ...] = (str(reason or "")[:200], now, CREDENTIAL_SCOPE)
        if expected_uifid is not None:
            parameters += (expected_uifid,)
        conn.execute(
            f"""
            UPDATE douyin_web_credentials
            SET minted_at = '',
                failure_count = failure_count + 1,
                last_error = ?,
                updated_at = ?
            WHERE scope = ?{condition}
            """,
            parameters,
        )


def mark_credentials_ok(*, expected_uifid: str | None = None) -> None:
    """记录一次成功使用：同时把 ``minted_at`` 续期。

    成功即证明凭证可用，因此视为"最近一次被确认可用"的时间点；这样正常工作时
    不会因为 TTL 到期而平白启动一次浏览器。
    """
    _ensure_table()
    now = _now_iso()
    with get_connection() as conn:
        condition = " AND uifid = ?" if expected_uifid is not None else ""
        parameters: tuple[Any, ...] = (now, now, now, CREDENTIAL_SCOPE)
        if expected_uifid is not None:
            parameters += (expected_uifid,)
        conn.execute(
            f"""
            UPDATE douyin_web_credentials
            SET last_ok_at = ?, minted_at = ?, updated_at = ?
            WHERE scope = ? AND minted_at <> ''{condition}
            """,
            parameters,
        )


def credentials_stale() -> bool:
    """凭证是否超过 TTL（用于诊断与定时巡检，不参与每次请求的判断）。"""
    row = _read_row()
    if not row:
        return True
    return not _row_is_fresh(row)


def credential_diagnostics() -> dict[str, Any]:
    """只读诊断信息（不含 cookie 值）。"""
    row = _read_row()
    if not row:
        return {"present": False, "enabled": credentials_enabled()}
    return {
        "present": True,
        "enabled": credentials_enabled(),
        "fresh": _row_is_fresh(row),
        "uifid_len": len(str(row.get("uifid") or "")),
        "ttwid_len": len(_decode_cookies(row).get("ttwid", "")),
        "minted_at": row.get("minted_at") or "",
        "last_ok_at": row.get("last_ok_at") or "",
        "failure_count": int(row.get("failure_count") or 0),
        "last_error": row.get("last_error") or "",
        "ttl_seconds": _ttl_seconds(),
    }


def wait_for_mint_window(seconds: float = 0.2) -> None:
    """测试辅助：等待铸造锁释放。"""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not _MINT_LOCK.locked():
            return
        time.sleep(0.01)


__all__ = [
    "CREDENTIAL_SCOPE",
    "DouyinCredentialError",
    "DouyinCredentials",
    "credential_diagnostics",
    "credentials_enabled",
    "credentials_stale",
    "get_credentials",
    "invalidate_credentials",
    "mark_credentials_ok",
    "mint_credentials",
    "wait_for_mint_window",
]
