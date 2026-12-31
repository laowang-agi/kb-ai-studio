"""抖音主站 `x-secsdk-web-signature` 纯算实现。

抖音 `/aweme/v1/web/*` 的 JSON 接口目前有两层独立签名：

* ``a_bogus`` 层（本仓库 ``douyin_encrypt.ABogus``）——放行响应数据；
* **Argus webSign 层**（``uifid`` / ``timestamp`` / ``x-secsdk-web-signature``）
  ——放行 HTTP 网关本身。只算 a_bogus 会得到
  ``403 Blocked by ArgusSecurityPlugin Uifid Not Found``。

本模块实现第二层。算法来自 secsdk 虚拟机内部调用 ``CryptoJS.MD5`` 时被
hook 到的明文：

.. code-block:: text

    plain     = {uifid}_{timestamp}_{WEBSIGN_CONST}_{canonical_query}
    signature = md5(plain)                    # 32 位小写 hex

``WEBSIGN_CONST`` 是 secsdk VMP 常量池里的写死盐，与账号 / 会话无关。

规范化规则（逐字符探针实测，必须严格一致）：

* 保持原始参数顺序，不排序；重复参数原样保留；
* 每个 value 先解码（``+`` → 空格、``%XX`` → 字节）再按 ``encodeURIComponent``
  重编码：不编码 ``A-Za-z0-9 - _ . ! ~ * ' ( )``，空格 → ``%20``，中文 → UTF-8；
  故 ``a+b`` → ``a%20b``、``a;b`` → ``a%3Bb``、``%7E`` → ``~``、``100%`` → ``100%25``；
* key 只解码、不重编码；
* 无等号的裸参数补成 ``k=``；
* ``&timestamp={ts}`` 追加到 query 末尾后参与哈希；
* query 里没有 ``uifid`` 时，取 ``UIFID`` cookie 的值追加到末尾再签。

**签名顺序**（顺序错了签名不成立）::

    拼 query（含 webid / verifyFp 等）→ 算 a_bogus 并追加
    → 本模块规范化整条 query → 追加 timestamp → md5
    → 追加 x-secsdk-web-signature → 发送

服务端按收到的 query 校验签名，所以必须发送 :func:`sign_web_url` 返回的 URL。
"""

from __future__ import annotations

import hashlib
import time
import urllib.parse

# secsdk VMP 常量池里的固定盐（与账号 / 会话无关）
WEBSIGN_CONST = "A96D855A08C0A9707F8BEF0D9A527E4E"

WEBSIGN_SIG_KEY = "x-secsdk-web-signature"
WEBSIGN_TS_KEY = "timestamp"
WEBSIGN_UIFID_KEY = "uifid"

# 参与签名的 query 参数（用于剥除旧签名，保证可重复调用）
WEBSIGN_QUERY_PARAMS = (WEBSIGN_UIFID_KEY, WEBSIGN_TS_KEY, WEBSIGN_SIG_KEY)
_STRIP_KEYS = (WEBSIGN_TS_KEY, WEBSIGN_SIG_KEY)

# 受保护接口（来自 secsdk webSign 策略配置）
PROTECTED_PATHS_GET = (
    "/aweme/v1/web/aweme/detail/",
    "/aweme/v1/web/aweme/post/",
    "/aweme/v1/web/aweme/favorite/",
    "/aweme/v1/web/aweme/listcollection/",
    "/aweme/v1/web/mix/aweme/",
    "/aweme/v1/web/tab/feed/",
    "/aweme/v1/web/mix/list/",
    "/aweme/v1/web/music/aweme/",
    "/aweme/v1/web/music/list/",
    "/aweme/v1/web/mix/detail/",
    "/aweme/v1/web/mix/listcollection/",
    "/aweme/v1/web/music/detail/",
    "/aweme/v1/web/collects/list/",
    "/aweme/v1/web/collects/video/list/",
)
PROTECTED_PATHS_POST = (
    "/aweme/v1/web/aweme/detail/",
    "/aweme/v1/web/aweme/post/",
    "/aweme/v1/web/aweme/favorite/",
    "/aweme/v1/web/aweme/listcollection/",
    "/aweme/v1/web/mix/aweme/",
    "/aweme/v1/web/tab/feed/",
)

# ``encodeURIComponent`` 不编码的字符集合；Python 的 quote 本身不编码
# ``A-Za-z0-9_.-~``，这里补上 ``!*'()`` 即与 JS 完全等价。
_ENCODE_SAFE = "!*'()"

# Argus 网关拒绝时的响应体标记（HTTP 403 + text/plain）
ARGUS_BLOCK_MARKER = "Blocked by ArgusSecurityPlugin"


def encode_component(value: str) -> str:
    """等价于 JS 的 ``encodeURIComponent``。"""
    return urllib.parse.quote(str(value), safe=_ENCODE_SAFE, encoding="utf-8")


