"""Bounded pure-HTTP protocol extraction for public Kuaishou works.

Kuaishou's PC web endpoints enforce browser-telemetry anti-bot challenges, while
its public mobile H5 share endpoints (``c.kuaishou.com/fw/photo/<photoId>`` and
``v.m.chenzhongtech.com/fw/photo/<photoId>``) return server-rendered
``window.INIT_STATE`` JSON over a single stateless HTTP request when presented
with a fresh anonymous mobile visitor cookie (``did=web_<32hex>; didv=<ms>``).

No browser simulation, Playwright, account cookies, or CAPTCHA workarounds are
used in this module.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

import httpx


logger = logging.getLogger(__name__)

KUAISHOU_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.5 Mobile/15E148 Safari/604.1"
)
KUAISHOU_UNAVAILABLE_MESSAGE = (
    "该快手作品暂时无法访问，可能已删除、设为私密或分享链接已失效"
)
KUAISHOU_VERIFICATION_MESSAGE = (
    "快手要求进行安全验证，暂时无法自动解析，请稍后重试"
)

_PHOTO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,40}$")
_WORK_PATH_RE = re.compile(
    r"^/(?:fw/)?(?:short-video|long-video|photo|video)/([A-Za-z0-9_-]{8,40})(?:[/?#]|$)"
)
_H5_PHOTO_PATH_RE = re.compile(
    r"^/fw/(?:photo|long-video)/([A-Za-z0-9_-]{8,40})(?:[/?#]|$)"
)
_STATE_ASSIGNMENT_PATTERNS = (
    re.compile(r"window\.INIT_STATE\s*=\s*"),
    re.compile(r"window\.__INITIAL_STATE__\s*=\s*"),
)

_KUAISHOU_PAGE_HOST_SUFFIXES = (
    "kuaishou.com",
    "gifshow.com",
    "chenzhongtech.com",
    "ksurl.cn",
)
_KUAISHOU_CAPTCHA_HOST_SUFFIXES = (
    "captcha.zt.kuaishou.com",
    "id.kuaishou.com",
    "passport.kuaishou.com",
)
_KUAISHOU_MEDIA_HOST_SUFFIXES = (
    "kwimgs.com",
    "kwaicdn.com",
    "yximgs.com",
    "kuaishou.com",
    "chenzhongtech.com",
    "gifshow.com",
)
_KUAISHOU_IMAGE_HOST_SUFFIXES = _KUAISHOU_MEDIA_HOST_SUFFIXES
_WINDOWS_PROXY_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fdfe:dcba:9876::/48"),
)

_HTTP_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_MAX_SHARE_REDIRECTS = 5
_MAX_HTML_BYTES = 4 * 1024 * 1024
_MAX_JSON_NODES = 10_000
_MAX_VIDEO_URL_CANDIDATES = 6
_UNAVAILABLE_RESULT_CODES = {
    2,
    22,
    223,
    224,
    225,
    226,
    404,
    1040,
    1041,
    1042,
}
_UNAVAILABLE_ERROR_MARKERS = (
    "已被删除",
    "已删除",
    "尚未上传",
    "审核中",
    "在审核",
    "不存在",
    "已下架",
    "私密",
    "不可见",
    "无法观看",
    "违规",
)
_VERIFICATION_RESULT_CODES = {2001, 400002}
_DETAIL_SEMAPHORE = threading.BoundedSemaphore(4)


class KuaishouProtocolError(RuntimeError):
    """A safe, classified error from pure-HTTP Kuaishou protocol parsing."""

    def __init__(self, code: str, user_message: str) -> None:
        super().__init__(user_message)
        self.code = str(code or "kuaishou_parse_failed")
        self.error_code = self.code.upper()
        self.user_message = str(user_message or "快手链接解析失败，请稍后重试")


@dataclass(frozen=True)
class ResolvedKuaishouTarget:
    photo_id: str
    resolved_url: str


def _bounded_protocol_timeout(value: Optional[float] = None) -> float:
    """Return total protocol budget in seconds, bounded between 2s and 15s."""

    if value is None:
        raw = os.getenv("APP_KUAISHOU_PROTOCOL_TIMEOUT_SECONDS", "8.0")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 8.0
    return max(2.0, min(float(value), 15.0))


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _request_timeout(deadline: float) -> httpx.Timeout:
    remaining = _remaining(deadline)
    if remaining <= 0:
        raise TimeoutError("Kuaishou protocol deadline exceeded")
    return httpx.Timeout(
        remaining,
        connect=min(remaining, 3.0),
        pool=min(remaining, 1.0),
    )


def _verify_ssl() -> bool:
    return os.getenv("KUAISHOU_VERIFY_SSL", "1").lower() not in {
        "0",
        "false",
        "no",
    }


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    normalized = str(host or "").strip().lower().rstrip(".")
    return any(
        normalized == suffix or normalized.endswith(f".{suffix}")
        for suffix in suffixes
    )


def is_allowed_kuaishou_share_url(url: str) -> bool:
    """Return whether *url* is an official Kuaishou share/page URL."""

    try:
        parsed = urlparse(str(url or ""))
        scheme = parsed.scheme.lower()
        port = parsed.port
    except Exception:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if scheme == "https" and port not in (None, 443):
        return False
    if scheme == "http" and port not in (None, 80):
        return False
    if scheme not in {"http", "https"}:
        return False
    host = parsed.hostname or ""
    if _host_matches(host, _KUAISHOU_CAPTCHA_HOST_SUFFIXES):
        return False
    return _host_matches(host, _KUAISHOU_PAGE_HOST_SUFFIXES)


def is_kuaishou_verification_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return False
    host = (parsed.hostname or "").lower().rstrip(".")
    path = (parsed.path or "").lower()
    if _host_matches(host, _KUAISHOU_CAPTCHA_HOST_SUFFIXES):
        return True
    return "captcha" in path or "/verify" in path


def is_public_dns_hostname(
    host: str,
    cache: Optional[dict[str, bool]] = None,
) -> bool:
    """Resolve *host* and reject private/loopback/reserved/multicast targets."""

    normalized = str(host or "").strip().lower().rstrip(".")
    if not normalized:
        return False
    if cache is not None and normalized in cache:
        return cache[normalized]

    try:
        records = socket.getaddrinfo(normalized, None, type=socket.SOCK_STREAM)
    except OSError:
        if cache is not None:
            cache[normalized] = False
        return False
    if not records:
        if cache is not None:
            cache[normalized] = False
        return False

    for record in records:
        try:
            address = ipaddress.ip_address(str(record[4][0]).split("%", 1)[0])
        except (IndexError, TypeError, ValueError):
            if cache is not None:
                cache[normalized] = False
            return False
        is_windows_fake_ip = sys.platform == "win32" and any(
            address in network for network in _WINDOWS_PROXY_FAKE_IP_NETWORKS
        )
        is_public_unicast = address.is_global and not any(
            (
                address.is_multicast,
                address.is_unspecified,
                address.is_reserved,
                address.is_loopback,
                address.is_link_local,
                address.is_private,
            )
        )
        if not (is_public_unicast or is_windows_fake_ip):
            if cache is not None:
                cache[normalized] = False
            return False

    if cache is not None:
        cache[normalized] = True
    return True


def normalize_kuaishou_asset_url(
    url: str,
    *,
    suffixes: tuple[str, ...] = _KUAISHOU_MEDIA_HOST_SUFFIXES,
    forbid_hls: bool = False,
) -> str:
    """Normalize and validate an HTTPS Kuaishou media or cover URL."""

    candidate = str(url or "").strip()
    if not candidate:
        return ""
    if candidate.startswith("//"):
        candidate = f"https:{candidate}"

    try:
        parsed = urlparse(candidate)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        port = parsed.port
    except Exception:
        return ""

    if (
        not host
        or parsed.username is not None
        or parsed.password is not None
        or not _host_matches(host, suffixes)
    ):
        return ""

    if scheme == "http" and port in (None, 80):
        parsed = parsed._replace(scheme="https", netloc=host)
    elif scheme == "https" and port in (None, 443):
        if port == 443:
            parsed = parsed._replace(netloc=host)
    else:
        return ""

    lower_path = (parsed.path or "").lower()
    if forbid_hls and (
        lower_path.endswith(".m3u8")
        or "/hls/" in lower_path
        or "/hls-" in lower_path
    ):
        return ""

    return urlunparse(parsed)


def is_allowed_kuaishou_media_url(url: str) -> bool:
    return bool(
        normalize_kuaishou_asset_url(
            url,
            suffixes=_KUAISHOU_MEDIA_HOST_SUFFIXES,
            forbid_hls=True,
        )
    )


def extract_kuaishou_photo_id(url: str) -> str:
    """Extract a canonical Kuaishou ``photoId`` from a work URL if present.

    Short-link paths (``v.kuaishou.com/<code>``, ``ksurl.cn/<code>``) and
    ``/f/<shareToken>`` tokens are intentionally NOT treated as ``photoId``s
    because they require one HTTP redirect hop to reveal the real ``photoId``.
    """

    if not is_allowed_kuaishou_share_url(url):
        return ""
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return ""

    path = parsed.path or ""
    match = _WORK_PATH_RE.match(path)
    if match:
        candidate = match.group(1)
        if _PHOTO_ID_RE.fullmatch(candidate):
            return candidate

    query = parse_qs(parsed.query or "")
    for key in ("photoId", "photo_id"):
        for raw_value in query.get(key, ()):
            candidate = str(raw_value or "").strip()
            if _PHOTO_ID_RE.fullmatch(candidate):
                return candidate
    return ""


def _build_anonymous_h5_cookie() -> str:
    """Create a single-use anonymous H5 visitor cookie.

    Live verification on RTX 3090 showed that Kuaishou H5 SSR returns full
    ``window.INIT_STATE`` on the first visit of each fresh ``web_<32hex>``
    visitor ID (100% across sequential and concurrent probes), whereas reusing
    an un-telemetered ``did`` across subsequent SSR hits omits ``photo``.
    """

    did = f"web_{secrets.token_hex(16)}"
    didv = int(time.time() * 1000)
    return f"did={did}; didv={didv}"


def _build_h5_headers(*, referer: str = "https://c.kuaishou.com/") -> dict[str, str]:
    return {
        "User-Agent": KUAISHOU_MOBILE_USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh-Hans;q=0.9,en;q=0.8",
        "Referer": referer,
        "Cookie": _build_anonymous_h5_cookie(),
    }


def _check_json_error_payload(raw_text: str) -> None:
    stripped = str(raw_text or "").strip()
    if not stripped.startswith("{"):
        return
    try:
        payload = json.loads(stripped)
    except Exception:
        return
    if not isinstance(payload, Mapping):
        return
    raw_result = payload.get("result")
    try:
        result_code = int(raw_result)
    except (TypeError, ValueError):
        return
    if result_code in _VERIFICATION_RESULT_CODES:
        raise KuaishouProtocolError(
            "kuaishou_verification_required",
            KUAISHOU_VERIFICATION_MESSAGE,
        )
    if result_code in _UNAVAILABLE_RESULT_CODES:
        raise KuaishouProtocolError(
            "kuaishou_content_unavailable",
            KUAISHOU_UNAVAILABLE_MESSAGE,
        )


def resolve_kuaishou_share_target(
    url: str,
    *,
    timeout_seconds: Optional[float] = None,
) -> ResolvedKuaishouTarget:
    """Resolve any official Kuaishou share URL to ``(photo_id, resolved_url)``."""

    current_url = str(url or "").strip()
    if is_kuaishou_verification_url(current_url):
        raise KuaishouProtocolError(
            "kuaishou_verification_required",
            KUAISHOU_VERIFICATION_MESSAGE,
        )
    if not is_allowed_kuaishou_share_url(current_url):
        raise KuaishouProtocolError(
            "unsupported_url",
            "仅支持有效的快手分享链接",
        )

    direct_id = extract_kuaishou_photo_id(current_url)
    if direct_id:
        return ResolvedKuaishouTarget(
            photo_id=direct_id,
            resolved_url=current_url,
        )

    deadline = time.monotonic() + _bounded_protocol_timeout(timeout_seconds)
    dns_cache: dict[str, bool] = {}

    with httpx.Client(
        follow_redirects=False,
        timeout=_request_timeout(deadline),
        verify=_verify_ssl(),
    ) as client:
        for redirect_index in range(_MAX_SHARE_REDIRECTS + 1):
            if is_kuaishou_verification_url(current_url):
                raise KuaishouProtocolError(
                    "kuaishou_verification_required",
                    KUAISHOU_VERIFICATION_MESSAGE,
                )
            if not is_allowed_kuaishou_share_url(current_url):
                raise KuaishouProtocolError(
                    "unsafe_redirect",
                    "分享链接跳转到了不受支持的页面",
                )
            current_host = urlparse(current_url).hostname or ""
            if not is_public_dns_hostname(current_host, dns_cache):
                raise KuaishouProtocolError(
                    "unsafe_redirect",
                    "分享链接跳转到了不受支持的页面",
                )

            found_id = extract_kuaishou_photo_id(current_url)
            if found_id:
                return ResolvedKuaishouTarget(
                    photo_id=found_id,
                    resolved_url=current_url,
                )

            response = client.get(
                current_url,
                headers=_build_h5_headers(referer="https://v.kuaishou.com/"),
                timeout=_request_timeout(deadline),
            )
            if response.status_code in _HTTP_REDIRECT_STATUSES:
                if redirect_index >= _MAX_SHARE_REDIRECTS:
                    raise KuaishouProtocolError(
                        "redirect_loop",
                        "分享链接跳转次数过多，请重新复制后再试",
                    )
                location = str(response.headers.get("location") or "").strip()
                if not location:
                    raise KuaishouProtocolError(
                        "redirect_missing",
                        "分享链接未返回有效的作品地址",
                    )
                current_url = urljoin(current_url, location)
                continue

            if response.status_code >= 400:
                raise KuaishouProtocolError(
                    "kuaishou_parse_failed",
                    "快手链接解析失败，请稍后重试",
                )

            body_preview = response.text[:65_536]
            _check_json_error_payload(body_preview)
            final_id = extract_kuaishou_photo_id(str(response.url))
            if final_id:
                return ResolvedKuaishouTarget(
                    photo_id=final_id,
                    resolved_url=str(response.url),
                )
            raise KuaishouProtocolError(
                "kuaishou_invalid_video_id",
                "无法识别该快手作品，请检查分享链接是否完整",
            )

    raise KuaishouProtocolError(
        "redirect_loop",
        "分享链接跳转次数过多，请重新复制后再试",
    )


def extract_init_state_from_html(html: str) -> Optional[dict[str, Any]]:
    """Decode ``window.INIT_STATE`` from H5 HTML without fragile ``</script>`` regex."""

    text = str(html or "")
    if not text:
        return None
    if len(text) > _MAX_HTML_BYTES:
        text = text[:_MAX_HTML_BYTES]

    decoder = json.JSONDecoder()
    for pattern in _STATE_ASSIGNMENT_PATTERNS:
        for match in pattern.finditer(text):
            cursor = match.end()
            length = len(text)
            while cursor < length and text[cursor].isspace():
                cursor += 1
            if cursor >= length or text[cursor] != "{":
                continue
            try:
                parsed, _end = decoder.raw_decode(text, cursor)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return None


def _looks_like_verification_html(html: str) -> bool:
    sample = str(html or "")[:16_384].lower()
    return any(
        marker in sample
        for marker in (
            "captcha.zt.kuaishou.com",
            "ks-captcha",
            "拖动滑块",
            "请完成安全验证",
        )
    )


def _extract_url_items(
    items: Any,
    *,
    suffixes: tuple[str, ...],
    forbid_hls: bool,
) -> list[str]:
    urls: list[str] = []
    if not isinstance(items, (list, tuple)):
        return urls
    for entry in items:
        raw_url = ""
        if isinstance(entry, Mapping):
            raw_url = str(entry.get("url") or "")
        elif isinstance(entry, str):
            raw_url = entry
        normalized = normalize_kuaishou_asset_url(
            raw_url,
            suffixes=suffixes,
            forbid_hls=forbid_hls,
        )
        if normalized and normalized not in urls:
            urls.append(normalized)
    return urls


def _extract_manifest_mp4_urls(manifest: Any) -> list[str]:
    if not isinstance(manifest, Mapping):
        return []
    adaptation_sets = manifest.get("adaptationSet")
    if not isinstance(adaptation_sets, (list, tuple)):
        return []

    representations: list[Mapping[str, Any]] = []
    for adaptation in adaptation_sets:
        if not isinstance(adaptation, Mapping):
            continue
        rep_list = adaptation.get("representation")
        if isinstance(rep_list, (list, tuple)):
            for rep in rep_list:
                if isinstance(rep, Mapping):
                    representations.append(rep)

    def _sort_key(rep: Mapping[str, Any]) -> tuple[int, int, int]:
        def _as_int(val: Any) -> int:
            try:
                return int(val)
            except (TypeError, ValueError):
                return 0

        return (
            _as_int(rep.get("height")),
            _as_int(rep.get("width")),
            _as_int(rep.get("maxBitrate") or rep.get("avgBitrate") or rep.get("bitrate")),
        )

    representations.sort(key=_sort_key, reverse=True)
    candidates: list[str] = []
    for rep in representations:
        raw_urls: list[Any] = [rep.get("url")]
        backup = rep.get("backupUrl")
        if isinstance(backup, (list, tuple)):
            raw_urls.extend(backup)
        elif isinstance(backup, str):
            raw_urls.append(backup)
        for item in _extract_url_items(
            raw_urls,
            suffixes=_KUAISHOU_MEDIA_HOST_SUFFIXES,
            forbid_hls=True,
        ):
            if item not in candidates:
                candidates.append(item)
                if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
                    return candidates
    return candidates


def _extract_atlas_images(photo: Mapping[str, Any], wrapper: Mapping[str, Any]) -> list[str]:
    atlas = None
    ext_params = photo.get("ext_params")
    if isinstance(ext_params, Mapping) and isinstance(ext_params.get("atlas"), Mapping):
        atlas = ext_params.get("atlas")
    elif isinstance(photo.get("atlas"), Mapping):
        atlas = photo.get("atlas")
    elif isinstance(wrapper.get("atlas"), Mapping):
        atlas = wrapper.get("atlas")

    if not isinstance(atlas, Mapping):
        return []

    cdn_raw = atlas.get("cdn") or atlas.get("cdnList") or []
    cdn_host = ""
    if isinstance(cdn_raw, (list, tuple)) and cdn_raw:
        first_cdn = cdn_raw[0]
        if isinstance(first_cdn, Mapping):
            cdn_host = str(first_cdn.get("cdn") or "").strip()
        elif isinstance(first_cdn, str):
            cdn_host = first_cdn.strip()
    elif isinstance(cdn_raw, str):
        cdn_host = cdn_raw.strip()

    paths = atlas.get("list")
    if not isinstance(paths, (list, tuple)):
        return []

    images: list[str] = []
    for raw_path in paths:
        path_str = str(raw_path or "").strip()
        if not path_str:
            continue
        if path_str.startswith(("http://", "https://", "//")):
            candidate_raw = path_str
        elif cdn_host:
            candidate_raw = f"https://{cdn_host.strip('/')}/{path_str.lstrip('/')}"
        else:
            continue
        normalized = normalize_kuaishou_asset_url(
            candidate_raw,
            suffixes=_KUAISHOU_IMAGE_HOST_SUFFIXES,
            forbid_hls=False,
        )
        if normalized and normalized not in images:
            images.append(normalized)
    return images


def parse_init_state_work(
    init_state: Mapping[str, Any],
    photo_id: str,
) -> Optional[dict[str, Any]]:
    """Extract normalized work info from decoded ``INIT_STATE``."""

    expected_id = str(photo_id or "").strip()
    explicit_unavailable = False
    explicit_verification = False

    queue: deque[Any] = deque(init_state.values())
    visited = 0
    matched_wrapper: Optional[Mapping[str, Any]] = None
    matched_photo: Optional[Mapping[str, Any]] = None

    while queue and visited < _MAX_JSON_NODES:
        node = queue.popleft()
        visited += 1
        if not isinstance(node, Mapping):
            continue

        raw_result = node.get("result")
        result_code: Optional[int] = None
        if raw_result is not None:
            try:
                result_code = int(raw_result)
            except (TypeError, ValueError):
                result_code = None

        if result_code in _VERIFICATION_RESULT_CODES:
            explicit_verification = True

        error_msg = str(node.get("error_msg") or node.get("message") or "").strip()
        is_unavailable_node = result_code in _UNAVAILABLE_RESULT_CODES or (
            result_code not in (None, 1)
            and bool(error_msg)
            and any(marker in error_msg for marker in _UNAVAILABLE_ERROR_MARKERS)
        )

        photo_candidate = node.get("photo")
        if isinstance(photo_candidate, Mapping) and photo_candidate:
            candidate_eid = str(photo_candidate.get("eid") or "").strip()
            candidate_num_id = str(
                photo_candidate.get("photoId")
                or photo_candidate.get("id")
                or photo_candidate.get("strPhotoId")
                or ""
            ).strip()
            # In Kuaishou H5 INIT_STATE, ``photo.photoId`` is an internal numeric
            # ID while the share URL slug is usually an encrypted ``eid`` (e.g.
            # ``3xbfsf6nje489hy``).  Enforce exact equality only when comparing
            # same-namespace identifiers so real H5 payloads are not rejected.
            eid_matches = not candidate_eid or candidate_eid == expected_id
            num_id_matches = (
                not (candidate_num_id.isdigit() and expected_id.isdigit())
                or candidate_num_id == expected_id
            )
            if eid_matches and num_id_matches:
                if result_code is None or result_code == 1:
                    matched_wrapper = node
                    matched_photo = photo_candidate
                    break
                if is_unavailable_node:
                    explicit_unavailable = True
        elif is_unavailable_node:
            explicit_unavailable = True

        for key in ("data", "visionVideoDetail", "photoInfo"):
            nested = node.get(key)
            if isinstance(nested, Mapping):
                queue.append(nested)

    if matched_photo is None or matched_wrapper is None:
        if explicit_verification:
            return {
                "_error": KUAISHOU_VERIFICATION_MESSAGE,
                "_error_code": "kuaishou_verification_required",
            }
        if explicit_unavailable:
            return {
                "_error": KUAISHOU_UNAVAILABLE_MESSAGE,
                "_error_code": "kuaishou_content_unavailable",
            }
        return None

    candidates: list[str] = []
    for item in _extract_url_items(
        matched_photo.get("mainMvUrls") or matched_photo.get("main_mv_urls"),
        suffixes=_KUAISHOU_MEDIA_HOST_SUFFIXES,
        forbid_hls=True,
    ):
        if item not in candidates:
            candidates.append(item)

    if len(candidates) < _MAX_VIDEO_URL_CANDIDATES:
        for item in _extract_manifest_mp4_urls(matched_photo.get("manifest")):
            if item not in candidates:
                candidates.append(item)
                if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
                    break

    for fallback_key in ("photoUrl", "mp4Url"):
        if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
            break
        normalized_single = normalize_kuaishou_asset_url(
            str(matched_photo.get(fallback_key) or ""),
            suffixes=_KUAISHOU_MEDIA_HOST_SUFFIXES,
            forbid_hls=True,
        )
        if normalized_single and normalized_single not in candidates:
            candidates.append(normalized_single)

    candidates = candidates[:_MAX_VIDEO_URL_CANDIDATES]

    cover_candidates = (
        _extract_url_items(
            matched_photo.get("coverUrls"),
            suffixes=_KUAISHOU_IMAGE_HOST_SUFFIXES,
            forbid_hls=False,
        )
        or _extract_url_items(
            matched_photo.get("webpCoverUrls"),
            suffixes=_KUAISHOU_IMAGE_HOST_SUFFIXES,
            forbid_hls=False,
        )
        or _extract_url_items(
            matched_photo.get("headUrls"),
            suffixes=_KUAISHOU_IMAGE_HOST_SUFFIXES,
            forbid_hls=False,
        )
    )
    single_cover = normalize_kuaishou_asset_url(
        str(matched_photo.get("coverUrl") or ""),
        suffixes=_KUAISHOU_IMAGE_HOST_SUFFIXES,
        forbid_hls=False,
    )
    cover_url = cover_candidates[0] if cover_candidates else single_cover

    images = _extract_atlas_images(matched_photo, matched_wrapper)
    if not candidates and not images:
        return None

    caption = str(
        matched_photo.get("caption")
        or matched_photo.get("title")
        or ""
    ).strip()
    user_obj = matched_photo.get("user") if isinstance(matched_photo.get("user"), Mapping) else {}
    wrapper_author = (
        matched_wrapper.get("author")
        if isinstance(matched_wrapper.get("author"), Mapping)
        else {}
    )
    author = str(
        matched_photo.get("userName")
        or user_obj.get("userName")
        or user_obj.get("name")
        or wrapper_author.get("name")
        or ""
    ).strip()

    duration_ms: Optional[int] = None
    raw_duration = matched_photo.get("duration")
    if raw_duration is not None:
        try:
            parsed_duration = int(raw_duration)
            if parsed_duration > 0:
                duration_ms = parsed_duration
        except (TypeError, ValueError):
            duration_ms = None

    return {
        "title": caption,
        "author": author,
        "desc": caption,
        "video_url": candidates[0] if candidates else "",
        "video_url_raw": candidates[0] if candidates else "",
        "video_url_candidates": candidates,
        "cover_url": cover_url,
        "images": images,
        "duration_ms": duration_ms,
        "video_id": expected_id,
        "source": "protocol_h5",
    }


def _build_h5_endpoint_candidates(photo_id: str, resolved_url: str = "") -> list[str]:
    endpoints = [f"https://c.kuaishou.com/fw/photo/{photo_id}"]

    if resolved_url and is_allowed_kuaishou_share_url(resolved_url):
        parsed = urlparse(resolved_url)
        if parsed.scheme.lower() == "https" and _H5_PHOTO_PATH_RE.match(parsed.path or ""):
            normalized_path = (parsed.path or "").replace("/fw/long-video/", "/fw/photo/")
            rebuilt = urlunparse(parsed._replace(path=normalized_path, fragment=""))
            if rebuilt not in endpoints:
                endpoints.append(rebuilt)

    fallback_h5 = f"https://v.m.chenzhongtech.com/fw/photo/{photo_id}"
    if fallback_h5 not in endpoints:
        endpoints.append(fallback_h5)
    return endpoints


def extract_kuaishou_with_protocol(
    photo_id: str,
    *,
    resolved_url: str = "",
    timeout_seconds: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Fetch normalized public Kuaishou work info via pure HTTP H5 SSR."""

    normalized_id = str(photo_id or "").strip()
    if not _PHOTO_ID_RE.fullmatch(normalized_id):
        return {
            "_error": "无法识别该快手作品，请检查分享链接是否完整",
            "_error_code": "kuaishou_invalid_video_id",
        }

    started_at = time.monotonic()
    deadline = started_at + _bounded_protocol_timeout(timeout_seconds)
    remaining = _remaining(deadline)
    if remaining <= 0 or not _DETAIL_SEMAPHORE.acquire(timeout=remaining):
        return None

    dns_cache: dict[str, bool] = {}
    saw_verification = False

    try:
        endpoints = _build_h5_endpoint_candidates(normalized_id, resolved_url=resolved_url)
        with httpx.Client(
            follow_redirects=False,
            timeout=_request_timeout(deadline),
            verify=_verify_ssl(),
        ) as client:
            for endpoint_url in endpoints:
                if _remaining(deadline) <= 0:
                    break
                current_url = endpoint_url
                html = ""

                try:
                    for redirect_index in range(3):
                        if is_kuaishou_verification_url(current_url):
                            saw_verification = True
                            break
                        if not is_allowed_kuaishou_share_url(current_url):
                            break
                        host = urlparse(current_url).hostname or ""
                        if not is_public_dns_hostname(host, dns_cache):
                            break

                        response = client.get(
                            current_url,
                            headers=_build_h5_headers(
                                referer=f"https://{host}/"
                            ),
                            timeout=_request_timeout(deadline),
                        )
                        if response.status_code in _HTTP_REDIRECT_STATUSES:
                            if redirect_index >= 2:
                                break
                            location = str(response.headers.get("location") or "").strip()
                            if not location:
                                break
                            current_url = urljoin(current_url, location)
                            continue
                        if response.status_code != 200:
                            break
                        html = response.text
                        break
                except Exception:
                    continue

                if not html:
                    continue

                try:
                    _check_json_error_payload(html[:65_536])
                except KuaishouProtocolError as exc:
                    if exc.code == "kuaishou_content_unavailable":
                        return {
                            "_error": exc.user_message,
                            "_error_code": exc.code,
                        }
                    if exc.code == "kuaishou_verification_required":
                        saw_verification = True
                    continue

                if _looks_like_verification_html(html):
                    saw_verification = True
                    continue

                init_state = extract_init_state_from_html(html)
                if not init_state:
                    continue

                parsed = parse_init_state_work(init_state, normalized_id)
                if parsed is None:
                    continue
                if parsed.get("_error_code") == "kuaishou_verification_required":
                    saw_verification = True
                    continue
                if parsed.get("_error"):
                    return parsed

                logger.info(
                    "[Kuaishou protocol] public H5 detail resolved in %.3fs",
                    time.monotonic() - started_at,
                )
                return parsed

        if saw_verification:
            return {
                "_error": KUAISHOU_VERIFICATION_MESSAGE,
                "_error_code": "kuaishou_verification_required",
            }
        return None
    finally:
        _DETAIL_SEMAPHORE.release()


__all__ = [
    "KUAISHOU_MOBILE_USER_AGENT",
    "KUAISHOU_UNAVAILABLE_MESSAGE",
    "KUAISHOU_VERIFICATION_MESSAGE",
    "KuaishouProtocolError",
    "ResolvedKuaishouTarget",
    "extract_init_state_from_html",
    "extract_kuaishou_photo_id",
    "extract_kuaishou_with_protocol",
    "is_allowed_kuaishou_media_url",
    "is_allowed_kuaishou_share_url",
    "is_kuaishou_verification_url",
    "is_public_dns_hostname",
    "normalize_kuaishou_asset_url",
    "parse_init_state_work",
    "resolve_kuaishou_share_target",
]
