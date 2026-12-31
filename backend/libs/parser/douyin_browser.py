"""Browser-backed extraction for public Douyin share pages.

Douyin no longer embeds the public work payload in the legacy
``window._ROUTER_DATA.videoInfoRes`` field on every page.  This module keeps
the compatibility parser small by providing a bounded, anonymous browser
fallback which observes the same public JSON response used by the page.

The browser context is intentionally ephemeral.  It never imports publishing
account cookies, never persists storage state, blocks media/image/font
downloads, and stops when Douyin asks for an interactive verification.
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
import threading
import time
from collections import deque
from collections.abc import Mapping
from typing import Any, Callable, Optional
from urllib.parse import urlparse


_VIDEO_ID_RE = re.compile(r"^\d{15,22}$")
_PAGE_VIDEO_PATH_RE = re.compile(r"^/video/(\d{15,22})(?:[/?#]|$)")
_DOUYIN_PAGE_HOST_SUFFIXES = ("douyin.com", "iesdouyin.com")
_DOUYIN_MEDIA_HOST_SUFFIXES = (
    "douyin.com",
    "douyinvod.com",
    "aweme.snssdk.com",
    "bytecdn.cn",
)
_DOUYIN_IMAGE_HOST_SUFFIXES = (
    "douyin.com",
    "douyinpic.com",
    "byteimg.com",
)
_DOUYIN_SUBRESOURCE_HOST_SUFFIXES = (
    "douyin.com",
    "iesdouyin.com",
    "douyinstatic.com",
    "bytescm.com",
    "bytegoofy.com",
    "byteimg.com",
    "bytecdn.cn",
    "snssdk.com",
)
_DOUYIN_DNS_HOST_SUFFIXES = tuple(
    dict.fromkeys(
        _DOUYIN_PAGE_HOST_SUFFIXES
        + _DOUYIN_MEDIA_HOST_SUFFIXES
        + _DOUYIN_IMAGE_HOST_SUFFIXES
        + _DOUYIN_SUBRESOURCE_HOST_SUFFIXES
    )
)
_WINDOWS_PROXY_FAKE_IP_NETWORKS = (
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fdfe:dcba:9876::/48"),
)
_BLOCKED_RESOURCE_TYPES = {"media", "image", "font"}
_DETAIL_PATH_MARKER = "/aweme/v"
_MAX_JSON_NODES = 10_000
_MAX_VIDEO_RENDITIONS = 3
_MAX_URLS_PER_RENDITION = 2
_MAX_VIDEO_URL_CANDIDATES = _MAX_VIDEO_RENDITIONS * _MAX_URLS_PER_RENDITION
_BROWSER_SEMAPHORE = threading.BoundedSemaphore(value=1)
CONTENT_UNAVAILABLE_MESSAGE = (
    "该抖音作品暂时无法访问，可能已删除、设为私密或限制分享"
)
_CONTENT_UNAVAILABLE_MARKERS = (
    "不可访问",
    "无法访问",
    "不可查看",
    "无法查看",
    "已删除",
    "不存在",
    "已下架",
    "私密",
    "权限",
    "违规",
    "审核",
    "not available",
    "unavailable",
    "not found",
    "deleted",
    "private",
    "permission",
)


class DouyinBrowserError(RuntimeError):
    """A safe, classified error from the anonymous browser fallback."""

    def __init__(self, code: str, user_message: str) -> None:
        super().__init__(user_message)
        self.code = str(code or "douyin_browser_error")
        self.error_code = self.code.upper()
        self.user_message = str(user_message or "抖音链接解析失败，请稍后重试")


def _bounded_timeout(value: Optional[float] = None) -> float:
    if value is None:
        raw = os.getenv("APP_DOUYIN_BROWSER_TIMEOUT_SECONDS", "30")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 30.0
    return max(8.0, min(float(value), 60.0))


def _host_matches(host: str, suffixes: tuple[str, ...]) -> bool:
    normalized = str(host or "").strip().lower().rstrip(".")
    return any(
        normalized == suffix or normalized.endswith(f".{suffix}")
        for suffix in suffixes
    )


def is_allowed_douyin_page_url(url: str) -> bool:
    """Return whether *url* is a public HTTPS Douyin page URL."""

    try:
        parsed = urlparse(str(url or ""))
        port = parsed.port
    except Exception:
        return False
    return (
        parsed.scheme.lower() == "https"
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
        and _host_matches(parsed.hostname or "", _DOUYIN_PAGE_HOST_SUFFIXES)
    )


def _page_video_id(url: str) -> str:
    """Return the exact work id represented by a public Douyin video page."""

    if not is_allowed_douyin_page_url(url):
        return ""
    try:
        match = _PAGE_VIDEO_PATH_RE.match(urlparse(str(url or "")).path or "")
    except Exception:
        return ""
    return match.group(1) if match else ""


def _is_allowed_asset_url(url: str, suffixes: tuple[str, ...]) -> bool:
    try:
        parsed = urlparse(str(url or ""))
        port = parsed.port
    except Exception:
        return False
    return (
        parsed.scheme.lower() == "https"
        and parsed.username is None
        and parsed.password is None
        and port in (None, 443)
        and _host_matches(parsed.hostname or "", suffixes)
    )


def is_allowed_douyin_media_url(url: str) -> bool:
    """Return whether a media URL has a safe Douyin HTTPS authority."""

    return _is_allowed_asset_url(url, _DOUYIN_MEDIA_HOST_SUFFIXES)


def is_public_dns_hostname(
    host: str,
    cache: Optional[dict[str, bool]] = None,
) -> bool:
    """Resolve *host* and require every returned address to be globally routable."""

    normalized_host = str(host or "").strip().lower().rstrip(".")
    if not normalized_host:
        return False
    if cache is not None and normalized_host in cache:
        return bool(cache[normalized_host])

    is_public = False
    try:
        try:
            addresses = [ipaddress.ip_address(normalized_host.strip("[]"))]
        except ValueError:
            resolved = socket.getaddrinfo(
                normalized_host,
                443,
                type=socket.SOCK_STREAM,
            )
            addresses = list(
                {
                    ipaddress.ip_address(str(item[4][0]).split("%", 1)[0])
                    for item in resolved
                    if item[4]
                }
            )
        allow_windows_proxy_fake_ip = os.name == "nt" and _host_matches(
            normalized_host, _DOUYIN_DNS_HOST_SUFFIXES
        )
        is_public = bool(addresses) and all(
            (
                allow_windows_proxy_fake_ip
                and any(
                    address.version == network.version and address in network
                    for network in _WINDOWS_PROXY_FAKE_IP_NETWORKS
                )
            )
            or (
                address.is_global
                and not address.is_multicast
                and not address.is_unspecified
                and not address.is_reserved
                and not address.is_loopback
                and not address.is_link_local
                and not address.is_private
            )
            for address in addresses
        )
    except Exception:
        is_public = False

    if cache is not None:
        cache[normalized_host] = is_public
    return is_public


def _is_private_literal_url(url: str) -> bool:
    """Reject literal private/reserved IP requests initiated by the page."""

    try:
        host = urlparse(str(url or "")).hostname
        if not host:
            return False
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    except Exception:
        return True
    return not address.is_global


def _dedupe_allowed_urls(
    values: Any,
    *,
    suffixes: tuple[str, ...],
) -> list[str]:
    urls: list[str] = []
    if not isinstance(values, (list, tuple)):
        return urls
    for value in values:
        candidate = str(value or "").strip()
        if not candidate or candidate in urls:
            continue
        if _is_allowed_asset_url(candidate, suffixes):
            urls.append(candidate)
    return urls


def find_aweme_detail(payload: Any, video_id: str) -> Optional[dict[str, Any]]:
    """Find the target work object in a bounded Douyin JSON response tree."""

    expected_id = str(video_id or "")
    if not _VIDEO_ID_RE.fullmatch(expected_id):
        return None

    queue: deque[Any] = deque([payload])
    visited = 0
    while queue and visited < _MAX_JSON_NODES:
        node = queue.popleft()
        visited += 1
        if isinstance(node, Mapping):
            if str(node.get("aweme_id") or "") == expected_id and (
                isinstance(node.get("video"), Mapping)
                or isinstance(node.get("images"), list)
            ):
                return dict(node)

            # Prefer the stable product containers before walking auxiliary
            # fields such as comments or recommendations.
            for key in (
                "aweme_detail",
                "aweme_info",
                "aweme_list",
                "item_list",
                "data",
            ):
                value = node.get(key)
                if isinstance(value, (Mapping, list, tuple)):
                    queue.append(value)
            preferred = {
                "aweme_detail",
                "aweme_info",
                "aweme_list",
                "item_list",
                "data",
            }
            for key, value in node.items():
                if key in preferred:
                    continue
                if isinstance(value, (Mapping, list, tuple)):
                    queue.append(value)
        elif isinstance(node, (list, tuple)):
            queue.extend(node)
    return None


def is_exact_content_unavailable(payload: Any, video_id: str) -> bool:
    """Match only the target work's top-level detail filtering contract."""

    if not isinstance(payload, Mapping):
        return False
    raw_status = payload.get("status_code")
    try:
        status_code = int(raw_status)
    except (TypeError, ValueError):
        return False
    if (
        status_code != 0
        or "aweme_detail" not in payload
        or payload.get("aweme_detail") is not None
    ):
        return False
    filter_detail = payload.get("filter_detail")
    return isinstance(filter_detail, Mapping) and str(
        filter_detail.get("aweme_id") or ""
    ) == str(video_id or "")


