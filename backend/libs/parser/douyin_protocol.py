"""Bounded pure-HTTP extraction for public Douyin works.

The public work-detail endpoint currently accepts an anonymous ``ttwid``
issued by ByteDance's union registration endpoint.  Keeping this small
bootstrap separate from the browser fallback avoids launching Chromium for
the common case while retaining the browser as the compatibility boundary
when the public protocol changes.

No account cookies, publishing storage state, synthetic identifiers, or
persisted signed media URLs are used here.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from app.utils.douyin_client import DouyinClient, USERAGENT

from .douyin_browser import (
    CONTENT_UNAVAILABLE_MESSAGE,
    find_aweme_detail,
    is_exact_content_unavailable,
    normalize_aweme_detail,
)


logger = logging.getLogger(__name__)

_VIDEO_ID_RE = re.compile(r"^\d{15,22}$")
_TTWID_REGISTER_URL = "https://ttwid.bytedance.com/ttwid/union/register/"
_DETAIL_URL = "https://www.douyin.com/aweme/v1/web/aweme/detail/"
_DOUYIN_ORIGIN = "https://www.douyin.com"
_REGISTER_PAYLOAD = {
    "region": "cn",
    "aid": 6383,
    "needFid": False,
    "service": "www.douyin.com",
    "migrate_info": {"ticket": "", "source": "node"},
    "cbUrlProtocol": "https",
    "union": True,
}
_DETAIL_PARAMS = {
    key: value
    for key, value in DouyinClient.BASE_PARAMS.items()
    if key != "msToken"
}
_DETAIL_PARAMS["support_h265"] = "0"

_SESSION_LOCK = threading.Lock()
# One anonymous visitor was stable at two simultaneous detail requests in the
# live probe.  Higher fan-out caused intermittent 403 responses, so excess
# callers wait inside their own bounded protocol budget before browser fallback.
_DETAIL_SEMAPHORE = threading.BoundedSemaphore(2)


@dataclass
class _AnonymousProtocolSession:
    ttwid: str
    expires_at: float
    generation: int = 0
    has_usable_response: bool = False
    initial_forbidden_retained: bool = False


_SESSION: Optional[_AnonymousProtocolSession] = None
_SESSION_GENERATION = 0


def _bounded_protocol_timeout(value: Optional[float] = None) -> float:
    """Return the total budget for the protocol attempt, capped at 2 seconds."""

    if value is None:
        raw = os.getenv("APP_DOUYIN_PROTOCOL_TIMEOUT_SECONDS", "1.8")
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 1.8
    return max(1.0, min(float(value), 2.0))


def _session_ttl_seconds() -> float:
    """Use a conservative cache TTL even though the upstream cookie is longer."""

    raw = os.getenv("APP_DOUYIN_PROTOCOL_SESSION_TTL_SECONDS", "3600")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        value = 3600.0
    return max(60.0, min(value, 86_400.0))


def _remaining(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())


def _request_timeout(deadline: float) -> httpx.Timeout:
    remaining = _remaining(deadline)
    if remaining <= 0:
        raise TimeoutError("Douyin protocol deadline exceeded")
    return httpx.Timeout(
        remaining,
        connect=min(remaining, 0.75),
        pool=min(remaining, 0.25),
    )


def _verify_ssl() -> bool:
    return os.getenv("DOUYIN_VERIFY_SSL", "1").lower() not in {
        "0",
        "false",
        "no",
    }


def _cookie_value(response: httpx.Response, name: str) -> str:
    """Read one response cookie without depending on its Domain attribute."""

    for cookie in response.cookies.jar:
        if str(cookie.name) == name:
            return str(cookie.value or "").strip()
    return ""


def _valid_cookie_value(value: str) -> bool:
    """Reject control characters and separators before building Cookie headers."""

    candidate = str(value or "").strip()
    return (
        20 <= len(candidate) <= 512
        and ";" not in candidate
        and "," not in candidate
        and all(0x21 <= ord(char) <= 0x7E for char in candidate)
    )


def _register_anonymous_ttwid(deadline: float) -> Optional[_AnonymousProtocolSession]:
    """Create one anonymous ByteDance web identity using a single HTTP request."""

    headers = {
        "Content-Type": "application/json",
        "User-Agent": USERAGENT,
    }
    try:
        with httpx.Client(
            follow_redirects=False,
            timeout=_request_timeout(deadline),
            verify=_verify_ssl(),
        ) as client:
            response = client.post(
                _TTWID_REGISTER_URL,
                headers=headers,
                json=_REGISTER_PAYLOAD,
            )
        if response.status_code != 200:
            return None
        ttwid = _cookie_value(response, "ttwid")
        if not _valid_cookie_value(ttwid):
            return None
        return _AnonymousProtocolSession(
            ttwid=ttwid,
            expires_at=time.monotonic() + _session_ttl_seconds(),
        )
    except Exception:
        return None


def _get_anonymous_session(deadline: float) -> Optional[_AnonymousProtocolSession]:
    global _SESSION, _SESSION_GENERATION

    current = _SESSION
    now = time.monotonic()
    if current is not None and current.expires_at > now:
        return current

    remaining = _remaining(deadline)
    if remaining <= 0 or not _SESSION_LOCK.acquire(timeout=remaining):
        return None
    try:
        current = _SESSION
        now = time.monotonic()
        if current is not None and current.expires_at > now:
            return current
        current = _register_anonymous_ttwid(deadline)
        if current is not None:
            _SESSION_GENERATION += 1
            current.generation = _SESSION_GENERATION
        _SESSION = current
        return current
    finally:
        _SESSION_LOCK.release()


def _invalidate_session(session: _AnonymousProtocolSession) -> None:
    global _SESSION

    with _SESSION_LOCK:
        if _SESSION is session and _SESSION.generation == session.generation:
            _SESSION = None


def _mark_session_usable(session: _AnonymousProtocolSession) -> None:
    """Record that this exact visitor generation produced a valid response."""

    with _SESSION_LOCK:
        if _SESSION is session and _SESSION.generation == session.generation:
            session.has_usable_response = True


def _handle_forbidden(session: _AnonymousProtocolSession) -> bool:
    """Retain only the first 403 from a fresh visitor generation.

    A newly issued ``ttwid`` can be rejected once before it becomes usable.
    Keeping that generation for the next user request avoids a cold-register
    loop, while a second 403 or any 403 after a usable response evicts it.
    The return value reports whether the session was retained.
    """

    global _SESSION

    with _SESSION_LOCK:
        if _SESSION is not session or _SESSION.generation != session.generation:
            return False
        if not session.has_usable_response and not session.initial_forbidden_retained:
            session.initial_forbidden_retained = True
            return True
        _SESSION = None
        return False


def extract_douyin_with_protocol(
    video_id: str,
    *,
    timeout_seconds: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Return normalized work data via pure HTTP, or ``None`` for browser fallback.

    This function deliberately performs no retry.  A fresh visitor's first
    403 is retained for the next request, but the current request still hands
    control to Playwright immediately.  An exact target-work unavailable
    payload returns a fixed product error without evicting the visitor.  Other
    blocked, empty, malformed, or changed responses evict the generation.
    """

    normalized_id = str(video_id or "").strip()
    if not _VIDEO_ID_RE.fullmatch(normalized_id):
        return None

    started_at = time.monotonic()
    deadline = started_at + _bounded_protocol_timeout(timeout_seconds)
    remaining = _remaining(deadline)
    if remaining <= 0 or not _DETAIL_SEMAPHORE.acquire(timeout=remaining):
        return None

    try:
        session = _get_anonymous_session(deadline)
        if session is None or _remaining(deadline) <= 0:
            return None

        page_url = f"{_DOUYIN_ORIGIN}/video/{normalized_id}"
        headers = {
            "User-Agent": USERAGENT,
            "Origin": _DOUYIN_ORIGIN,
            "Referer": page_url,
            # The anonymous identity is intentionally explicit because its
            # upstream Domain is bytedance.com, not douyin.com.
            "Cookie": f"ttwid={session.ttwid}",
        }
        try:
            with httpx.Client(
                follow_redirects=False,
                timeout=_request_timeout(deadline),
                verify=_verify_ssl(),
            ) as client:
                params = {**_DETAIL_PARAMS, "aweme_id": normalized_id}
                response = client.get(
                    _DETAIL_URL,
                    params=params,
                    headers=headers,
                )
            if response.status_code != 200:
                if response.status_code == 403:
                    _handle_forbidden(session)
                else:
                    _invalidate_session(session)
                return None
            if not response.content:
                _invalidate_session(session)
                return None
            payload = response.json()
            detail = find_aweme_detail(payload, normalized_id)
            if detail is None:
                if is_exact_content_unavailable(payload, normalized_id):
                    _mark_session_usable(session)
                    return {
                        "_error": CONTENT_UNAVAILABLE_MESSAGE,
                        "_error_code": "content_unavailable",
                    }
                _invalidate_session(session)
                return None
            result = normalize_aweme_detail(detail, normalized_id)
            result["source"] = "protocol_json"
            _mark_session_usable(session)
            logger.info(
                "[Douyin protocol] public detail resolved in %.3fs",
                time.monotonic() - started_at,
            )
            return result
        except Exception:
            _invalidate_session(session)
            return None
    finally:
        _DETAIL_SEMAPHORE.release()


__all__ = ["extract_douyin_with_protocol"]
