"""Utilities for extracting Douyin sec_user_id from pasted links."""

from re import IGNORECASE, compile
from typing import Optional
from urllib.parse import parse_qs, unquote, urlparse

import httpx


URL_IN_TEXT = compile(
    r"(https?://[^\s\"'<>]+|(?:www\.)?(?:v\.douyin\.com|(?:m\.)?douyin\.com|(?:www\.)?iesdouyin\.com)[^\s\"'<>]*)",
    IGNORECASE,
)
SHORT_LINK = compile(r"https?://v\.douyin\.com/[A-Za-z0-9_-]+/?", IGNORECASE)
SEC_USER_ID = compile(r"(MS4wLjABAAAA[A-Za-z0-9_-]+)")
CONTENT_ID = compile(r"/(?:video|note)/(\d+)", IGNORECASE)

SUPPORTED_DOUYIN_HOSTS = {
    "v.douyin.com",
    "www.douyin.com",
    "douyin.com",
    "m.douyin.com",
    "www.iesdouyin.com",
    "iesdouyin.com",
}
URL_TRIM_CHARS = "\"'“”‘’<>（）()[]{}，,。；;！!？?、"


async def resolve_short_link(url: str) -> str:
    """Resolve a Douyin short/share URL to its redirected URL."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
        )
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        resp = await client.get(url, headers=headers)
        return str(resp.url)


async def extract_content_author_sec_user_id(url: str) -> Optional[str]:
    """Resolve an author's sec_user_id from a Douyin video/note page."""
    content_match = CONTENT_ID.search(urlparse(url).path)
    if not content_match:
        return None

    content_id = content_match.group(1)
    headers = {
        "Accept": "text/html,application/xhtml+xml",
        "Referer": "https://www.douyin.com/",
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
        ),
    }
    candidate_urls = [
        url,
        f"https://www.iesdouyin.com/share/video/{content_id}/",
    ]
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as client:
        for candidate in candidate_urls:
            try:
                response = await client.get(candidate, headers=headers)
                response.raise_for_status()
            except Exception:
                continue

            token = _extract_from_url(str(response.url))
            if token:
                return token

            token_match = SEC_USER_ID.search(response.text or "")
            if token_match:
                return token_match.group(1)

    return None


def _clean_candidate_url(value: str) -> str:
    cleaned = value.strip().strip(URL_TRIM_CHARS)
    if cleaned.startswith(("www.", "v.douyin.com", "douyin.com", "m.douyin.com", "iesdouyin.com")):
        return f"https://{cleaned}"
    return cleaned


def _extract_direct_token(value: str) -> Optional[str]:
    if not value:
        return None
    token_match = SEC_USER_ID.search(unquote(value))
    if token_match:
        return token_match.group(1)
    return value if value.startswith("MS4wLjAB") else None


def _extract_from_query_string(query: str) -> Optional[str]:
    if not query:
        return None
    params = parse_qs(query, keep_blank_values=False)
    for key in ("sec_uid", "sec_user_id"):
        for candidate in params.get(key, []):
            token = _extract_direct_token(candidate)
            if token:
                return token
    return None


def _extract_from_url(url: str) -> Optional[str]:
    parsed = urlparse(url)

    token = _extract_from_query_string(parsed.query)
    if token:
        return token

    token = _extract_from_query_string(parsed.fragment)
    if token:
        return token

    path_parts = [unquote(part).strip() for part in parsed.path.split("/") if part.strip()]
    for index, part in enumerate(path_parts[:-1]):
        if part == "user":
            token = _extract_direct_token(path_parts[index + 1])
            if token:
                return token

    for part in path_parts:
        token = _extract_direct_token(part)
        if token:
            return token

    return None


def _iter_candidate_urls(text: str) -> list[str]:
    candidates: list[str] = []
    for match in URL_IN_TEXT.finditer(text):
        candidate = _clean_candidate_url(match.group(1))
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def _should_resolve_url(url: str) -> bool:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    return host in SUPPORTED_DOUYIN_HOSTS


async def extract_sec_user_id(text: str) -> Optional[str]:
    """Extract sec_user_id from raw text, share text, or multiple URL formats."""
    if not text:
        return None

    text = normalize_url(text)

    token = _extract_direct_token(text)
    if token:
        return token

    candidates = _iter_candidate_urls(text)

    for candidate in candidates:
        token = _extract_from_url(candidate)
        if token:
            return token

    for candidate in candidates:
        if not _should_resolve_url(candidate):
            continue
        try:
            resolved_url = await resolve_short_link(candidate)
        except Exception:
            continue

        token = _extract_from_url(resolved_url)
        if token:
            return token

        token = _extract_direct_token(resolved_url)
        if token:
            return token

        try:
            token = await extract_content_author_sec_user_id(resolved_url)
        except Exception:
            token = None
        if token:
            return token

    return None


def normalize_url(url: str) -> str:
    """Normalize pasted link text before parsing."""
    if not url:
        return url
    return url.strip().strip(URL_TRIM_CHARS)