def is_explicit_content_unavailable(payload: Any, video_id: str = "") -> bool:
    """Detect an explicit unavailable result without exposing platform text.

    Douyin has used both ``filter_list`` and ``status_code``/``status_msg``
    across its public page contracts.  Only a small set of known wrapper keys
    is traversed so unrelated recommendation or comment status objects cannot
    turn a valid work into a false unavailable result.
    """

    if video_id and is_exact_content_unavailable(payload, video_id):
        return True

    queue: deque[Any] = deque([payload])
    visited = 0
    while queue and visited < 64:
        node = queue.popleft()
        visited += 1
        if not isinstance(node, Mapping):
            continue

        filter_list = node.get("filter_list")
        if isinstance(filter_list, (list, tuple)) and len(filter_list) > 0:
            return True

        raw_status_code = node.get("status_code")
        status_message = str(node.get("status_msg") or "").strip().lower()
        status_is_error = False
        if raw_status_code not in (None, ""):
            try:
                status_is_error = int(raw_status_code) != 0
            except (TypeError, ValueError):
                status_is_error = bool(str(raw_status_code).strip())
        if status_is_error and status_message:
            return True
        if status_message and any(
            marker in status_message for marker in _CONTENT_UNAVAILABLE_MARKERS
        ):
            return True

        for key in (
            "data",
            "videoInfoRes",
            "video_info_res",
            "aweme_detail",
            "aweme_info",
        ):
            value = node.get(key)
            if isinstance(value, Mapping):
                queue.append(value)
    return False


