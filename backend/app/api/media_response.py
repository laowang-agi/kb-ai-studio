from __future__ import annotations

from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import Mapping

from fastapi import Request
from fastapi.responses import FileResponse, Response


DEFAULT_MEDIA_CACHE_CONTROL = "private, no-cache"


def _build_file_etag(stat_result) -> str:
    return f'"{stat_result.st_mtime_ns:x}-{stat_result.st_size:x}"'


def _etag_matches(if_none_match: str, etag: str) -> bool:
    for raw_tag in if_none_match.split(","):
        tag = raw_tag.strip()
        if tag == "*":
            return True
        if tag.startswith("W/"):
            tag = tag[2:].strip()
        if tag == etag:
            return True
    return False


def _not_modified(headers: Mapping[str, str], etag: str, last_modified: str) -> bool:
    if_none_match = headers.get("if-none-match")
    if if_none_match:
        return _etag_matches(if_none_match, etag)

    if_modified_since = headers.get("if-modified-since")
    if if_modified_since:
        try:
            request_time = parsedate_to_datetime(if_modified_since)
            response_time = parsedate_to_datetime(last_modified)
        except (TypeError, ValueError, IndexError, OverflowError):
            return False
        return request_time is not None and response_time is not None and request_time >= response_time

    return False


def cacheable_file_response(
    request: Request,
    path: str | Path,
    *,
    media_type: str | None = None,
    filename: str | None = None,
    cache_control: str = DEFAULT_MEDIA_CACHE_CONTROL,
    content_disposition_type: str = "attachment",
):
    resolved = Path(path)
    stat_result = resolved.stat()
    etag = _build_file_etag(stat_result)
    last_modified = formatdate(stat_result.st_mtime, usegmt=True)
    headers = {
        "Cache-Control": cache_control,
        "ETag": etag,
        "Last-Modified": last_modified,
        "Vary": "Authorization, Cookie",
        "Accept-Ranges": "bytes",
    }

    if "range" not in request.headers and _not_modified(request.headers, etag, last_modified):
        return Response(status_code=304, headers=headers)

    return FileResponse(
        path=str(resolved),
        media_type=media_type,
        filename=filename,
        stat_result=stat_result,
        headers=headers,
        content_disposition_type=content_disposition_type,
    )
