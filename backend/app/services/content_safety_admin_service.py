"""Management queries for content-safety decisions."""

from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from typing import Any

from app.core.local_db import get_connection, init_local_db


def _basename(value: Any) -> str:
    return str(value or "").replace("\\", "/").rsplit("/", 1)[-1]


# Paths may contain spaces. Matching conservatively through the next strong
# delimiter is preferable to leaking the remainder of a server directory.
_WINDOWS_ABSOLUTE_PATH = re.compile(r"(?i)(?<![a-z0-9_])(?:[a-z]:[\\/]|\\\\)[^\r\n\"'<>|]+")
_UNIX_ABSOLUTE_PATH = re.compile(r"(?<![:a-zA-Z0-9_])/(?:[^\r\n\"'<>|]+)")


def _redact_absolute_paths(value: Any, *, limit: int = 2000) -> str:
    text = str(value or "")[:limit]
    text = _WINDOWS_ABSOLUTE_PATH.sub(lambda match: _basename(match.group(0)), text)
    return _UNIX_ABSOLUTE_PATH.sub(lambda match: _basename(match.group(0)), text)


def _safe_error(value: Any, file_path: Any) -> str:
    error = str(value or "")
    raw_path = str(file_path or "")
    if raw_path:
        error = error.replace(raw_path, _basename(raw_path))
    return _redact_absolute_paths(error)


def _safe_number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if not math.isfinite(numeric):
        return None
    return int(value) if isinstance(value, int) else numeric


def _safe_int_list(value: Any, *, limit: int = 500) -> list[int] | None:
    if not isinstance(value, list):
        return None
    return [
        int(item)
        for item in value[:limit]
        if isinstance(item, int) and not isinstance(item, bool)
    ]


def _safe_scores(value: Any) -> dict[str, int | float] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, int | float] = {}
    for raw_label, raw_score in list(value.items())[:64]:
        number = _safe_number(raw_score)
        if number is None:
            continue
        label = _redact_absolute_paths(raw_label, limit=100)
        if label:
            result[label] = number
    return result


def _sanitize_frame(value: Any, *, include_confirmation: bool = False) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    raw_frame_index = value.get("frame_index")
    score = _safe_number(value.get("score"))
    if (
        not isinstance(raw_frame_index, int)
        or isinstance(raw_frame_index, bool)
        or raw_frame_index < 0
        or score is None
    ):
        return None
    result: dict[str, Any] = {"frame_index": raw_frame_index, "score": score}
    frame_position = _safe_number(value.get("frame_position"))
    if frame_position is not None:
        result["frame_position"] = frame_position
    if isinstance(value.get("label"), str):
        result["label"] = _redact_absolute_paths(value["label"], limit=200)
    scores = _safe_scores(value.get("scores"))
    if scores is not None:
        result["scores"] = scores

    if include_confirmation:
        for key in ("primary_candidate", "confirmed"):
            if isinstance(value.get(key), bool):
                result[key] = value[key]
        if "confirmation_score" in value:
            confirmation_score = _safe_number(value.get("confirmation_score"))
            if confirmation_score is not None or value.get("confirmation_score") is None:
                result["confirmation_score"] = confirmation_score
        if isinstance(value.get("confirmation_label"), str):
            result["confirmation_label"] = _redact_absolute_paths(
                value["confirmation_label"],
                limit=200,
            )
        confirmation_scores = _safe_scores(value.get("confirmation_scores"))
        if confirmation_scores is not None:
            result["confirmation_scores"] = confirmation_scores
    return result