def _play_addr_urls(play_addr: Any) -> list[str]:
    if not isinstance(play_addr, Mapping):
        return []
    return _dedupe_allowed_urls(
        play_addr.get("url_list"), suffixes=_DOUYIN_MEDIA_HOST_SUFFIXES
    )


def _select_h264_play_urls(video: Any) -> list[str]:
    """Prefer the highest-resolution H.264 rendition from a work payload."""

    if not isinstance(video, Mapping):
        return []

    ranked: list[tuple[tuple[int, int], list[str]]] = []
    bit_rates = video.get("bit_rate")
    if isinstance(bit_rates, list):
        for rendition in bit_rates:
            if not isinstance(rendition, Mapping):
                continue
            if bool(rendition.get("is_h265")):
                continue
            play_addr = rendition.get("play_addr")
            urls = _play_addr_urls(play_addr)
            if not urls:
                continue
            address = play_addr if isinstance(play_addr, Mapping) else {}
            try:
                area = max(0, int(address.get("width") or 0)) * max(
                    0, int(address.get("height") or 0)
                )
            except (TypeError, ValueError):
                area = 0
            try:
                bitrate = max(0, int(rendition.get("bit_rate") or 0))
            except (TypeError, ValueError):
                bitrate = 0
            ranked.append(((area, bitrate), urls))

    if ranked:
        ranked.sort(key=lambda item: item[0], reverse=True)
        selected: list[str] = []
        for _score, urls in ranked[:_MAX_VIDEO_RENDITIONS]:
            for url in urls[:_MAX_URLS_PER_RENDITION]:
                if url not in selected:
                    selected.append(url)
                if len(selected) >= _MAX_VIDEO_URL_CANDIDATES:
                    return selected
        if selected:
            return selected

    for key in ("play_addr_h264", "play_addr"):
        urls = _play_addr_urls(video.get(key))
        if urls:
            return urls[:_MAX_URLS_PER_RENDITION]
    return []