def canonical_query(query: str) -> str:
    """按 secsdk 规则规范化 query（顺序不变，value 重编码，key 只解码）。"""
    parts: list[str] = []
    for pair in str(query or "").split("&"):
        if not pair:
            continue
        key, _, value = pair.partition("=")
        key = urllib.parse.unquote_plus(key, encoding="utf-8", errors="replace")
        value = urllib.parse.unquote_plus(value, encoding="utf-8", errors="replace")
        parts.append(f"{key}={encode_component(value)}")
    return "&".join(parts)


def split_url(url: str) -> tuple[str, str]:
    """拆成 ``(base, query)``，并剥掉已有的 timestamp / 签名字段（幂等）。"""
    base, _, query = str(url or "").partition("?")
    kept = [
        pair
        for pair in query.split("&")
        if pair and pair.split("=", 1)[0] not in _STRIP_KEYS
    ]
    return base, "&".join(kept)


def is_protected(path: str, method: str = "GET") -> bool:
    """该 path 是否需要 secsdk 加签。"""
    table = PROTECTED_PATHS_POST if str(method).upper() == "POST" else PROTECTED_PATHS_GET
    return str(path or "") in table


def sign_web_query(
    url: str,
    uifid: str = "",
    *,
    ts: int | None = None,
) -> tuple[int, str, str]:
    """计算 ``x-secsdk-web-signature``。

    :param url: 完整 API URL（已含 ``a_bogus``）。自带 timestamp / 签名字段时会
        先剥除，因此可重复调用。
    :param uifid: query 里没有 uifid 时使用的兜底值（对应 ``UIFID`` cookie）。
    :param ts: 10 位秒级时间戳，``None`` 取当前时间。
    :returns: ``(ts, signature, signed_query)``。``signed_query`` 是**实际应当
        发送**的规范化 query（含 timestamp，不含签名字段）。
    """
    timestamp = int(ts if ts is not None else time.time())
    _, raw_query = split_url(url)
    canon = canonical_query(raw_query)

    names = [pair.split("=", 1)[0] for pair in canon.split("&") if pair]
    if WEBSIGN_UIFID_KEY not in names and uifid:
        appended = f"{WEBSIGN_UIFID_KEY}={encode_component(uifid)}"
        canon = f"{canon}&{appended}" if canon else appended

    signed_query = (
        f"{canon}&{WEBSIGN_TS_KEY}={timestamp}" if canon else f"{WEBSIGN_TS_KEY}={timestamp}"
    )

    uifid_value = ""
    for pair in signed_query.split("&"):
        if pair.startswith(f"{WEBSIGN_UIFID_KEY}="):
            uifid_value = urllib.parse.unquote_plus(
                pair[len(WEBSIGN_UIFID_KEY) + 1 :], encoding="utf-8", errors="replace"
            )
            break
    if not uifid_value and uifid:
        uifid_value = uifid

    plain = f"{uifid_value}_{timestamp}_{WEBSIGN_CONST}_{signed_query}"
    signature = hashlib.md5(plain.encode("utf-8")).hexdigest()
    return timestamp, signature, signed_query


def sign_web_url(url: str, uifid: str = "", *, ts: int | None = None) -> str:
    """返回可直接发送的完整 URL（规范化 query + timestamp + 签名）。

    服务端按收到的 query 校验签名，因此必须发送本函数的返回值。
    """
    base, _ = split_url(url)
    _, signature, signed_query = sign_web_query(url, uifid, ts=ts)
    return f"{base}?{signed_query}&{WEBSIGN_SIG_KEY}={signature}"


def extract_uifid_from_cookie(cookie: str) -> str:
    """从 cookie 串里取 ``UIFID``（注意不要命中 ``UIFID_TEMP``）。"""
    for part in str(cookie or "").split(";"):
        part = part.strip()
        if not part:
            continue
        name, _, value = part.partition("=")
        if name.strip() in {"UIFID", "UIFID_TEMP"} and value.strip():
            return value.strip()
    return ""


def is_argus_block_status(status_code: int, body: str = "") -> bool:
    """是否为 Argus 网关的 403 拒绝。"""
    return int(status_code or 0) == 403 and ARGUS_BLOCK_MARKER in str(body or "")


def argus_block_reason(body: str) -> str:
    """从拒绝体里提取可读原因（``Uifid Not Found`` 等）。"""
    text = str(body or "").strip()
    if ARGUS_BLOCK_MARKER not in text:
        return text[:120]
    return text.split(ARGUS_BLOCK_MARKER, 1)[1].strip()[:120]


__all__ = [
    "ARGUS_BLOCK_MARKER",
    "PROTECTED_PATHS_GET",
    "PROTECTED_PATHS_POST",
    "WEBSIGN_CONST",
    "WEBSIGN_QUERY_PARAMS",
    "WEBSIGN_SIG_KEY",
    "WEBSIGN_TS_KEY",
    "WEBSIGN_UIFID_KEY",
    "argus_block_reason",
    "canonical_query",
    "encode_component",
    "extract_uifid_from_cookie",
    "is_argus_block_status",
    "is_protected",
    "sign_web_query",
    "sign_web_url",
    "split_url",
]
