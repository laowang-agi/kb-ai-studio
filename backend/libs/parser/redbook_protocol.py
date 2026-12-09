"""Bounded pure-HTTP protocol extraction for public Xiaohongshu (Redbook) works.

Xiaohongshu share links carry a signed ``xsec_token`` parameter bound to its
issuing ``xsec_source`` (for example ``pc_share`` / ``pc_feed`` on web links or
``app_share`` after resolving an ``xhslink.com`` short URL).  Preserving the
original ``xsec_token`` and ``xsec_source`` pair over a single stateless HTTP
request returns server-rendered ``window.__INITIAL_STATE__`` containing full
multi-CDN H.264 stream URLs without launching a browser or solving challenges.

No browser simulation, Playwright, or CAPTCHA workarounds are used here.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import socket
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Optional
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import httpx


logger = logging.getLogger(__name__)

REDBOOK_DESKTOP_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
REDBOOK_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) "
    "Version/17.5 Mobile/15E148 Safari/604.1"
)
REDBOOK_UNAVAILABLE_MESSAGE = (
    "该小红书作品暂时无法访问，可能已删除、设为私密或分享链接已过期"
)
REDBOOK_TOKEN_REQUIRED_MESSAGE = (
    "小红书链接缺少安全令牌，请从手机小红书或网页端点击「分享-复制链接」粘贴完整分享口令"
)
REDBOOK_VERIFICATION_MESSAGE = (
    "小红书要求进行安全验证，暂时无法自动解析，请重新复制最新分享链接后再试"
)

_NOTE_ID_RE = re.compile(r"^[0-9a-fA-F]{24}$")
_NOTE_PATH_PATTERNS = (
    re.compile(r"^/explore/([0-9a-fA-F]{24})(?:[/?#]|$)"),
    re.compile(r"^/discovery/item/([0-9a-fA-F]{24})(?:[/?#]|$)"),
    re.compile(r"^/item/([0-9a-fA-F]{24})(?:[/?#]|$)"),
    re.compile(r"^/user/profile/[0-9a-fA-F]{16,32}/([0-9a-fA-F]{24})(?:[/?#]|$)"),
)
_INITIAL_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*")

_REDBOOK_SHARE_HOST_SUFFIXES = (
    "xiaohongshu.com",
    "xhslink.com",
)
_REDBOOK_MEDIA_HOST_SUFFIXES = (
    "xhscdn.com",
    "xiaohongshu.com",
)
_REDBOOK_IMAGE_HOST_SUFFIXES = _REDBOOK_MEDIA_HOST_SUFFIXES
_ORIGIN_CDN_HOSTS = (
    "sns-video-bd.xhscdn.com",
    "sns-video-hw.xhscdn.com",
)
_WINDOWS_PROXY_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fdfe:dcba:9876::/48"),
)

_HTTP_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
_MAX_SHARE_REDIRECTS = 5
_MAX_HTML_BYTES = 4 * 1024 * 1024
_MAX_VIDEO_URL_CANDIDATES = 6
_DETAIL_SEMAPHORE = threading.BoundedSemaphore(4)


class RedbookProtocolError(RuntimeError):
    """A safe, classified error from pure-HTTP Xiaohongshu protocol parsing."""

    def __init__(self, code: str, user_message: str) -> None:
        super().__init__(user_message)
        self.code = str(code or "redbook_parse_failed")
        self.error_code = self.code.upper()
        self.user_message = str(user_message or "小红书链接解析失败，请稍后重试")


@dataclass(frozen=True)
class ResolvedRedbookTarget:
    note_id: str
    resolved_url: str


def _bounded_protocol_timeout(value: Optional[float] = None) -> float:
    if value is None:
        raw = os.getenv("APP_REDBOOK_PROTOCOL_TIMEOUT_SECONDS", "8.0")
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
        raise TimeoutError("Redbook protocol deadline exceeded")
    return httpx.Timeout(
        remaining,
        connect=min(remaining, 3.0),
        pool=min(remaining, 1.0),
    )


def _verify_ssl() -> bool:
    return os.getenv("REDBOOK_VERIFY_SSL", "1").lower() not in {
        "0",
        "false",
        "no",
    }


def _optional_cookie_header() -> str:
    raw = str(os.getenv("APP_REDBOOK_COOKIE") or "").strip()
    if not raw or len(raw) > 8192:
        return ""
    if any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in raw):
        return ""
    return raw


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    normalized = str(host or "").strip().lower().rstrip(".")
    return any(
        normalized == suffix or normalized.endswith(f".{suffix}")
        for suffix in suffixes
    )


def is_allowed_redbook_share_url(url: str) -> bool:
    """Return whether *url* is an official Xiaohongshu or xhslink share URL."""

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
    return _host_matches(parsed.hostname or "", _REDBOOK_SHARE_HOST_SUFFIXES)


def _classify_blocked_or_404_url(url: str, *, had_xsec_token: bool) -> Optional[tuple[str, str]]:
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return None
    path = (parsed.path or "").lower()
    query_raw = (parsed.query or "").lower()

    if "website-login/captcha" in path or "verifytype=" in query_raw:
        if not had_xsec_token:
            return ("redbook_token_required", REDBOOK_TOKEN_REQUIRED_MESSAGE)
        return ("redbook_verification_required", REDBOOK_VERIFICATION_MESSAGE)

    if "/404/sec_" in path or "xhs_sec_server" in query_raw or "error_code=300031" in query_raw:
        if not had_xsec_token:
            return ("redbook_token_required", REDBOOK_TOKEN_REQUIRED_MESSAGE)
        return ("redbook_content_unavailable", REDBOOK_UNAVAILABLE_MESSAGE)

    if path == "/404" or path.startswith("/404/"):
        return ("redbook_content_unavailable", REDBOOK_UNAVAILABLE_MESSAGE)

    return None


def is_public_dns_hostname(
    host: str,
    cache: Optional[dict[str, bool]] = None,
) -> bool:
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


def normalize_redbook_asset_url(
    url: str,
    *,
    suffixes: tuple[str, ...] = _REDBOOK_MEDIA_HOST_SUFFIXES,
    forbid_hls: bool = False,
) -> str:
    """Normalize and validate an HTTPS Xiaohongshu media or image CDN URL."""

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


def is_allowed_redbook_media_url(url: str) -> bool:
    return bool(
        normalize_redbook_asset_url(
            url,
            suffixes=_REDBOOK_MEDIA_HOST_SUFFIXES,
            forbid_hls=True,
        )
    )


def extract_redbook_note_id(url: str) -> str:
    """Extract the 24-hex Xiaohongshu ``noteId`` from a work URL if present."""

    if not is_allowed_redbook_share_url(url):
        return ""
    try:
        parsed = urlparse(str(url or ""))
    except Exception:
        return ""
    host = (parsed.hostname or "").lower().rstrip(".")
    if _host_matches(host, ("xhslink.com",)):
        return ""

    path = parsed.path or ""
    for pattern in _NOTE_PATH_PATTERNS:
        match = pattern.match(path)
        if match:
            candidate = match.group(1).lower()
            if _NOTE_ID_RE.fullmatch(candidate):
                return candidate
    return ""


def _url_has_xsec_token(url: str) -> bool:
    try:
        query = parse_qs(urlparse(str(url or "")).query or "")
    except Exception:
        return False
    return any(str(v or "").strip() for v in query.get("xsec_token", ()))


def _build_headers(*, mobile: bool, cookie: str = "") -> dict[str, str]:
    headers = {
        "User-Agent": REDBOOK_MOBILE_USER_AGENT if mobile else REDBOOK_DESKTOP_USER_AGENT,
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Referer": "https://www.xiaohongshu.com/",
    }
    if cookie:
        headers["Cookie"] = cookie
    return headers


def resolve_redbook_share_target(
    url: str,
    *,
    timeout_seconds: Optional[float] = None,
) -> ResolvedRedbookTarget:
    """Resolve an ``xhslink.com`` or ``xiaohongshu.com`` share link to ``(note_id, url)``."""

    current_url = str(url or "").strip()
    initial_has_token = _url_has_xsec_token(current_url)

    blocked = _classify_blocked_or_404_url(
        current_url,
        had_xsec_token=initial_has_token,
    )
    if blocked:
        raise RedbookProtocolError(blocked[0], blocked[1])

    if not is_allowed_redbook_share_url(current_url):
        raise RedbookProtocolError(
            "unsupported_url",
            "仅支持有效的小红书分享链接",
        )

    direct_id = extract_redbook_note_id(current_url)
    if direct_id:
        return ResolvedRedbookTarget(note_id=direct_id, resolved_url=current_url)

    deadline = time.monotonic() + _bounded_protocol_timeout(timeout_seconds)
    dns_cache: dict[str, bool] = {}

    with httpx.Client(
        follow_redirects=False,
        timeout=_request_timeout(deadline),
        verify=_verify_ssl(),
    ) as client:
        for redirect_index in range(_MAX_SHARE_REDIRECTS + 1):
            seen_token = initial_has_token or _url_has_xsec_token(current_url)
            blocked = _classify_blocked_or_404_url(
                current_url,
                had_xsec_token=seen_token,
            )
            if blocked:
                raise RedbookProtocolError(blocked[0], blocked[1])

            if not is_allowed_redbook_share_url(current_url):
                raise RedbookProtocolError(
                    "unsafe_redirect",
                    "分享链接跳转到了不受支持的页面",
                )
            current_host = urlparse(current_url).hostname or ""
            if not is_public_dns_hostname(current_host, dns_cache):
                raise RedbookProtocolError(
                    "unsafe_redirect",
                    "分享链接跳转到了不受支持的页面",
                )

            found_id = extract_redbook_note_id(current_url)
            if found_id:
                return ResolvedRedbookTarget(
                    note_id=found_id,
                    resolved_url=current_url,
                )

            response = client.get(
                current_url,
                headers=_build_headers(mobile=True),
                timeout=_request_timeout(deadline),
            )
            if response.status_code in _HTTP_REDIRECT_STATUSES:
                if redirect_index >= _MAX_SHARE_REDIRECTS:
                    raise RedbookProtocolError(
                        "redirect_loop",
                        "分享链接跳转次数过多，请重新复制后再试",
                    )
                location = str(response.headers.get("location") or "").strip()
                if not location:
                    raise RedbookProtocolError(
                        "redirect_missing",
                        "分享链接未返回有效的作品地址",
                    )
                current_url = urljoin(current_url, location)
                continue

            if response.status_code == 404:
                raise RedbookProtocolError(
                    "redbook_content_unavailable",
                    REDBOOK_UNAVAILABLE_MESSAGE,
                )
            raise RedbookProtocolError(
                "redbook_invalid_video_id",
                "无法识别该小红书作品，请检查分享链接是否完整",
            )

    raise RedbookProtocolError(
        "redirect_loop",
        "分享链接跳转次数过多，请重新复制后再试",
    )


def extract_initial_state_from_html(html: str) -> Optional[dict[str, Any]]:
    """Decode ``window.__INITIAL_STATE__`` safely without corrupting string literals."""

    text = str(html or "")
    if not text:
        return None
    if len(text) > _MAX_HTML_BYTES:
        text = text[:_MAX_HTML_BYTES]

    match = _INITIAL_STATE_RE.search(text)
    if not match:
        return None

    cursor = match.end()
    length = len(text)
    while cursor < length and text[cursor].isspace():
        cursor += 1
    if cursor >= length or text[cursor] != "{":
        return None

    out: list[str] = []
    depth = 0
    in_string = False
    escape_next = False
    idx = cursor

    while idx < length:
        ch = text[idx]
        if in_string:
            out.append(ch)
            if escape_next:
                escape_next = False
            elif ch == "\\":
                escape_next = True
            elif ch == '"':
                in_string = False
            idx += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            idx += 1
            continue

        if ch == "{":
            depth += 1
            out.append(ch)
            idx += 1
            continue
        if ch == "}":
            depth -= 1
            out.append(ch)
            idx += 1
            if depth == 0:
                break
            continue

        # Replace bare JS literals ``undefined``, ``NaN``, ``Infinity`` outside strings.
        replaced = False
        for token in ("undefined", "Infinity", "NaN"):
            tok_len = len(token)
            if text.startswith(token, idx):
                prev_ch = text[idx - 1] if idx > cursor else " "
                next_ch = text[idx + tok_len] if (idx + tok_len) < length else " "
                prev_boundary = not (prev_ch.isalnum() or prev_ch in "_$")
                next_boundary = not (next_ch.isalnum() or next_ch in "_$")
                if prev_boundary and next_boundary:
                    out.append("null")
                    idx += tok_len
                    replaced = True
                    break
        if replaced:
            continue

        out.append(ch)
        idx += 1

    if depth != 0:
        return None

    try:
        parsed = json.loads("".join(out))
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _select_note_object(
    state: Mapping[str, Any],
    note_id: str,
) -> Optional[Mapping[str, Any]]:
    expected = str(note_id or "").strip().lower()

    # 1. Mobile H5 structure: state.noteData.data.noteData
    note_data_root = state.get("noteData")
    if isinstance(note_data_root, Mapping):
        inner_data = note_data_root.get("data")
        if isinstance(inner_data, Mapping):
            candidate = inner_data.get("noteData")
            if isinstance(candidate, Mapping) and candidate:
                cid = str(candidate.get("noteId") or candidate.get("id") or "").strip().lower()
                if not cid or cid == expected:
                    return candidate

    # 2. PC Web structure: state.note.noteDetailMap[noteId].note
    note_root = state.get("note")
    if isinstance(note_root, Mapping):
        detail_map = note_root.get("noteDetailMap")
        if isinstance(detail_map, Mapping):
            for key, entry in detail_map.items():
                if not isinstance(entry, Mapping):
                    continue
                note_obj = entry.get("note")
                if not isinstance(note_obj, Mapping) or not note_obj:
                    continue
                cid = str(
                    note_obj.get("noteId") or note_obj.get("id") or key or ""
                ).strip().lower()
                if cid == expected:
                    return note_obj
            # Fallback if noteDetailMap used a single non-placeholder key
            for key, entry in detail_map.items():
                if str(key).lower() in {"", "undefined", "null"} or not isinstance(entry, Mapping):
                    continue
                note_obj = entry.get("note")
                if isinstance(note_obj, Mapping) and note_obj:
                    return note_obj

    return None


def parse_redbook_initial_state(
    state: Mapping[str, Any],
    note_id: str,
) -> Optional[dict[str, Any]]:
    """Extract normalized video/image note metadata from ``__INITIAL_STATE__``."""

    note_obj = _select_note_object(state, note_id)
    if not note_obj:
        note_root = state.get("note")
        if isinstance(note_root, Mapping) and note_root.get("serverRequestInfo"):
            err_code = (note_root.get("serverRequestInfo") or {}).get("errCode")
            if err_code not in (None, 0, "0"):
                return {
                    "_error": REDBOOK_UNAVAILABLE_MESSAGE,
                    "_error_code": "redbook_content_unavailable",
                }
        return None

    video_obj = note_obj.get("video") if isinstance(note_obj.get("video"), Mapping) else {}
    media_obj = video_obj.get("media") if isinstance(video_obj.get("media"), Mapping) else {}
    stream_obj = media_obj.get("stream") if isinstance(media_obj.get("stream"), Mapping) else {}

    h264_streams: list[Mapping[str, Any]] = []
    raw_h264 = stream_obj.get("h264")
    if isinstance(raw_h264, (list, tuple)):
        for item in raw_h264:
            if isinstance(item, Mapping):
                h264_streams.append(item)

    def _stream_sort_key(item: Mapping[str, Any]) -> tuple[int, int, int]:
        def _as_int(val: Any) -> int:
            try:
                return int(val)
            except (TypeError, ValueError):
                return 0

        return (
            _as_int(item.get("height")),
            _as_int(item.get("width")),
            _as_int(item.get("avgBitrate") or item.get("videoBitrate") or item.get("size")),
        )

    h264_streams.sort(key=_stream_sort_key, reverse=True)

    candidates: list[str] = []
    for item in h264_streams:
        raw_urls: list[Any] = [item.get("masterUrl")]
        backups = item.get("backupUrls") or item.get("backupUrl")
        if isinstance(backups, (list, tuple)):
            raw_urls.extend(backups)
        elif isinstance(backups, str):
            raw_urls.append(backups)
        for raw_u in raw_urls:
            normalized = normalize_redbook_asset_url(
                str(raw_u or ""),
                suffixes=_REDBOOK_MEDIA_HOST_SUFFIXES,
                forbid_hls=True,
            )
            if normalized and normalized not in candidates:
                candidates.append(normalized)
                if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
                    break
        if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
            break

    # Append unwatermarked originVideoKey CDN URLs as additional fallbacks
    consumer = video_obj.get("consumer") if isinstance(video_obj.get("consumer"), Mapping) else {}
    origin_key = str(consumer.get("originVideoKey") or "").strip().lstrip("/")
    if origin_key and ".." not in origin_key:
        for cdn_host in _ORIGIN_CDN_HOSTS:
            if len(candidates) >= _MAX_VIDEO_URL_CANDIDATES:
                break
            normalized_origin = normalize_redbook_asset_url(
                f"https://{cdn_host}/{origin_key}",
                suffixes=_REDBOOK_MEDIA_HOST_SUFFIXES,
                forbid_hls=True,
            )
            if normalized_origin and normalized_origin not in candidates:
                candidates.append(normalized_origin)

    # Extract imageList for covers and image-atlas notes
    images: list[str] = []
    raw_images = note_obj.get("imageList")
    if isinstance(raw_images, (list, tuple)):
        for img in raw_images:
            if not isinstance(img, Mapping):
                continue
            for key in ("urlDefault", "urlPre", "url"):
                normalized_img = normalize_redbook_asset_url(
                    str(img.get(key) or ""),
                    suffixes=_REDBOOK_IMAGE_HOST_SUFFIXES,
                    forbid_hls=False,
                )
                if normalized_img:
                    if normalized_img not in images:
                        images.append(normalized_img)
                    break

    cover_obj = video_obj.get("cover") if isinstance(video_obj.get("cover"), Mapping) else {}
    cover_url = ""
    for raw_cover in (
        images[0] if images else "",
        cover_obj.get("urlDefault"),
        cover_obj.get("url"),
    ):
        normalized_cover = normalize_redbook_asset_url(
            str(raw_cover or ""),
            suffixes=_REDBOOK_IMAGE_HOST_SUFFIXES,
            forbid_hls=False,
        )
        if normalized_cover:
            cover_url = normalized_cover
            break

    note_type = str(note_obj.get("type") or "").strip().lower()
    if not candidates and not images:
        return None

    title_raw = str(note_obj.get("title") or "").strip()
    desc_raw = str(note_obj.get("desc") or "").strip()
    title = title_raw or desc_raw
    desc = desc_raw or title_raw

    user_obj = note_obj.get("user") if isinstance(note_obj.get("user"), Mapping) else {}
    author = str(
        user_obj.get("nickname")
        or user_obj.get("nickName")
        or ""
    ).strip()

    duration_ms: Optional[int] = None
    capa_obj = video_obj.get("capa") if isinstance(video_obj.get("capa"), Mapping) else {}
    raw_duration_sec = capa_obj.get("duration") or video_obj.get("duration")
    if raw_duration_sec is not None:
        try:
            sec_val = float(raw_duration_sec)
            if sec_val > 0:
                duration_ms = int(round(sec_val * 1000))
        except (TypeError, ValueError):
            duration_ms = None

    return {
        "title": title,
        "author": author,
        "desc": desc,
        "video_url": candidates[0] if candidates else "",
        "video_url_raw": candidates[0] if candidates else "",
        "video_url_candidates": candidates,
        "cover_url": cover_url,
        "images": images if (not candidates or note_type == "normal") else [],
        "duration_ms": duration_ms,
        "note_type": note_type or ("video" if candidates else "normal"),
        "video_id": str(note_id).lower(),
        "source": "protocol_ssr",
    }


def _build_ssr_attempt_plan(note_id: str, resolved_url: str) -> list[tuple[str, bool]]:
    """Build ``(url, is_mobile_ua)`` attempts preserving ``xsec_token`` & ``xsec_source``."""

    parsed = urlparse(str(resolved_url or ""))
    query_str = parsed.query or ""
    query_map = parse_qs(query_str)
    xsec_source = str((query_map.get("xsec_source") or [""])[0] or "").lower()
    path_lower = (parsed.path or "").lower()

    query_suffix = f"?{query_str}" if query_str else ""
    pc_explore_url = f"https://www.xiaohongshu.com/explore/{note_id}{query_suffix}"
    mobile_item_url = f"https://www.xiaohongshu.com/discovery/item/{note_id}{query_suffix}"

    prefer_mobile = (
        "/discovery/item/" in path_lower
        or "app" in xsec_source
        or "ios" in xsec_source
        or "android" in xsec_source
    )

    plan: list[tuple[str, bool]] = []
    if prefer_mobile:
        plan.append((mobile_item_url, True))
        plan.append((pc_explore_url, False))
    else:
        plan.append((pc_explore_url, False))
        plan.append((mobile_item_url, True))

    # If the incoming URL had xsec_token without xsec_source, add explicit pc_share fallback
    if query_map.get("xsec_token") and not xsec_source:
        patched_q = urlencode(
            {"xsec_token": query_map["xsec_token"][0], "xsec_source": "pc_share"}
        )
        fallback_pc = f"https://www.xiaohongshu.com/explore/{note_id}?{patched_q}"
        if (fallback_pc, False) not in plan:
            plan.append((fallback_pc, False))

    return plan


def extract_redbook_with_protocol(
    note_id: str,
    *,
    resolved_url: str = "",
    timeout_seconds: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Fetch normalized public Xiaohongshu work info via pure HTTP SSR."""

    normalized_id = str(note_id or "").strip().lower()
    if not _NOTE_ID_RE.fullmatch(normalized_id):
        return {
            "_error": "无法识别该小红书作品，请检查分享链接是否完整",
            "_error_code": "redbook_invalid_video_id",
        }

    started_at = time.monotonic()
    deadline = started_at + _bounded_protocol_timeout(timeout_seconds)
    remaining = _remaining(deadline)
    if remaining <= 0 or not _DETAIL_SEMAPHORE.acquire(timeout=remaining):
        return None

    had_xsec_token = _url_has_xsec_token(resolved_url)
    optional_cookie = _optional_cookie_header()
    dns_cache: dict[str, bool] = {}
    last_classified_error: Optional[tuple[str, str]] = None

    try:
        plan = _build_ssr_attempt_plan(normalized_id, resolved_url)
        cookie_variants = [""] + ([optional_cookie] if optional_cookie else [])

        with httpx.Client(
            follow_redirects=False,
            timeout=_request_timeout(deadline),
            verify=_verify_ssl(),
        ) as client:
            for cookie_value in cookie_variants:
                for target_url, use_mobile_ua in plan:
                    if _remaining(deadline) <= 0:
                        break
                    host = urlparse(target_url).hostname or ""
                    if not is_public_dns_hostname(host, dns_cache):
                        return {
                            "_error": "分享链接跳转到了不受支持的页面",
                            "_error_code": "unsafe_redirect",
                        }
                    try:
                        response = client.get(
                            target_url,
                            headers=_build_headers(
                                mobile=use_mobile_ua,
                                cookie=cookie_value,
                            ),
                            timeout=_request_timeout(deadline),
                        )
                    except Exception:
                        continue

                    if response.status_code in _HTTP_REDIRECT_STATUSES:
                        location = urljoin(
                            target_url,
                            str(response.headers.get("location") or "").strip(),
                        )
                        classified = _classify_blocked_or_404_url(
                            location,
                            had_xsec_token=had_xsec_token,
                        )
                        if classified:
                            last_classified_error = classified
                        continue

                    if response.status_code == 404:
                        last_classified_error = (
                            "redbook_content_unavailable",
                            REDBOOK_UNAVAILABLE_MESSAGE,
                        )
                        continue
                    if response.status_code != 200:
                        continue

                    html = response.text
                    if "notFoundPage" in html and "noteDetailMap" not in html and "noteData" not in html:
                        last_classified_error = (
                            "redbook_content_unavailable",
                            REDBOOK_UNAVAILABLE_MESSAGE,
                        )
                        continue

                    state = extract_initial_state_from_html(html)
                    if not state:
                        continue

                    parsed = parse_redbook_initial_state(state, normalized_id)
                    if parsed is None:
                        continue
                    if parsed.get("_error"):
                        last_classified_error = (
                            str(parsed.get("_error_code") or "redbook_content_unavailable"),
                            str(parsed.get("_error") or REDBOOK_UNAVAILABLE_MESSAGE),
                        )
                        continue

                    logger.info(
                        "[Redbook protocol] public SSR detail resolved in %.3fs",
                        time.monotonic() - started_at,
                    )
                    return parsed

        if last_classified_error:
            return {
                "_error": last_classified_error[1],
                "_error_code": last_classified_error[0],
            }
        if not had_xsec_token:
            return {
                "_error": REDBOOK_TOKEN_REQUIRED_MESSAGE,
                "_error_code": "redbook_token_required",
            }
        return None
    finally:
        _DETAIL_SEMAPHORE.release()


__all__ = [
    "REDBOOK_DESKTOP_USER_AGENT",
    "REDBOOK_MOBILE_USER_AGENT",
    "REDBOOK_TOKEN_REQUIRED_MESSAGE",
    "REDBOOK_UNAVAILABLE_MESSAGE",
    "REDBOOK_VERIFICATION_MESSAGE",
    "RedbookProtocolError",
    "ResolvedRedbookTarget",
    "extract_initial_state_from_html",
    "extract_redbook_note_id",
    "extract_redbook_with_protocol",
    "is_allowed_redbook_media_url",
    "is_allowed_redbook_share_url",
    "is_public_dns_hostname",
    "normalize_redbook_asset_url",
    "parse_redbook_initial_state",
    "resolve_redbook_share_target",
]