def normalize_aweme_detail(detail: Mapping[str, Any], video_id: str) -> dict[str, Any]:
    """Map current Douyin work JSON to the parser's stable result shape."""

    expected_id = str(video_id or "")
    if str(detail.get("aweme_id") or "") != expected_id:
        raise DouyinBrowserError("content_mismatch", "抖音返回的作品信息与链接不一致")

    author = detail.get("author") if isinstance(detail.get("author"), Mapping) else {}
    video = detail.get("video") if isinstance(detail.get("video"), Mapping) else {}

    images: list[str] = []
    raw_images = detail.get("images")
    if isinstance(raw_images, list):
        for image in raw_images:
            if not isinstance(image, Mapping):
                continue
            candidates = _dedupe_allowed_urls(
                image.get("url_list"), suffixes=_DOUYIN_IMAGE_HOST_SUFFIXES
            )
            if candidates:
                images.append(candidates[0])

    play_urls = [] if images else _select_h264_play_urls(video)
    cover_urls = _dedupe_allowed_urls(
        (video.get("cover") or {}).get("url_list")
        if isinstance(video.get("cover"), Mapping)
        else [],
        suffixes=_DOUYIN_IMAGE_HOST_SUFFIXES,
    )

    if not images and not play_urls:
        raise DouyinBrowserError(
            "media_url_missing",
            "抖音页面已打开，但暂未返回可用的视频地址，请稍后重试",
        )

    return {
        "title": str(detail.get("desc") or detail.get("item_title") or "").strip(),
        "author": str(author.get("nickname") or "").strip(),
        "desc": str(detail.get("desc") or detail.get("item_title") or "").strip(),
        "video_url": play_urls[0] if play_urls else "",
        "video_url_raw": play_urls[0] if play_urls else "",
        "video_url_candidates": play_urls,
        "cover_url": cover_urls[0] if cover_urls else "",
        "images": images,
        "duration_ms": detail.get("duration") or video.get("duration"),
        "video_id": expected_id,
        "source": "browser_json",
    }


def normalize_dom_fallback(payload: Mapping[str, Any], video_id: str) -> dict[str, Any]:
    """Validate the visible-player fallback collected from the public page."""

    expected_id = str(video_id or "")
    page_video_id = str(payload.get("page_video_id") or "").strip()
    if page_video_id != expected_id:
        raise DouyinBrowserError("content_mismatch", "抖音页面作品与原链接不一致")

    video_url = str(payload.get("video_url") or "").strip()
    if not _is_allowed_asset_url(video_url, _DOUYIN_MEDIA_HOST_SUFFIXES):
        raise DouyinBrowserError(
            "media_url_missing",
            "抖音页面已打开，但暂未返回可用的视频地址，请稍后重试",
        )
    cover_url = str(payload.get("cover_url") or "").strip()
    if not _is_allowed_asset_url(cover_url, _DOUYIN_IMAGE_HOST_SUFFIXES):
        cover_url = ""
    return {
        "title": str(payload.get("title") or "").strip(),
        "author": str(payload.get("author") or "").strip(),
        "desc": str(payload.get("title") or "").strip(),
        "video_url": video_url,
        "video_url_raw": video_url,
        "video_url_candidates": [video_url],
        "cover_url": cover_url,
        "images": [],
        "duration_ms": payload.get("duration_ms"),
        "video_id": expected_id,
        "source": "browser_dom",
    }