def _sanitize_stage_summary(value: Any, *, confirmation: bool) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    result: dict[str, Any] = {}
    numeric_keys = ("threshold", "score", "reviewed_frames", "duration_sec") if confirmation else (
        "threshold",
        "score",
    )
    for key in numeric_keys:
        number = _safe_number(value.get(key))
        if number is not None:
            result[key] = number
    text_keys = ("model_name", "revision", "device", "label")
    if not confirmation:
        text_keys += ("score_formula",)
    for key in text_keys:
        if isinstance(value.get(key), str):
            result[key] = _redact_absolute_paths(value[key], limit=300)
    for key in ("candidate_frames", "confirmed_frames"):
        indexes = _safe_int_list(value.get(key))
        if indexes is not None:
            result[key] = indexes
    if confirmation and isinstance(value.get("frames"), list):
        result["frames"] = [
            safe_frame
            for frame in value["frames"][:500]
            if (safe_frame := _sanitize_frame(frame)) is not None
        ]
    required_keys = {"model_name", "threshold", "score", "candidate_frames"}
    if confirmation:
        required_keys.update({"confirmed_frames", "reviewed_frames"})
    if not required_keys.issubset(result):
        return None
    return result


def _sanitize_details(value: Any) -> dict[str, Any]:
    """Return only model fields used by the admin UI, never arbitrary JSON."""

    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    for key in (
        "frame_count",
        "fps",
        "duration",
        "duration_sec",
        "score",
        "threshold",
        "screening_threshold",
        "final_threshold",
        "width",
        "height",
    ):
        number = _safe_number(value.get(key))
        if number is not None:
            result[key] = number
    for key in (
        "label",
        "score_formula",
        "model_name",
        "device",
        "status",
        "decision_policy",
        "decision_reason",
        "score_stage",
        "failed_stage",
    ):
        if isinstance(value.get(key), str):
            result[key] = _redact_absolute_paths(value[key], limit=300)
    if isinstance(value.get("blocked"), bool):
        result["blocked"] = value["blocked"]

    positions = _safe_int_list(value.get("sample_positions"))
    if positions is not None:
        result["sample_positions"] = positions

    frames = value.get("frames")
    if isinstance(frames, list):
        result["frames"] = [
            safe_frame
            for frame in frames[:500]
            if (safe_frame := _sanitize_frame(frame, include_confirmation=True)) is not None
        ]

    primary = _sanitize_stage_summary(value.get("primary"), confirmation=False)
    if primary is not None:
        result["primary"] = primary
    if "confirmation" in value and value.get("confirmation") is None:
        result["confirmation"] = None
    else:
        confirmation = _sanitize_stage_summary(value.get("confirmation"), confirmation=True)
        if confirmation is not None:
            result["confirmation"] = confirmation
    return result


