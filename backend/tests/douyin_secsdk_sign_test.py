"""抖音两层签名的回归测试。

覆盖：

* ``x-secsdk-web-signature`` 纯算与参考实现逐字节一致的固定向量；
* ``canonical_query`` 的边界（``+`` / 空格 / 分号 / ``%`` / 裸参数 / 重复参数）；
* 签名幂等性与 ``uifid`` 兜底顺序；
* 受保护接口清单与 Argus 拒绝原因解析；
* 客户端：受保护接口自动带三件套、403 与空 body 触发一次凭证重铸重试；
* 凭证池：加密落库、TTL、作废与诊断（使用临时数据库，不触碰开发库）。
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest

from app.utils import douyin_credential as credential_module
from app.utils import douyin_client as douyin_client_module
from app.utils import douyin_secsdk as secsdk
from app.utils.douyin_client import (
    DouyinAccessDeniedError,
    DouyinClient,
    DouyinCredentialExpiredError,
    _clamp_count,
)

# 与参考实现（cv-cat/DouYin_Spider 的 utils/secsdk_web_sign.py）交叉校验过的固定向量
SIGN_VECTORS = (
    (
        "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383&count=18&a_bogus=abc123",
        "UIFID-VALUE",
        1700000000,
        "8dfbadf6cceebba5b77c349dc05565fc",
    ),
    (
        "https://www.douyin.com/aweme/v1/web/aweme/post/?q=a+b&r=a;b&s=%7E&t=100%&flag&aid=6383",
        "u",
        1700000001,
        "3df567c647d06049ee28a33320d8b474",
    ),
    (
        "https://www.douyin.com/aweme/v1/web/aweme/post/?sec_user_id=MS4wLjABAAAA&count=30",
        "MS4wLjAB-fixture",
        1789667000,
        "66b2e337f3272179fe5e1a479b8dadc9",
    ),
)


@pytest.mark.parametrize("url,uifid,ts,expected_signature", SIGN_VECTORS)
def test_signature_matches_reference_vectors(
    url: str,
    uifid: str,
    ts: int,
    expected_signature: str,
) -> None:
    _, signature, _ = secsdk.sign_web_query(url, uifid, ts=ts)
    assert signature == expected_signature


def test_signed_url_shape_and_order() -> None:
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383&a_bogus=abc"
    signed = secsdk.sign_web_url(url, "UIFID-X", ts=1700000000)

    assert signed.startswith("https://www.douyin.com/aweme/v1/web/aweme/post/?")
    query = signed.split("?", 1)[1]
    # a_bogus 保持在原位置，uifid / timestamp / 签名依次追加在末尾
    assert query.index("a_bogus=abc") < query.index("uifid=UIFID-X")
    assert query.index("uifid=UIFID-X") < query.index("timestamp=1700000000")
    assert query.index("timestamp=1700000000") < query.index("x-secsdk-web-signature=")


def test_signature_is_idempotent() -> None:
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383"
    first = secsdk.sign_web_url(url, "uifid-1", ts=1700000000)
    second = secsdk.sign_web_url(first, "uifid-1", ts=1700000000)
    assert first == second


def test_signature_replaces_stale_timestamp() -> None:
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383&timestamp=1&x-secsdk-web-signature=deadbeef"
    signed = secsdk.sign_web_url(url, "uifid-1", ts=1700000000)
    assert signed.count("timestamp=") == 1
    assert "deadbeef" not in signed


@pytest.mark.parametrize(
    "raw,expected",
    (
        ("q=a+b", "q=a%20b"),
        ("q=a;b", "q=a%3Bb"),
        ("q=%7E", "q=~"),
        ("q=100%", "q=100%25"),
        ("flag", "flag="),
        ("k=a&k=b", "k=a&k=b"),
        ("中文=中文值", "中文=%E4%B8%AD%E6%96%87%E5%80%BC"),
        ("a b=1", "a b=1"),
    ),
)
def test_canonical_query_normalization(raw: str, expected: str) -> None:
    assert secsdk.canonical_query(raw) == expected


def test_uifid_is_appended_from_cookie_value_when_absent() -> None:
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383"
    _, _, signed_query = secsdk.sign_web_query(url, "cookie-uifid", ts=1700000000)
    assert "uifid=cookie-uifid" in signed_query
    assert signed_query.endswith("timestamp=1700000000")


def test_existing_uifid_in_query_is_kept() -> None:
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383&uifid=in-query"
    _, signature, signed_query = secsdk.sign_web_query(url, "cookie-uifid", ts=1700000000)
    assert signed_query.count("uifid=") == 1
    assert "in-query" in signed_query

    expected_plain = f"in-query_1700000000_{secsdk.WEBSIGN_CONST}_{signed_query}"
    import hashlib

    assert signature == hashlib.md5(expected_plain.encode("utf-8")).hexdigest()


def test_protected_path_table() -> None:
    assert secsdk.is_protected("/aweme/v1/web/aweme/post/", "GET")
    assert secsdk.is_protected("/aweme/v1/web/aweme/favorite/", "GET")
    # POST 策略表只覆盖前 6 个接口，post/favorite 仍在其中
    assert secsdk.is_protected("/aweme/v1/web/aweme/post/", "POST")
    assert not secsdk.is_protected("/aweme/v1/web/mix/list/", "POST")
    assert not secsdk.is_protected("/api/other/", "GET")


def test_argus_reason_is_parsed() -> None:
    body = "Blocked by ArgusSecurityPlugin Uifid Not Found"
    assert secsdk.is_argus_block_status(403, body)
    assert secsdk.argus_block_reason(body) == "Uifid Not Found"
    assert not secsdk.is_argus_block_status(200, body)


def test_extract_uifid_prefers_real_cookie() -> None:
    cookie = "ttwid=abc; UIFID_TEMP=temp-value; UIFID=real-value; odin_tt=z"
    assert secsdk.extract_uifid_from_cookie(cookie) == "temp-value"
    assert secsdk.extract_uifid_from_cookie("ttwid=abc") == ""


def test_count_is_clamped_to_server_limit() -> None:
    assert _clamp_count(18) == 18
    assert _clamp_count(500) == 44
    assert _clamp_count(0) == 1


# --------------------------------------------------------------------------- #
# 客户端
# --------------------------------------------------------------------------- #
class _FakeResponse:
    def __init__(self, status: int, text: str = "", payload: dict | None = None) -> None:
        self.status_code = status
        self.text = text or (json.dumps(payload) if payload is not None else "")
        self._payload = payload
        self.headers = {"content-type": "application/json"}

    def json(self) -> dict:
        if self._payload is None:
            raise json.JSONDecodeError("no json", self.text, 0)
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import httpx

            request = httpx.Request("GET", "https://www.douyin.com/")
            raise httpx.HTTPStatusError("error", request=request, response=httpx.Response(self.status_code))


class _FakeHttp:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[str] = []

    async def get(self, url: str, headers: dict | None = None):  # noqa: ANN001
        self.calls.append(url)
        return self.responses[min(len(self.calls) - 1, len(self.responses) - 1)]


def _patch_credentials(monkeypatch: pytest.MonkeyPatch, *, refreshes: list[bool]) -> None:
    """替换凭证解析与副作用钩子。

    注意：``douyin_client`` 里的 ``invalidate_credentials`` / ``mark_credentials_ok``
    是导入时绑定的引用，必须 patch 在 ``douyin_client`` 模块上，否则测试会真的写库。
    """

    async def resolve(self, *, force_refresh: bool = False, expected_uifid=None):  # noqa: ANN001
        refreshes.append(bool(force_refresh))
        return credential_module.DouyinCredentials(
            cookie_header="ttwid=t; UIFID=u",
            uifid="u" * 224,
            ttwid="t",
            minted_at="2026-09-18T00:00:00",
        )

    monkeypatch.setattr(DouyinClient, "_resolve_credentials", resolve)
    monkeypatch.setattr(douyin_client_module, "invalidate_credentials", lambda reason="", **kwargs: None)
    monkeypatch.setattr(douyin_client_module, "mark_credentials_ok", lambda **kwargs: None)


def _mark_ok_noop() -> None:
    return None


def test_client_signs_protected_request_with_three_piece_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    refreshes: list[bool] = []
    _patch_credentials(monkeypatch, refreshes=refreshes)

    async def scenario() -> tuple[str, dict]:
        client = DouyinClient()
        client.client = _FakeHttp([_FakeResponse(200, payload={"aweme_list": [{"aweme_id": "1"}]})])
        await client.get_account_videos("MS4wLjABAAAA-fixture")
        return client.client.calls[0], client.headers

    url, _ = asyncio.run(scenario())
    assert "uifid=" in url
    assert "timestamp=" in url
    assert "x-secsdk-web-signature=" in url
    assert "a_bogus=" in url
    assert url.index("a_bogus=") < url.index("uifid=")
    assert refreshes == [False]


def test_client_refreshes_credentials_on_argus_block(monkeypatch: pytest.MonkeyPatch) -> None:
    refreshes: list[bool] = []
    _patch_credentials(monkeypatch, refreshes=refreshes)
    monkeypatch.setattr(credential_module, "mark_credentials_ok", _mark_ok_noop)

    async def scenario() -> None:
        client = DouyinClient()
        client.client = _FakeHttp(
            [
                _FakeResponse(403, text="Blocked by ArgusSecurityPlugin Uifid Not Found"),
                _FakeResponse(200, payload={"aweme_list": [{"aweme_id": "1"}]}),
            ]
        )
        result = await client.get_account_videos("MS4wLjABAAAA-fixture")
        assert result["aweme_list"]

    asyncio.run(scenario())
    # 第一次普通取用 + 一次强制刷新
    assert refreshes == [False, True]


def test_client_raises_actionable_error_when_refresh_cannot_fix(monkeypatch: pytest.MonkeyPatch) -> None:
    refreshes: list[bool] = []
    _patch_credentials(monkeypatch, refreshes=refreshes)

    async def scenario() -> str:
        client = DouyinClient()
        client.client = _FakeHttp(
            [_FakeResponse(403, text="Blocked by ArgusSecurityPlugin Sign Invalid")]
        )
        try:
            await client.get_account_videos("MS4wLjABAAAA-fixture")
        except DouyinAccessDeniedError as exc:
            return str(exc)
        raise AssertionError("expected DouyinAccessDeniedError")

    message = asyncio.run(scenario())
    assert "Sign Invalid" in message
    assert refreshes == [False, True]


def test_empty_first_page_is_treated_as_credential_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    async def scenario() -> str:
        client = DouyinClient()
        client.client = _FakeHttp([_FakeResponse(200, payload={"status_code": 0})])
        try:
            await client.get_account_videos("MS4wLjABAAAA-fixture")
        except DouyinCredentialExpiredError as exc:
            return str(exc)
        raise AssertionError("expected DouyinCredentialExpiredError")

    refreshes: list[bool] = []
    _patch_credentials(monkeypatch, refreshes=refreshes)
    message = asyncio.run(scenario())
    assert "空数据" in message
    assert refreshes == [False, True]


def test_empty_later_page_is_not_a_credential_problem(monkeypatch: pytest.MonkeyPatch) -> None:
    refreshes: list[bool] = []
    _patch_credentials(monkeypatch, refreshes=refreshes)

    async def scenario() -> dict:
        client = DouyinClient()
        client.client = _FakeHttp([_FakeResponse(200, payload={"status_code": 0})])
        return await client.get_account_videos("MS4wLjABAAAA-fixture", cursor=1788667200000)

    assert asyncio.run(scenario()) == {"status_code": 0}
    assert refreshes == [False]


def test_cookie_merge_keeps_login_but_uses_one_matching_device_pair() -> None:
    client = object.__new__(DouyinClient)
    credentials = credential_module.DouyinCredentials(
        cookie_header="ttwid=new-t; UIFID_TEMP=new-u; odin_tt=new-o",
        uifid="new-u", ttwid="new-t", minted_at="now",
    )
    header = client._cookie_header(
        "sessionid=user-only; ttwid=old-t; UIFID=old-u; odin_tt=old-o; s_v_web_id=old-fp",
        credentials,
    )
    parts = dict(p.strip().split("=", 1) for p in header.split(";"))
    assert parts == {"sessionid": "user-only", "ttwid": "new-t", "UIFID_TEMP": "new-u", "odin_tt": "new-o"}
    assert header.count("ttwid=") == 1


def test_zero_byte_body_refreshes_once_even_without_network_retries(monkeypatch) -> None:
    refreshes = []
    _patch_credentials(monkeypatch, refreshes=refreshes)

    async def scenario():
        client = DouyinClient()
        await client.client.aclose()
        client.client = _FakeHttp([
            _FakeResponse(200, text=""),
            _FakeResponse(200, payload={"aweme_list": [{"aweme_id": "ok"}]}),
        ])
        data = await client.get_account_videos("test", max_retry=0)
        assert data["aweme_list"][0]["aweme_id"] == "ok"
        assert len(client.client.calls) == 2

    asyncio.run(scenario())
    assert refreshes == [False, True]


# --------------------------------------------------------------------------- #
# 凭证池
# --------------------------------------------------------------------------- #
@pytest.fixture()
def credential_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(tmp_path / "credential.db")
    connection.row_factory = sqlite3.Row

    class _Ctx:
        def __enter__(self) -> sqlite3.Connection:
            return connection

        def __exit__(self, *exc_info) -> bool:
            connection.commit()
            return False

    monkeypatch.setattr(credential_module, "get_connection", lambda: _Ctx())
    monkeypatch.setattr(credential_module, "_TABLE_READY", False, raising=False)
    monkeypatch.setattr(credential_module, "encrypt_sensitive_text", lambda value: value)
    monkeypatch.setattr(credential_module, "decrypt_sensitive_text", lambda value: value)
    credential_module._ensure_table()
    return connection


def _seed_credentials(connection: sqlite3.Connection, *, cookies: dict, minted_at: str) -> None:
    connection.execute(
        """
        INSERT INTO douyin_web_credentials
            (scope, cookie_cipher, uifid, ttwid, minted_at, last_ok_at,
             failure_count, last_error, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, '', 0, '', ?, ?)
        """,
        (
            credential_module.CREDENTIAL_SCOPE,
            json.dumps(cookies),
            cookies.get("UIFID", ""),
            cookies.get("ttwid", ""),
            minted_at,
            minted_at,
            minted_at,
        ),
    )
    connection.commit()


def test_cached_credentials_are_reused(credential_db: sqlite3.Connection, monkeypatch) -> None:
    from datetime import datetime

    _seed_credentials(
        credential_db,
        cookies={"ttwid": "tw", "UIFID": "uf", "passport_csrf_token": "not-needed"},
        minted_at=datetime.now().isoformat(timespec="seconds"),
    )
    credentials = credential_module.get_credentials()
    assert credentials.usable
    assert credentials.uifid == "uf"
    assert credentials.ttwid == "tw"
    assert credentials.source == "cache"
    assert "ttwid=tw" in credentials.cookie_header and "UIFID=uf" in credentials.cookie_header
    # 非白名单 cookie 不进入请求头
    assert "passport_csrf_token" not in credentials.cookie_header


def test_stale_credentials_are_reused_without_browser(
    credential_db: sqlite3.Connection,
    monkeypatch,
) -> None:
    """超过 TTL 的凭证仍然复用：是否需要换新由请求结果决定，不靠时间开销浏览器。"""
    _seed_credentials(
        credential_db,
        cookies={"ttwid": "old", "UIFID": "old"},
        minted_at="2020-01-01T00:00:00",
    )
    mint_calls: list[bool] = []

    def fake_mint():  # pragma: no cover - 只用于断言未被调用
        mint_calls.append(True)
        raise AssertionError("不应因 TTL 触发铸造")

    monkeypatch.setattr(credential_module, "mint_credentials", fake_mint)
    credentials = credential_module.get_credentials()

    assert credentials.usable and credentials.uifid == "old"
    assert credentials.source == "cache"
    assert credential_module.credentials_stale() is True
    assert mint_calls == []


def test_force_refresh_mints_new_credentials(
    credential_db: sqlite3.Connection,
    monkeypatch,
) -> None:
    _seed_credentials(
        credential_db,
        cookies={"ttwid": "old", "UIFID": "old"},
        minted_at="2026-09-18T00:00:00",
    )
    minted = credential_module.DouyinCredentials(
        cookie_header="ttwid=new; UIFID=new",
        uifid="new",
        ttwid="new",
        minted_at="2026-09-18T00:00:00",
        source="minted",
    )
    monkeypatch.setattr(credential_module, "mint_credentials", lambda **kwargs: minted)
    assert credential_module.get_credentials(force_refresh=True).uifid == "new"


def test_unusable_row_triggers_mint(credential_db: sqlite3.Connection, monkeypatch) -> None:
    _seed_credentials(
        credential_db,
        cookies={"ttwid": "t"},
        minted_at="2026-09-18T00:00:00",
    )
    monkeypatch.setattr(credential_module, "mint_credentials", lambda: credential_module.DouyinCredentials(
        cookie_header="ttwid=t; UIFID=minted",
        uifid="minted",
        ttwid="t",
        minted_at="2026-09-18T00:00:00",
        source="minted",
    ))
    assert credential_module.get_credentials().uifid == "minted"


def test_invalidate_marks_failure_and_clears_freshness(
    credential_db: sqlite3.Connection,
    monkeypatch,
) -> None:
    from datetime import datetime

    _seed_credentials(
        credential_db,
        cookies={"ttwid": "tw", "UIFID": "uf"},
        minted_at=datetime.now().isoformat(timespec="seconds"),
    )
    credential_module.invalidate_credentials("Uifid Not Found")

    diagnostics = credential_module.credential_diagnostics()
    assert diagnostics["fresh"] is False
    assert diagnostics["failure_count"] == 1
    assert diagnostics["last_error"] == "Uifid Not Found"
    assert diagnostics["uifid_len"] == 2


def test_credentials_disabled_returns_empty(credential_db: sqlite3.Connection, monkeypatch) -> None:
    monkeypatch.setenv("APP_DOUYIN_CREDENTIAL_ENABLED", "false")
    credentials = credential_module.get_credentials()
    assert not credentials.usable
    assert credentials.source == "disabled"


def test_mint_reports_missing_uifid(credential_db: sqlite3.Connection, monkeypatch) -> None:
    monkeypatch.setattr(
        credential_module,
        "_harvest_cookies_with_browser",
        lambda timeout_ms, settle_ms: {"ttwid": "tw"},
    )
    with pytest.raises(credential_module.DouyinCredentialError) as excinfo:
        credential_module.mint_credentials()
    assert "UIFID" in str(excinfo.value)


def test_mint_persists_only_allowlisted_cookies(
    credential_db: sqlite3.Connection,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        credential_module,
        "_harvest_cookies_with_browser",
        lambda timeout_ms, settle_ms: {
            "ttwid": "tw",
            "UIFID_TEMP": "uf",
            "passport_csrf_token": "should-be-dropped",
        },
    )
    credentials = credential_module.mint_credentials()
    assert credentials.usable and credentials.uifid == "uf"

    stored = json.loads(credential_module._read_row()["cookie_cipher"])
    assert "passport_csrf_token" not in stored
    assert stored["UIFID_TEMP"] == "uf"
