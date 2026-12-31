"""抖音 API HTTP 客户端（两层签名：``a_bogus`` + Argus ``webSign``）。

抖音 ``/aweme/v1/web/*`` 现在需要两层签名同时成立：

1. ``a_bogus``（``douyin_encrypt.ABogus``，纯 Python）——放行响应数据；
2. ``uifid`` / ``timestamp`` / ``x-secsdk-web-signature``（``douyin_secsdk``，
   纯 Python）——放行 HTTP 网关；凭证来自 ``douyin_credential`` 凭证池。

只带第 1 层会得到 ``403 Blocked by ArgusSecurityPlugin Uifid Not Found``；
随机伪造 ``uifid`` 会得到 ``Validate Error``；``uifid`` 与 ``ttwid`` 不同源会得到
HTTP 200 + 空 body。因此本客户端在 403 / 空 body 时会作废凭证、重新铸造并重试一次。

签名顺序（不能颠倒）::

    拼 query → a_bogus → secsdk 规范化 + timestamp + md5 → 发送
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

import httpx

from .douyin_credential import (
    DouyinCredentialError,
    DouyinCredentials,
    get_credentials,
    invalidate_credentials,
    mark_credentials_ok,
)
from .douyin_encrypt import ABogus
from .douyin_secsdk import (
    ARGUS_BLOCK_MARKER,
    argus_block_reason,
    is_argus_block_status,
    is_protected,
    sign_web_url,
)

USERAGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)

# 与真实浏览器一致的请求头（缺失时更容易被风控判定为脚本流量）
DATA_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.douyin.com/?recommend=1",
    "User-Agent": USERAGENT,
    "sec-ch-ua": '"Chromium";v="139", "Not(A:Brand";v="24", "Google Chrome";v="139"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
}

# 服务端单次请求返回的作品数上限（实测 count=50/100 都只回 44 条）
DEFAULT_COUNT = 18
MAX_COUNT = 44


class DouyinAccessDeniedError(ValueError):
    """抖音拒绝了直连请求（风控或凭证问题）。"""


class DouyinCredentialExpiredError(DouyinAccessDeniedError):
    """凭证失效且重新铸造后仍被拒绝。"""


def _clamp_count(value: int) -> int:
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = DEFAULT_COUNT
    return max(1, min(count, MAX_COUNT))


class DouyinClient:
    """抖音 API 异步客户端（自带 a_bogus + webSign 两层签名）。"""

    BASE_PARAMS = {
        "device_platform": "webapp",
        "aid": "6383",
        "channel": "channel_pc_web",
        "update_version_code": "170400",
        "pc_client_type": "1",
        "pc_libra_divert": "Windows",
        "support_h265": "1",
        "support_dash": "1",
        "version_code": "290100",
        "version_name": "29.1.0",
        "cookie_enabled": "true",
        "screen_width": "1536",
        "screen_height": "864",
        "browser_language": "zh-CN",
        "browser_platform": "Win32",
        "browser_name": "Chrome",
        "browser_version": "139.0.0.0",
        "browser_online": "true",
        "engine_name": "Blink",
        "engine_version": "139.0.0.0",
        "os_name": "Windows",
        "os_version": "10",
        "cpu_core_num": "16",
        "device_memory": "8",
        "platform": "PC",
        "downlink": "10",
        "effective_type": "4g",
        "round_trip_time": "200",
    }

    def __init__(
        self,
        user_agent: str = USERAGENT,
        timeout: int = 15,
        *,
        use_credentials: bool = True,
    ):
        self.abogus = ABogus(user_agent=user_agent)
        self.timeout = timeout
        self.use_credentials = use_credentials
        self.verify_ssl = os.getenv("DOUYIN_VERIFY_SSL", "1").lower() not in {"0", "false", "no"}

        self.headers = DATA_HEADERS.copy()
        self.headers["User-Agent"] = user_agent
        self.client = httpx.AsyncClient(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(timeout, connect=min(timeout, 5.0)),
            follow_redirects=True,
            verify=self.verify_ssl,
        )

    async def close(self):
        """关闭底层 HTTP 客户端。"""
        await self.client.aclose()

    @staticmethod
    def load_cookie_from_file(cookie_path: str = "") -> str:
        """从 Playwright/浏览器导出的 JSON 读取 cookie 并转成 Cookie 头。"""
        if not cookie_path:
            raise ValueError("未传入 Cookie 文件路径")
        path = Path(cookie_path)
        if not path.exists():
            raise FileNotFoundError(f"Cookie 文件不存在: {cookie_path}")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        cookies = data.get("cookies", [])
        parts = []
        for c in cookies:
            domain = c.get("domain", "")
            if "douyin.com" in domain and "creator" not in domain:
                parts.append(f"{c['name']}={c['value']}")

        if not parts:
            raise ValueError("Cookie 文件中没有找到有效的抖音 Cookie")

        return "; ".join(parts)

    # ------------------------------------------------------------------ #
    # 签名
    # ------------------------------------------------------------------ #
    def _deal_url_params(self, params: dict, method: str = "GET") -> str:
        """拼 query 并追加 ``a_bogus``（第一层签名）。"""
        encoded = urlencode(params, safe="=", quote_via=quote)
        a_bogus = self.abogus.get_value(encoded, method)
        return f"{encoded}&a_bogus={quote(str(a_bogus), safe='')}"

    def _sign_full_url(self, base_url: str, params: dict, method: str, credentials: DouyinCredentials | None) -> str:
        """完整签名：a_bogus →（受保护接口）webSign 三件套。"""
        params_str = self._deal_url_params(params, method)
        full_url = f"{base_url}?{params_str}"
        if credentials is None or not credentials.uifid:
            return full_url
        if not is_protected(urlparse(base_url).path, method):
            return full_url
        return sign_web_url(full_url, credentials.uifid)

    def _cookie_header(self, cookies: str, credentials: DouyinCredentials | None) -> str:
        # Preserve this user's login cookies, but replace the whole anonymous
        # fingerprint group together. Duplicate ttwid/UIFID values can select
        # the old device cookie while signing against the new device's UIFID.
        merged = {}
        for part in str(cookies or "").split(";"):
            name, separator, value = part.strip().partition("=")
            if separator and name:
                merged[name] = value
        if credentials is not None and credentials.usable:
            for name in ("ttwid", "UIFID", "UIFID_TEMP", "s_v_web_id", "odin_tt", "__ac_nonce", "__ac_signature"):
                merged.pop(name, None)
            for part in credentials.cookie_header.split(";"):
                name, separator, value = part.strip().partition("=")
                if separator and name:
                    merged[name] = value
        return "; ".join(f"{name}={value}" for name, value in merged.items())

    async def _resolve_credentials(self, *, force_refresh: bool = False, expected_uifid: str | None = None) -> DouyinCredentials | None:
        if not self.use_credentials:
            return None
        try:
            return await asyncio.to_thread(get_credentials, force_refresh=force_refresh, expected_uifid=expected_uifid)
        except DouyinCredentialError as exc:
            raise DouyinCredentialExpiredError("抖音网页凭证暂时无法更新，请稍后重试。") from exc

    # ------------------------------------------------------------------ #
    # 传输
    # ------------------------------------------------------------------ #
    async def _request_get_json(
        self,
        base_url: str,
        params: dict,
        *,
        method: str = "GET",
        referer: str = "",
        cookie: str = "",
        max_retry: int = 2,
        expect_data: bool = True,
    ) -> dict:
        """带凭证自动重铸的 GET 请求。

        :param expect_data: 该接口是否必须有数据（``True`` 时空 body 视为凭证问题）。
        """
        credentials = await self._resolve_credentials()
        attempt = 0
        refreshed = False
        last_error: Exception | None = None

        async def refresh(reason: str) -> DouyinCredentials | None:
            expected = credentials.uifid if credentials else None
            await asyncio.to_thread(invalidate_credentials, reason, expected_uifid=expected)
            return await self._resolve_credentials(force_refresh=True, expected_uifid=expected)

        while attempt <= max_retry:
            full_url = self._sign_full_url(base_url, params, method, credentials)
            headers = self.headers.copy()
            if referer:
                headers["Referer"] = referer
            cookie_header = self._cookie_header(cookie, credentials)
            if cookie_header:
                headers["Cookie"] = cookie_header

            try:
                response = await self.client.get(full_url, headers=headers)
                status = int(response.status_code or 0)
                text = response.text or ""

                if status in {401, 403} or is_argus_block_status(status, text):
                    reason = (
                        argus_block_reason(text)
                        if ARGUS_BLOCK_MARKER in text
                        else (text.strip()[:120] or f"HTTP {status}")
                    )
                    if self.use_credentials and not refreshed:
                        refreshed = True
                        credentials = await refresh(reason)
                        continue
                    message = (
                        f"抖音拒绝了请求（{reason}）。"
                        if ARGUS_BLOCK_MARKER in text
                        else f"抖音接口返回 HTTP {status}。"
                    )
                    raise DouyinCredentialExpiredError(message)

                response.raise_for_status()
                # A 200 response with a zero-byte body is rejected session
                # state too; handle it before the JSON decoder raises.
                data = self._parse_payload(response, text) if text.strip() else {}

                if expect_data and self._is_empty_payload(data) and self.use_credentials and not refreshed:
                    refreshed = True
                    credentials = await refresh("empty payload")
                    continue

                if expect_data and self._is_empty_payload(data):
                    raise DouyinCredentialExpiredError(
                        "抖音返回了空数据（凭证与设备指纹不一致或该主页暂无可读作品）。"
                    )

                if self.use_credentials:
                    try:
                        await asyncio.to_thread(mark_credentials_ok, expected_uifid=credentials.uifid if credentials else None)
                    except Exception:  # noqa: BLE001 - 统计失败不影响业务
                        pass
                return data

            except DouyinAccessDeniedError:
                raise
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code < 500:
                    raise DouyinAccessDeniedError(f"抖音接口返回 HTTP {exc.response.status_code}，请稍后重试。") from exc
                last_error = exc
                if attempt < max_retry:
                    await asyncio.sleep(0.4 * (2 ** attempt))
                    attempt += 1
                    continue
                break
            except Exception as exc:  # noqa: BLE001 - 网络抖动重试
                last_error = exc
                if attempt < max_retry:
                    await asyncio.sleep(0.4 * (2 ** attempt))
                    attempt += 1
                    continue
                break

        raise ValueError("抖音接口暂时无法连接，请稍后重试。") from last_error

    @staticmethod
    def _parse_payload(response: httpx.Response, text: str) -> dict:
        try:
            data = response.json()
        except json.JSONDecodeError as exc:
            content_type = response.headers.get("content-type", "")
            preview = (text or "").strip().replace("\n", " ")[:120]
            if "text/html" in content_type.lower() or preview.startswith("<"):
                raise DouyinAccessDeniedError(
                    "抖音接口返回了网页内容而不是数据，可能触发了登录/风控校验。"
                    "请换成浏览器打开后地址栏里的 https://www.douyin.com/user/MS4... 主页链接，"
                    "或稍后重试。"
                ) from exc
            if not preview:
                raise DouyinAccessDeniedError(
                    "抖音接口返回空内容，可能是网络波动或接口限流，请稍后重试。"
                ) from exc
            raise DouyinAccessDeniedError(f"抖音接口返回非 JSON 内容，无法解析：{preview}") from exc
        if not isinstance(data, dict):
            raise DouyinAccessDeniedError("抖音接口返回格式异常，请稍后重试。")
        return data

    @staticmethod
    def _is_empty_payload(data: dict) -> bool:
        """``{"status_code": 0}`` 这种只有状态码的响应＝凭证/指纹交叉校验未通过。"""
        if not isinstance(data, dict) or not data:
            return True
        if data.get("aweme_list"):
            return False
        if set(data.keys()) <= {"status_code", "status_msg"}:
            return True
        return False

    # ------------------------------------------------------------------ #
    # 业务接口
    # ------------------------------------------------------------------ #
    async def get_account_videos(
        self,
        sec_user_id: str,
        cookie: str = "",
        cursor: int = 0,
        count: int = DEFAULT_COUNT,
        max_retry: int = 2,
    ) -> dict:
        """获取账号已发布作品。"""
        params = self.BASE_PARAMS.copy()
        params.update(
            {
                "sec_user_id": sec_user_id,
                "max_cursor": cursor,
                "locate_query": "false",
                "show_live_replay_strategy": "1",
                "need_time_list": "1",
                "time_list_query": "0",
                "whale_cut_token": "",
                "cut_version": "1",
                "count": _clamp_count(count),
                "publish_video_strategy_type": "2",
                "from_user_page": "1",
            }
        )
        return await self._request_get_json(
            "https://www.douyin.com/aweme/v1/web/aweme/post/",
            params,
            referer=f"https://www.douyin.com/user/{sec_user_id}",
            cookie=cookie,
            max_retry=max_retry,
            # 翻页时服务端对已过期的 cursor 会返回 200 + 空数据，这属于正常结束，
            # 不能当成凭证失效去重铸。
            expect_data=(int(cursor or 0) == 0),
        )

    async def get_favorite_videos(
        self,
        sec_user_id: str,
        cookie: str = "",
        cursor: int = 0,
        count: int = DEFAULT_COUNT,
        max_retry: int = 2,
    ) -> dict:
        """获取账号收藏作品。"""
        params = self.BASE_PARAMS.copy()
        params.update(
            {
                "sec_user_id": sec_user_id,
                "max_cursor": cursor,
                "min_cursor": "0",
                "whale_cut_token": "",
                "cut_version": "1",
                "count": _clamp_count(count),
                "publish_video_strategy_type": "2",
                "version_code": "170400",
                "version_name": "17.4.0",
            }
        )
        return await self._request_get_json(
            "https://www.douyin.com/aweme/v1/web/aweme/favorite/",
            params,
            referer=f"https://www.douyin.com/user/{sec_user_id}?showTab=like",
            cookie=cookie,
            max_retry=max_retry,
            expect_data=(int(cursor or 0) == 0),
        )

    async def get_user_profile(
        self,
        sec_user_id: str,
        cookie: str = "",
        max_retry: int = 2,
    ) -> dict:
        """获取账号资料（匿名可用，不作空数据校验）。"""
        params = self.BASE_PARAMS.copy()
        params.update(
            {
                "publish_video_strategy_type": "2",
                "sec_user_id": sec_user_id,
                "personal_center_strategy": "1",
                "profile_other_record_enable": "1",
                "land_to": "1",
                "version_code": "170400",
                "version_name": "17.4.0",
            }
        )
        return await self._request_get_json(
            "https://www.douyin.com/aweme/v1/web/user/profile/other/",
            params,
            referer=f"https://www.douyin.com/user/{sec_user_id}",
            cookie=cookie,
            max_retry=max_retry,
            expect_data=False,
        )