def _date_conditions(date_from: str | None, date_to: str | None) -> tuple[list[str], list[Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if date_from:
        start = date.fromisoformat(str(date_from))
        conditions.append("created_at >= ?")
        params.append(start.isoformat())
    if date_to:
        end_exclusive = date.fromisoformat(str(date_to)) + timedelta(days=1)
        conditions.append("created_at < ?")
        params.append(end_exclusive.isoformat())
    return conditions, params


def _scan_filter_conditions(
    *,
    status: str = "",
    source: str = "",
    media: str = "",
    user: str = "",
    q: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
) -> tuple[list[str], list[Any]]:
    """Build the shared, parameterized scan-history filters."""

    conditions, params = _date_conditions(date_from, date_to)
    if status:
        conditions.append("status = ?")
        params.append(str(status))
    if source:
        conditions.append("source_type = ?")
        params.append(str(source))
    if media:
        conditions.append("media_type = ?")
        params.append(str(media))
    if user:
        conditions.append("user_id = ?")
        params.append(str(user))
    if q:
        conditions.append(
            "(user_id LIKE ? ESCAPE '\\' OR source_type LIKE ? ESCAPE '\\' OR "
            "source_id LIKE ? ESCAPE '\\' OR file_path LIKE ? ESCAPE '\\' OR "
            "label LIKE ? ESCAPE '\\' OR error LIKE ? ESCAPE '\\')"
        )
        escaped_query = str(q).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped_query}%"
        params.extend([pattern] * 6)
    return conditions, params


def get_content_safety_stats(*, date_from: str | None = None, date_to: str | None = None) -> dict[str, Any]:
    init_local_db()
    conditions, params = _date_conditions(date_from, date_to)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    with get_connection() as conn:
        totals = conn.execute(
            f"""
            SELECT COUNT(1) AS total,
                   SUM(CASE WHEN status = 'passed' THEN 1 ELSE 0 END) AS passed,
                   SUM(CASE WHEN status = 'blocked' THEN 1 ELSE 0 END) AS blocked,
                   SUM(CASE WHEN status = 'error' THEN 1 ELSE 0 END) AS error,
                   AVG(duration_sec) AS average_duration_sec,
                   MAX(created_at) AS last_scan_at
            FROM content_safety_scans
            {where}
            """,
            tuple(params),
        ).fetchone()
        status_rows = conn.execute(
            f"""
            SELECT status AS value, COUNT(1) AS count
            FROM content_safety_scans
            {where}
            GROUP BY status
            ORDER BY count DESC, status ASC
            """,
            tuple(params),
        ).fetchall()
        source_rows = conn.execute(
            f"""
            SELECT source_type AS value, COUNT(1) AS count
            FROM content_safety_scans
            {where}
            GROUP BY source_type
            ORDER BY count DESC, source_type ASC
            """,
            tuple(params),
        ).fetchall()
        media_rows = conn.execute(
            f"""
            SELECT media_type AS value, COUNT(1) AS count
            FROM content_safety_scans
            {where}
            GROUP BY media_type
            ORDER BY count DESC, media_type ASC
            """,
            tuple(params),
        ).fetchall()

    total = int(totals["total"] or 0) if totals else 0
    passed = int(totals["passed"] or 0) if totals else 0
    blocked = int(totals["blocked"] or 0) if totals else 0
    error = int(totals["error"] or 0) if totals else 0
    return {
        "total": total,
        "passed": passed,
        "blocked": blocked,
        "error": error,
        "blocked_rate": (blocked / total) if total else 0.0,
        "average_duration_sec": float(totals["average_duration_sec"] or 0.0) if totals else 0.0,
        "last_scan_at": str(totals["last_scan_at"] or "") if totals else "",
        "by_status": [
            {"value": _redact_absolute_paths(row["value"], limit=128), "count": int(row["count"])}
            for row in status_rows
        ],
        "by_source": [
            {"value": _redact_absolute_paths(row["value"], limit=128), "count": int(row["count"])}
            for row in source_rows
        ],
        "by_media": [
            {"value": _redact_absolute_paths(row["value"], limit=32), "count": int(row["count"])}
            for row in media_rows
        ],
        "date_from": str(date_from or ""),
        "date_to": str(date_to or ""),
    }


def list_content_safety_scans(
    *,
    page: int = 1,
    page_size: int = 20,
    status: str = "",
    source: str = "",
    media: str = "",
    user: str = "",
    q: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
) -> dict[str, Any]:
    init_local_db()
    conditions, params = _scan_filter_conditions(
        status=status,
        source=source,
        media=media,
        user=user,
        q=q,
        date_from=date_from,
        date_to=date_to,
    )

    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    offset = (int(page) - 1) * int(page_size)
    with get_connection() as conn:
        count_row = conn.execute(
            f"SELECT COUNT(1) AS total FROM content_safety_scans {where}",
            tuple(params),
        ).fetchone()
        rows = conn.execute(
            f"""
            SELECT id, user_id, source_type, source_id, media_type, file_path,
                   status, model_name, device, threshold, score, label,
                   sampled_frames, duration_sec, error, created_at
            FROM content_safety_scans
            {where}
            ORDER BY created_at DESC, id DESC
            LIMIT ? OFFSET ?
            """,
            (*params, int(page_size), offset),
        ).fetchall()

    items = []
    for row in rows:
        items.append(
            {
                "id": str(row["id"]),
                "user_id": _redact_absolute_paths(row["user_id"], limit=128),
                "source_type": _redact_absolute_paths(row["source_type"], limit=128),
                "source_id": _redact_absolute_paths(row["source_id"], limit=256),
                "media_type": _redact_absolute_paths(row["media_type"], limit=32),
                "file_name": _basename(row["file_path"]),
                "status": _redact_absolute_paths(row["status"], limit=32),
                "model_name": _redact_absolute_paths(row["model_name"], limit=256),
                "device": _redact_absolute_paths(row["device"], limit=64),
                "threshold": float(row["threshold"] or 0.0),
                "score": float(row["score"] or 0.0),
                "label": _redact_absolute_paths(row["label"], limit=128),
                "sampled_frames": int(row["sampled_frames"] or 0),
                "duration_sec": float(row["duration_sec"] or 0.0),
                "error": _safe_error(row["error"], row["file_path"]),
                "created_at": str(row["created_at"] or ""),
            }
        )
    total = int(count_row["total"] or 0) if count_row else 0
    return {
        "items": items,
        "total": total,
        "page": int(page),
        "page_size": int(page_size),
        "pages": (total + int(page_size) - 1) // int(page_size),
    }


def cleanup_content_safety_scans(
    *,
    status: str = "",
    source: str = "",
    media: str = "",
    user: str = "",
    q: str = "",
    date_from: str | None = None,
    date_to: str | None = None,
    dry_run: bool = True,
) -> dict[str, int | bool]:
    """Count or delete scan history matching the same filters as the list API."""

    init_local_db()
    conditions, params = _scan_filter_conditions(
        status=status,
        source=source,
        media=media,
        user=user,
        q=q,
        date_from=date_from,
        date_to=date_to,
    )
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    with get_connection() as conn:
        if not dry_run:
            # Serialize the count/delete pair so the confirmed count and deletion
            # operate on one stable database snapshot.
            conn.execute("BEGIN IMMEDIATE")
        count_row = conn.execute(
            f"SELECT COUNT(1) AS total FROM content_safety_scans {where}",
            tuple(params),
        ).fetchone()
        matched_count = int(count_row["total"] or 0) if count_row else 0
        if dry_run:
            return {
                "dry_run": True,
                "matched_count": matched_count,
                "deleted_count": 0,
            }

        cursor = conn.execute(
            f"DELETE FROM content_safety_scans {where}",
            tuple(params),
        )
        deleted_count = max(int(cursor.rowcount), 0)
        return {
            "dry_run": False,
            "matched_count": matched_count,
            "deleted_count": deleted_count,
        }


def get_content_safety_scan(scan_id: str) -> dict[str, Any] | None:
    init_local_db()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT id, user_id, source_type, source_id, media_type, file_path,
                   status, model_name, device, threshold, score, label,
                   sampled_frames, duration_sec, details_json, error, created_at
            FROM content_safety_scans
            WHERE id = ?
            """,
            (str(scan_id),),
        ).fetchone()
    if row is None:
        return None
    try:
        parsed_details = json.loads(str(row["details_json"] or "{}"))
        details = _sanitize_details(parsed_details)
    except (TypeError, ValueError, json.JSONDecodeError):
        details = {}
    return {
        "id": str(row["id"]),
        "user_id": _redact_absolute_paths(row["user_id"], limit=128),
        "source_type": _redact_absolute_paths(row["source_type"], limit=128),
        "source_id": _redact_absolute_paths(row["source_id"], limit=256),
        "media_type": _redact_absolute_paths(row["media_type"], limit=32),
        "file_name": _basename(row["file_path"]),
        "status": _redact_absolute_paths(row["status"], limit=32),
        "model_name": _redact_absolute_paths(row["model_name"], limit=256),
        "device": _redact_absolute_paths(row["device"], limit=64),
        "threshold": float(row["threshold"] or 0.0),
        "score": float(row["score"] or 0.0),
        "label": _redact_absolute_paths(row["label"], limit=128),
        "sampled_frames": int(row["sampled_frames"] or 0),
        "duration_sec": float(row["duration_sec"] or 0.0),
        "details": details,
        "frame_probabilities": details.get("frames", []),
        "error": _safe_error(row["error"], row["file_path"]),
        "created_at": str(row["created_at"] or ""),
    }