def _verification_message(text: str) -> bool:
    normalized = str(text or "").lower()
    return any(
        marker in normalized
        for marker in (
            "请完成安全验证",
            "验证后继续",
            "拖动滑块",
            "secsdk-captcha",
            "captcha_verify_container",
        )
    )


def _collect_dom_fallback(page: Any) -> dict[str, Any]:
    return page.evaluate(
        r"""() => {
          const visibleVideos = [...document.querySelectorAll('video')]
            .filter((video) => {
              const rect = video.getBoundingClientRect();
              const hasHttpsSource = Boolean(video.currentSrc)
                || [...video.querySelectorAll('source')].some((source) => /^https:\/\//i.test(source.src));
              return hasHttpsSource && rect.width > 0 && rect.height > 0;
            });
          const video = visibleVideos[0] || [...document.querySelectorAll('video')]
            .find((candidate) => Boolean(candidate.currentSrc)
              || [...candidate.querySelectorAll('source')].some((source) => /^https:\/\//i.test(source.src)));
          const sourceUrl = [
            video?.currentSrc || '',
            ...[...(video?.querySelectorAll('source') || [])].map((source) => source.src),
          ].find((url) => /^https:\/\//i.test(url)) || '';
          const meta = (name) => document.querySelector(`meta[name="${name}"]`)?.content || '';
          const heading = document.querySelector('h1')?.textContent || '';
          const author = document.querySelector('[data-e2e="user-info"] [data-click-from="title"]')?.textContent
            || document.querySelector('[data-e2e="user-info"]')?.textContent
            || '';
          return {
            page_video_id: (location.pathname.match(/^\/video\/(\d{15,22})(?:[/?#]|$)/) || [])[1] || '',
            video_url: sourceUrl,
            duration_ms: Number.isFinite(video?.duration) ? Math.round(video.duration * 1000) : null,
            title: meta('lark:url:video_title') || heading || document.title.replace(/\s*-\s*抖音\s*$/, ''),
            author,
            cover_url: meta('lark:url:video_cover_image_url') || video?.poster || '',
            body_text: (document.body?.innerText || '').slice(0, 3000),
            verification_selector: Boolean(document.querySelector('[class*="secsdk-captcha"], #captcha_container')),
          };
        }"""
    )


def _run_browser_extract(
    video_id: str,
    *,
    timeout_seconds: float,
    playwright_factory: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    try:
        if playwright_factory is None:
            from playwright.sync_api import sync_playwright

            playwright_factory = sync_playwright
    except Exception as exc:
        raise DouyinBrowserError(
            "browser_unavailable", "服务器抖音解析组件暂不可用，请稍后重试"
        ) from exc

    page_url = f"https://www.douyin.com/video/{video_id}"
    detail_holder: dict[str, dict[str, Any]] = {}
    unavailable_holder: dict[str, bool] = {}
    browser = None
    context = None
    deadline = time.monotonic() + timeout_seconds

    try:
        with playwright_factory() as playwright:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DouyinBrowserError(
                    "browser_timeout", "抖音页面加载超时，请稍后重试"
                )
            try:
                from social_upload.browser_runtime import get_browser_launch_options

                launch_options = get_browser_launch_options(
                    headless=True,
                    args=["--no-sandbox"],
                    timeout=max(1_000, int(remaining * 1000)),
                )
            except Exception:
                # Parser-only unit/runtime environments may not package the
                # desktop browser resolver. Playwright still resolves the
                # image-installed browser through PLAYWRIGHT_BROWSERS_PATH.
                launch_options = {
                    "headless": True,
                    "args": ["--no-sandbox"],
                    "timeout": max(1_000, int(remaining * 1000)),
                }
            browser = playwright.chromium.launch(**launch_options)
            context = browser.new_context(
                locale="zh-CN",
                viewport={"width": 1280, "height": 900},
                accept_downloads=False,
                service_workers="block",
            )
            page = context.new_page()
            route_dns_cache: dict[str, bool] = {}

            def handle_route(route: Any, request: Any) -> None:
                try:
                    request_url = str(request.url or "")
                    if request.resource_type == "document" and not is_allowed_douyin_page_url(
                        request_url
                    ):
                        route.abort()
                        return
                    if request.resource_type in _BLOCKED_RESOURCE_TYPES:
                        route.abort()
                        return
                    parsed_request = urlparse(request_url)
                    request_scheme = parsed_request.scheme.lower()
                    if request_scheme not in {"https", "data", "blob"}:
                        route.abort()
                        return
                    if request_scheme == "https" and not _host_matches(
                        parsed_request.hostname or "", _DOUYIN_SUBRESOURCE_HOST_SUFFIXES
                    ):
                        route.abort()
                        return
                    if request_scheme == "https" and (
                        parsed_request.username is not None
                        or parsed_request.password is not None
                        or parsed_request.port not in (None, 443)
                        or not is_public_dns_hostname(
                            parsed_request.hostname or "", route_dns_cache
                        )
                    ):
                        route.abort()
                        return
                    if _is_private_literal_url(request_url):
                        route.abort()
                        return
                    route.continue_()
                except Exception:
                    try:
                        route.abort()
                    except Exception:
                        pass

            def handle_response(response: Any) -> None:
                if detail_holder:
                    return
                try:
                    response_url = str(response.url or "")
                    parsed = urlparse(response_url)
                    if not is_allowed_douyin_page_url(response_url):
                        return
                    if _DETAIL_PATH_MARKER not in parsed.path or "aweme" not in parsed.path:
                        return
                    if int(response.status) != 200:
                        return
                    payload = response.json()
                    detail = find_aweme_detail(payload, video_id)
                    if detail:
                        detail_holder["value"] = detail
                    elif video_id in response_url and is_explicit_content_unavailable(
                        payload,
                        video_id,
                    ):
                        unavailable_holder["value"] = True
                except Exception:
                    return

            page.route("**/*", handle_route)
            page.on("response", handle_response)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DouyinBrowserError(
                    "browser_timeout", "抖音页面加载超时，请稍后重试"
                )
            navigation_timeout_ms = max(1_000, int(remaining * 1000))
            page.set_default_timeout(navigation_timeout_ms)
            try:
                page.goto(
                    page_url,
                    wait_until="domcontentloaded",
                    timeout=navigation_timeout_ms,
                )
            except Exception:
                # A useful detail response or visible player can arrive even
                # when unrelated third-party resources time out.
                pass

            if not is_allowed_douyin_page_url(str(page.url or "")):
                raise DouyinBrowserError(
                    "unsafe_redirect", "抖音链接跳转到了不受支持的页面"
                )
            if _page_video_id(str(page.url or "")) != video_id:
                raise DouyinBrowserError(
                    "content_mismatch", "抖音页面作品与原链接不一致"
                )
            if unavailable_holder and not detail_holder:
                raise DouyinBrowserError(
                    "content_unavailable", CONTENT_UNAVAILABLE_MESSAGE
                )

            page.set_default_timeout(
                max(250, min(1_000, int(max(0.25, deadline - time.monotonic()) * 1000)))
            )
            dom_payload: Optional[dict[str, Any]] = None
            dom_ready_at: Optional[float] = None
            next_dom_check = time.monotonic()
            while (
                not detail_holder
                and not unavailable_holder
                and time.monotonic() < deadline
            ):
                now = time.monotonic()
                if now >= next_dom_check:
                    try:
                        candidate = _collect_dom_fallback(page)
                    except Exception:
                        candidate = {}
                    if bool(candidate.get("verification_selector")) or _verification_message(
                        str(candidate.get("body_text") or "")
                    ):
                        raise DouyinBrowserError(
                            "verification_required",
                            "抖音要求进行安全验证，暂时无法自动解析，请稍后重试",
                        )
                    if candidate.get("video_url"):
                        dom_payload = candidate
                        if dom_ready_at is None:
                            dom_ready_at = now
                        # Give the structured JSON response a short chance to
                        # arrive so the highest H.264 rendition can be chosen.
                        if now - dom_ready_at >= 1.0:
                            break
                    next_dom_check = now + 0.25
                remaining_ms = max(1, int((deadline - time.monotonic()) * 1000))
                page.wait_for_timeout(min(100, remaining_ms))

            if detail_holder:
                return normalize_aweme_detail(detail_holder["value"], video_id)

            if unavailable_holder:
                raise DouyinBrowserError(
                    "content_unavailable", CONTENT_UNAVAILABLE_MESSAGE
                )

            if dom_payload is not None:
                return normalize_dom_fallback(dom_payload, video_id)

            if time.monotonic() >= deadline:
                raise DouyinBrowserError(
                    "browser_timeout", "抖音页面加载超时，请稍后重试"
                )
            dom_payload = _collect_dom_fallback(page)
            if bool(dom_payload.get("verification_selector")) or _verification_message(
                str(dom_payload.get("body_text") or "")
            ):
                raise DouyinBrowserError(
                    "verification_required",
                    "抖音要求进行安全验证，暂时无法自动解析，请稍后重试",
                )
            return normalize_dom_fallback(dom_payload, video_id)
    except DouyinBrowserError:
        raise
    except Exception as exc:
        raise DouyinBrowserError(
            "browser_failed", "抖音页面加载失败，请稍后重试"
        ) from exc
    finally:
        if context is not None:
            try:
                context.close()
            except Exception:
                pass
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass


def extract_douyin_with_browser(
    video_id: str,
    *,
    timeout_seconds: Optional[float] = None,
    playwright_factory: Optional[Callable[[], Any]] = None,
) -> dict[str, Any]:
    """Extract a public Douyin work through an anonymous, bounded browser."""

    normalized_id = str(video_id or "").strip()
    if not _VIDEO_ID_RE.fullmatch(normalized_id):
        raise DouyinBrowserError("invalid_video_id", "抖音作品 ID 无效")

    timeout = _bounded_timeout(timeout_seconds)
    overall_deadline = time.monotonic() + timeout
    acquired = _BROWSER_SEMAPHORE.acquire(
        timeout=min(5.0, max(0.0, overall_deadline - time.monotonic()))
    )
    if not acquired:
        raise DouyinBrowserError(
            "browser_busy", "抖音解析任务较多，请稍后重试"
        )
    try:
        remaining = overall_deadline - time.monotonic()
        if remaining <= 0:
            raise DouyinBrowserError(
                "browser_timeout", "抖音页面加载超时，请稍后重试"
            )
        return _run_browser_extract(
            normalized_id,
            timeout_seconds=remaining,
            playwright_factory=playwright_factory,
        )
    finally:
        _BROWSER_SEMAPHORE.release()


__all__ = [
    "CONTENT_UNAVAILABLE_MESSAGE",
    "DouyinBrowserError",
    "extract_douyin_with_browser",
    "find_aweme_detail",
    "is_allowed_douyin_media_url",
    "is_exact_content_unavailable",
    "is_explicit_content_unavailable",
    "is_allowed_douyin_page_url",
    "is_public_dns_hostname",
    "normalize_aweme_detail",
    "normalize_dom_fallback",
]
