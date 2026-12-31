"""Unified product release, desktop artifact, rollout, and audit storage.

Structured release state lives in SQLite.  Installers and blockmaps remain on
disk (normally behind nginx); the database stores only paths and verified
metadata.  Every mutation is paired with an append-only audit event.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import unquote, urlsplit

from packaging.version import InvalidVersion, Version
import yaml
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from app.core.local_db import get_connection, init_local_db


PROJECT_ROOT = Path(__file__).resolve().parents[3]
CHANGELOG_PATH = PROJECT_ROOT / "CHANGELOG.md"
LEGACY_CHANGELOG_PATH = PROJECT_ROOT / "CHANGELOG.local.md"
PUBLIC_CHANGELOG_SEED_PATH = Path(__file__).resolve().parents[1] / "assets" / "public_changelog_seed.json"
LEGACY_IMPORT_META_KEY = "product_release_legacy_changelog_import_v1"
PRODUCT_RELEASE_DISPLAY_PREFIX = "kb-口播"
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)
RELEASE_STATUSES = {"draft", "validated", "published", "paused", "replaced"}
RELEASED_STATUSES = {"published", "paused", "replaced"}
UPDATE_POLICIES = {"optional", "recommended", "required"}
FORCE_SCOPES = {"local_features", "client"}
ACTOR_TYPES = {"admin", "codex", "ci", "migration", "system"}
ENTRY_SCOPES = {
    "all",
    "frontend",
    "backend",
    "desktop",
    "performance",
    "security",
    "maintenance",
}
UPDATE_EVENTS = {
    "update_detected",
    "download_started",
    "download_completed",
    "install_succeeded",
    "install_failed",
}
DESKTOP_TARGETS = {("windows", "x64"), ("macos", "arm64")}
DEFAULT_DESKTOP_PLATFORM = "windows"
DEFAULT_DESKTOP_ARCHITECTURE = "x64"
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SHA512_RE = re.compile(r"^[0-9a-f]{128}$")
_MIN_OSSLSIGNCODE_VERSION = Version("2.12")
_DESKTOP_RELEASE_TRUST_MODES = {"authenticode", "detached_ed25519"}
_DESKTOP_SIGNED_PAYLOAD_SCHEMA = "kb-ai-desktop-update/v1"
_DESKTOP_SIGNED_PAYLOAD_KEYS = {
    "schema",
    "channel",
    "version",
    "filename",
    "size",
    "sha512",
}
_DESKTOP_SIGNATURE_KEYS = {"keyId", "algorithm", "signature"}
_DESKTOP_SIGNING_KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_PUBLIC_COPY_INTERNAL_TERMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("HyperFrames", re.compile(r"hyperframes", re.IGNORECASE)),
    ("GPU/CUDA", re.compile(r"\b(?:gpu|cuda|tensorrt|onnx|pytorch|nvenc)\b", re.IGNORECASE)),
    ("服务端组件", re.compile(r"\b(?:sidecar|worker|swiftshader|ffmpeg|libx264|playwright|fastapi)\b", re.IGNORECASE)),
    ("数据库实现", re.compile(r"\b(?:sqlite|wal)\b|数据库", re.IGNORECASE)),
    ("代码字段", re.compile(r"\b(?:video_path|use_custom_video|frontend-b|asyncio|pyd)\b", re.IGNORECASE)),
    ("校验算法", re.compile(r"\b(?:ed25519|sha-?(?:256|512)|etag|range)\b", re.IGNORECASE)),
    ("内部架构", re.compile(r"后端|显存|线程池|事件循环|制品校验|灰度发布|任务优先级|分队列|代码路径", re.IGNORECASE)),
    ("内部步骤", re.compile(r"\bstep\s*\d+\b", re.IGNORECASE)),
    ("代码标记", re.compile(r"`[^`]+`")),
)


class ReleaseServiceError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = int(status_code)
        self.detail = str(detail)


def normalize_desktop_target(
    platform: Any = DEFAULT_DESKTOP_PLATFORM,
    architecture: Any = DEFAULT_DESKTOP_ARCHITECTURE,
) -> tuple[str, str]:
    """Return a supported target, preserving the legacy Windows default."""

    normalized_platform = str(platform or DEFAULT_DESKTOP_PLATFORM).strip().lower()
    normalized_architecture = str(
        architecture or DEFAULT_DESKTOP_ARCHITECTURE
    ).strip().lower()
    aliases = {"darwin": "macos", "mac": "macos", "win32": "windows", "amd64": "x64"}
    normalized_platform = aliases.get(normalized_platform, normalized_platform)
    normalized_architecture = aliases.get(normalized_architecture, normalized_architecture)
    target = (normalized_platform, normalized_architecture)
    if target not in DESKTOP_TARGETS:
        raise ReleaseServiceError(
            422,
            "unsupported desktop target; expected windows/x64 or macos/arm64",
        )
    return target


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _load_json(value: Any, fallback: Any) -> Any:
    try:
        parsed = json.loads(str(value or ""))
    except (TypeError, ValueError, json.JSONDecodeError):
        return fallback
    return parsed


def find_internal_public_copy_terms(*values: Any) -> list[str]:
    """Return implementation-oriented terms that must not reach public release copy."""

    text = "\n".join(str(value or "") for value in values)
    return [label for label, pattern in _PUBLIC_COPY_INTERNAL_TERMS if pattern.search(text)]


def _ensure_release_copy_is_user_facing(release: dict[str, Any], entries: Iterable[dict[str, Any]]) -> None:
    matches = find_internal_public_copy_terms(
        release.get("title"),
        release.get("summary"),
        *(part for entry in entries for part in (entry.get("title"), entry.get("detail"))),
    )
    if matches:
        raise ReleaseServiceError(
            422,
            "更新动态只能写用户能感知的变化，请移除内部实现描述：" + "、".join(matches),
        )


def normalize_semver(value: str, *, field: str = "version", allow_empty: bool = False) -> str:
    normalized = str(value or "").strip()
    if allow_empty and not normalized:
        return ""
    if not SEMVER_PATTERN.fullmatch(normalized):
        raise ReleaseServiceError(422, f"{field} must be a complete semantic version such as 1.5.2")
    try:
        Version(normalized)
    except InvalidVersion as exc:
        raise ReleaseServiceError(422, f"{field} is not a valid semantic version") from exc
    return normalized


def normalize_release_display_version(version: Any, display_version: Any = "") -> str:
    """Keep user-facing release labels on the historical ``kb-口播-*`` convention."""

    semantic_version = str(version or "").strip()
    explicit = str(display_version or "").strip()
    # Legacy Markdown rows use synthetic 0.0.x+legacy database identities; their
    # original display labels are already the source of truth.
    if "+legacy." in semantic_version:
        return (explicit or semantic_version)[:128]
    if SEMVER_PATTERN.fullmatch(semantic_version):
        # Build metadata identifies an internal publication baseline and is not
        # part of the user-facing product label.
        public_version = semantic_version.split("+", 1)[0]
        return f"{PRODUCT_RELEASE_DISPLAY_PREFIX}-{public_version}"[:128]
    return (explicit or semantic_version)[:128]


def _version_is_older(current: str, target: str) -> bool:
    try:
        return Version(normalize_semver(current)) < Version(normalize_semver(target))
    except ReleaseServiceError:
        return bool(target) and str(current or "").strip() != str(target or "").strip()


def _version_is_newer(candidate: str, baseline: str) -> bool:
    return Version(normalize_semver(candidate)) > Version(normalize_semver(baseline))


def normalize_actor(actor: dict[str, Any] | None) -> dict[str, str]:
    raw = dict(actor or {})
    actor_type = str(raw.get("actor_type") or "admin").strip().lower()
    if actor_type not in ACTOR_TYPES:
        raise ReleaseServiceError(422, "unsupported release actor_type")
    return {
        "actor_type": actor_type,
        "actor_id": str(raw.get("actor_id") or raw.get("id") or "")[:128],
        "actor_name": str(raw.get("actor_name") or raw.get("username") or "")[:128],
        "ip_address": str(raw.get("ip_address") or "")[:80],
        "user_agent": str(raw.get("user_agent") or "")[:500],
    }


def _entry_payload(entry: dict[str, Any], section_order: int, entry_order: int) -> dict[str, Any]:
    title = str(entry.get("title") or "").strip()
    if not title:
        raise ReleaseServiceError(422, "every release entry requires a title")
    scope = str(entry.get("scope") or "all").strip().lower()
    if scope not in ENTRY_SCOPES:
        raise ReleaseServiceError(422, f"unsupported release entry scope: {scope}")
    raw_section_order = entry.get("section_order")
    raw_entry_order = entry.get("entry_order")
    return {
        "section_title": str(entry.get("section_title") or "更新内容").strip()[:200],
        "section_type": str(entry.get("section_type") or "other").strip()[:64],
        "scope": scope,
        "title": title[:500],
        "detail": str(entry.get("detail") or "").strip()[:5000],
        "section_order": max(0, int(section_order if raw_section_order is None else raw_section_order)),
        "entry_order": max(0, int(entry_order if raw_entry_order is None else raw_entry_order)),
    }


def normalize_entries(entries: Iterable[dict[str, Any]] | None) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    section_positions: dict[str, int] = {}
    section_counts: dict[str, int] = {}
    for index, raw_entry in enumerate(entries or []):
        section = str(raw_entry.get("section_title") or "更新内容").strip()
        if section not in section_positions:
            section_positions[section] = len(section_positions)
            section_counts[section] = 0
        item = _entry_payload(
            raw_entry,
            section_positions[section],
            section_counts[section],
        )
        section_counts[section] += 1
        normalized.append(item)
        if index >= 500:
            raise ReleaseServiceError(422, "one release supports at most 500 log entries")
    return normalized


def _audit(
    conn: sqlite3.Connection,
    *,
    release_id: str = "",
    desktop_release_id: str = "",
    actor: dict[str, Any] | None,
    action: str,
    reason: str = "",
    before: Any = None,
    after: Any = None,
    git_commit: str = "",
) -> str:
    normalized_actor = normalize_actor(actor)
    audit_id = f"release_audit_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO desktop_release_audits (
            id, release_id, desktop_release_id, actor_type, actor_id, actor_name,
            action, reason, before_json, after_json, git_commit,
            ip_address, user_agent, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audit_id,
            str(release_id or ""),
            str(desktop_release_id or ""),
            normalized_actor["actor_type"],
            normalized_actor["actor_id"],
            normalized_actor["actor_name"],
            str(action or "")[:128],
            str(reason or "")[:1000],
            _json(before if before is not None else {}),
            _json(after if after is not None else {}),
            str(git_commit or "")[:128],
            normalized_actor["ip_address"],
            normalized_actor["user_agent"],
            _now(),
        ),
    )
    return audit_id


def _entries_for_connection(conn: sqlite3.Connection, release_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, section_title, section_type, scope, title, detail,
               section_order, entry_order, created_at
        FROM product_release_entries
        WHERE release_id = ?
        ORDER BY section_order ASC, entry_order ASC, rowid ASC
        """,
        (release_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _latest_release_public_override(
    conn: sqlite3.Connection,
    release_id: str,
) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT * FROM product_release_public_overrides
        WHERE release_id = ?
        ORDER BY rowid DESC
        LIMIT 1
        """,
        (release_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _latest_entry_public_overrides(
    conn: sqlite3.Connection,
    entry_ids: Iterable[str],
) -> dict[str, dict[str, Any]]:
    normalized_ids = [str(value or "") for value in entry_ids if str(value or "")]
    if not normalized_ids:
        return {}
    placeholders = ",".join("?" for _ in normalized_ids)
    rows = conn.execute(
        f"""
        SELECT override.*
        FROM product_release_entry_public_overrides AS override
        JOIN (
            SELECT entry_id, MAX(rowid) AS latest_rowid
            FROM product_release_entry_public_overrides
            WHERE entry_id IN ({placeholders})
            GROUP BY entry_id
        ) AS latest ON latest.latest_rowid = override.rowid
        """,
        normalized_ids,
    ).fetchall()
    return {str(row["entry_id"]): dict(row) for row in rows}


def _public_entries_for_connection(
    conn: sqlite3.Connection,
    entries: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    source = [dict(entry) for entry in entries]
    overrides = _latest_entry_public_overrides(
        conn,
        (str(entry.get("id") or "") for entry in source),
    )
    public_entries: list[dict[str, Any]] = []
    for entry in source:
        override = overrides.get(str(entry.get("id") or ""))
        if override is not None and not bool(override.get("is_visible")):
            continue
        item = dict(entry)
        if override is not None:
            for source_key, public_key in (
                ("section_title", "public_section_title"),
                ("section_type", "public_section_type"),
                ("title", "public_title"),
                ("detail", "public_detail"),
            ):
                if override.get(public_key) is not None:
                    item[source_key] = str(override[public_key])
        public_entries.append(item)
    return public_entries


def _apply_public_release_copy(
    conn: sqlite3.Connection,
    release: dict[str, Any],
) -> dict[str, Any]:
    result = dict(release)
    release_id = str(result.get("id") or "")
    override = _latest_release_public_override(conn, release_id)
    if override is not None and not bool(override.get("is_visible")):
        result["title"] = ""
        result["summary"] = ""
        result["entries"] = []
        return result
    if override is not None:
        if override.get("public_title") is not None:
            result["title"] = str(override["public_title"])
        if override.get("public_summary") is not None:
            result["summary"] = str(override["public_summary"])
    result["entries"] = _public_entries_for_connection(conn, result.get("entries") or [])
    return result


def _serialize_desktop_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    result["validation"] = _load_json(result.pop("validation_json", "{}"), {})
    signature_status = str(result.get("signature_status") or "unknown")
    platform = str(result.get("platform") or DEFAULT_DESKTOP_PLATFORM)
    if platform == "macos":
        artifact_trust_mode = "manual_unsigned"
    elif signature_status == "unsigned":
        artifact_trust_mode = "detached_ed25519"
    elif signature_status == "valid":
        artifact_trust_mode = "authenticode"
    else:
        artifact_trust_mode = _desktop_release_trust_mode()
    result["trust_mode"] = artifact_trust_mode
    result["unsigned_approval_required"] = (
        platform == "windows" and artifact_trust_mode == "detached_ed25519"
    )
    result["auto_update_supported"] = platform == "windows"
    return result


def _desktop_for_connection(
    conn: sqlite3.Connection,
    release_id: str,
    *,
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> dict[str, Any] | None:
    platform, architecture = normalize_desktop_target(platform, architecture)
    row = conn.execute(
        """
        SELECT * FROM desktop_releases
        WHERE release_id = ? AND platform = ? AND architecture = ?
        """,
        (release_id, platform, architecture),
    ).fetchone()
    if row is None:
        return None
    return _serialize_desktop_row(row)


def _desktops_for_connection(
    conn: sqlite3.Connection,
    release_id: str,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM desktop_releases
        WHERE release_id = ?
        ORDER BY CASE platform WHEN 'windows' THEN 0 ELSE 1 END,
                 CASE architecture WHEN 'x64' THEN 0 ELSE 1 END,
                 rowid ASC
        """,
        (release_id,),
    ).fetchall()
    return [_serialize_desktop_row(row) for row in rows]


def _serialize_release(
    conn: sqlite3.Connection,
    row: sqlite3.Row | dict[str, Any],
    *,
    include_entries: bool = True,
    include_desktop: bool = True,
) -> dict[str, Any]:
    result = dict(row)
    result["contains_desktop_update"] = bool(result.get("contains_desktop_update"))
    result["validation"] = _load_json(result.pop("validation_json", "{}"), {})
    release_id = str(result.get("id") or "")
    if include_entries:
        result["entries"] = _entries_for_connection(conn, release_id)
    if include_desktop:
        desktops = _desktops_for_connection(conn, release_id)
        result["desktop_releases"] = desktops
        # Compatibility for existing Windows clients and the old admin UI.
        result["desktop_release"] = next(
            (
                desktop
                for desktop in desktops
                if desktop.get("platform") == DEFAULT_DESKTOP_PLATFORM
                and desktop.get("architecture") == DEFAULT_DESKTOP_ARCHITECTURE
            ),
            None,
        )
    return result


def get_release(release_id: str) -> dict[str, Any]:
    init_local_db()
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        return _serialize_release(conn, row)


def list_releases(
    *,
    page: int = 1,
    page_size: int = 20,
    status: str = "",
    channel: str = "",
) -> dict[str, Any]:
    init_local_db()
    safe_page = max(1, int(page))
    safe_size = max(1, min(int(page_size), 100))
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        if status not in RELEASE_STATUSES:
            raise ReleaseServiceError(422, "unsupported release status")
        clauses.append("status = ?")
        params.append(status)
    if channel:
        if channel not in {"stable", "beta"}:
            raise ReleaseServiceError(422, "unsupported release channel")
        clauses.append("channel = ?")
        params.append(channel)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(1) FROM product_releases {where}", params).fetchone()[0])
        rows = conn.execute(
            f"""
            SELECT * FROM product_releases
            {where}
            ORDER BY
                CASE status WHEN 'published' THEN 0 WHEN 'paused' THEN 1 WHEN 'validated' THEN 2
                            WHEN 'draft' THEN 3 ELSE 4 END,
                datetime(CASE WHEN published_at != '' THEN published_at ELSE created_at END) DESC,
                rowid DESC
            LIMIT ? OFFSET ?
            """,
            (*params, safe_size, (safe_page - 1) * safe_size),
        ).fetchall()
        items = [
            _serialize_release(conn, row, include_entries=False, include_desktop=True)
            for row in rows
        ]
    return {"items": items, "total": total, "page": safe_page, "page_size": safe_size}


def _insert_entries(
    conn: sqlite3.Connection,
    release_id: str,
    entries: list[dict[str, Any]],
    now: str,
) -> None:
    for entry in entries:
        conn.execute(
            """
            INSERT INTO product_release_entries (
                id, release_id, section_title, section_type, scope, title, detail,
                section_order, entry_order, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"release_entry_{uuid.uuid4().hex}",
                release_id,
                entry["section_title"],
                entry["section_type"],
                entry["scope"],
                entry["title"],
                entry["detail"],
                entry["section_order"],
                entry["entry_order"],
                now,
            ),
        )


def _offered_desktop_version(conn: sqlite3.Connection, release_id: str, channel: str) -> str:
    own = conn.execute(
        """
        SELECT desktop_version FROM desktop_releases
        WHERE release_id = ? AND platform = 'windows' AND architecture = 'x64'
        """,
        (release_id,),
    ).fetchone()
    if own is not None:
        return str(own["desktop_version"] or "")
    latest = conn.execute(
        """
        SELECT d.desktop_version
        FROM desktop_releases d JOIN product_releases p ON p.id = d.release_id
        WHERE p.channel = ?
          AND d.platform = 'windows'
          AND d.architecture = 'x64'
          AND p.status IN ('published', 'paused', 'replaced')
          AND p.paused_at = ''
          AND p.withdrawn_at = ''
        ORDER BY datetime(p.published_at) DESC, p.rowid DESC LIMIT 1
        """,
        (channel,),
    ).fetchone()
    return str(latest["desktop_version"] or "") if latest is not None else ""


def _ensure_min_supported_is_offered(conn: sqlite3.Connection, row: dict[str, Any] | sqlite3.Row) -> None:
    minimum = str(row["min_supported_desktop_version"] or "")
    if not minimum:
        return
    offered = _offered_desktop_version(conn, str(row["id"]), str(row["channel"]))
    if not offered:
        raise ReleaseServiceError(422, "min_supported_desktop_version requires an offered desktop release")
    if _version_is_newer(minimum, offered):
        raise ReleaseServiceError(422, "min_supported_desktop_version cannot exceed the offered desktop version")


def _ensure_monotonic_publish_version(conn: sqlite3.Connection, row: dict[str, Any] | sqlite3.Row) -> None:
    prior_rows = conn.execute(
        """
        SELECT version FROM product_releases
        WHERE channel = ? AND id != ? AND status IN ('published', 'paused', 'replaced')
        """,
        (row["channel"], row["id"]),
    ).fetchall()
    version = str(row["version"])
    for prior in prior_rows:
        if not _version_is_newer(version, str(prior["version"])):
            raise ReleaseServiceError(409, "published release version must be greater than every prior release in its channel")


def _ensure_monotonic_desktop_version(
    conn: sqlite3.Connection,
    row: dict[str, Any] | sqlite3.Row,
) -> None:
    if not bool(row["contains_desktop_update"]):
        return
    if str(row["channel"] or "") != "stable":
        raise ReleaseServiceError(
            422,
            "desktop auto-update currently supports only the stable channel",
        )
    own_rows = conn.execute(
        """
        SELECT desktop_version, platform, architecture FROM desktop_releases
        WHERE release_id = ?
        """,
        (str(row["id"]),),
    ).fetchall()
    if not own_rows:
        return
    for own in own_rows:
        desktop_version = str(own["desktop_version"] or "")
        prior_rows = conn.execute(
            """
            SELECT d.desktop_version
            FROM desktop_releases d
            JOIN product_releases p ON p.id = d.release_id
            WHERE d.release_id != ?
              AND d.platform = ? AND d.architecture = ?
              AND p.status IN ('published', 'paused', 'replaced')
            """,
            (str(row["id"]), own["platform"], own["architecture"]),
        ).fetchall()
        for prior in prior_rows:
            if not _version_is_newer(desktop_version, str(prior["desktop_version"])):
                raise ReleaseServiceError(
                    409,
                    "desktop release version must be greater than every prior release for its target",
                )


def _normalized_release_fields(payload: dict[str, Any], *, partial: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {}
    if not partial or "version" in payload:
        result["version"] = normalize_semver(str(payload.get("version") or ""))
    if not partial or "display_version" in payload or "version" in payload:
        result["display_version"] = normalize_release_display_version(
            result.get("version") or payload.get("version"),
            payload.get("display_version"),
        )
    if not partial or "title" in payload:
        title = str(payload.get("title") or "").strip()
        if not title:
            raise ReleaseServiceError(422, "release title is required")
        result["title"] = title[:300]
    for name, limit in (("summary", 5000), ("online_commit", 128), ("desktop_commit", 128)):
        if not partial or name in payload:
            result[name] = str(payload.get(name) or "").strip()[:limit]
    if not partial or "channel" in payload:
        channel = str(payload.get("channel") or "stable").strip().lower()
        if channel not in {"stable", "beta"}:
            raise ReleaseServiceError(422, "channel must be stable or beta")
        result["channel"] = channel
    if not partial or "update_policy" in payload:
        policy = str(payload.get("update_policy") or "optional").strip().lower()
        if policy not in UPDATE_POLICIES:
            raise ReleaseServiceError(422, "unsupported update_policy")
        result["update_policy"] = policy
    if not partial or "min_supported_desktop_version" in payload:
        result["min_supported_desktop_version"] = normalize_semver(
            str(payload.get("min_supported_desktop_version") or ""),
            field="min_supported_desktop_version",
            allow_empty=True,
        )
    if not partial or "force_after" in payload:
        force_after = str(payload.get("force_after") or "").strip()
        if force_after:
            try:
                datetime.fromisoformat(force_after.replace("Z", "+00:00"))
            except ValueError as exc:
                raise ReleaseServiceError(422, "force_after must be an ISO-8601 timestamp") from exc
        result["force_after"] = force_after
    if not partial or "force_scope" in payload:
        force_scope = str(payload.get("force_scope") or "local_features").strip().lower()
        if force_scope not in FORCE_SCOPES:
            raise ReleaseServiceError(422, "unsupported force_scope")
        result["force_scope"] = force_scope
    if not partial or "staging_percentage" in payload:
        staging = int(payload.get("staging_percentage", 100))
        if not 0 <= staging <= 100:
            raise ReleaseServiceError(422, "staging_percentage must be between 0 and 100")
        result["staging_percentage"] = staging
    if not partial or "contains_desktop_update" in payload:
        result["contains_desktop_update"] = 1 if bool(payload.get("contains_desktop_update")) else 0
    return result


def create_release(
    payload: dict[str, Any],
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    fields = _normalized_release_fields(payload)
    entries = normalize_entries(payload.get("entries"))
    normalized_actor = normalize_actor(actor)
    release_id = f"release_{uuid.uuid4().hex}"
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                INSERT INTO product_releases (
                    id, version, display_version, title, summary, status, channel,
                    update_policy, min_supported_desktop_version, force_after, force_scope,
                    staging_percentage, online_commit, desktop_commit, contains_desktop_update,
                    created_by_actor_type, created_by_actor_id, created_by_actor_name,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    release_id,
                    fields["version"],
                    fields["display_version"],
                    fields["title"],
                    fields["summary"],
                    fields["channel"],
                    fields["update_policy"],
                    fields["min_supported_desktop_version"],
                    fields["force_after"],
                    fields["force_scope"],
                    fields["staging_percentage"],
                    fields["online_commit"],
                    fields["desktop_commit"],
                    fields["contains_desktop_update"],
                    normalized_actor["actor_type"],
                    normalized_actor["actor_id"],
                    normalized_actor["actor_name"],
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            if "version" in str(exc).lower() or "unique" in str(exc).lower():
                raise ReleaseServiceError(409, "release version already exists") from exc
            raise
        _insert_entries(conn, release_id, entries, now)
        after_row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, after_row)
        _audit(
            conn,
            release_id=release_id,
            actor=actor,
            action="create_draft",
            reason=reason,
            after=after,
            git_commit=fields["online_commit"],
        )
    return get_release(release_id)


def update_release_draft(
    release_id: str,
    payload: dict[str, Any],
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    if not payload:
        raise ReleaseServiceError(422, "at least one draft field is required")
    fields = _normalized_release_fields(payload, partial=True)
    entries = normalize_entries(payload.get("entries")) if "entries" in payload else None
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "draft":
            raise ReleaseServiceError(409, "only draft releases can be edited")
        before = _serialize_release(conn, row)
        if fields.get("contains_desktop_update") == 0 and before.get("desktop_releases"):
            raise ReleaseServiceError(
                409,
                "remove the draft desktop artifact before disabling contains_desktop_update",
            )
        if fields:
            fields["updated_at"] = _now()
            assignments = ", ".join(f"{name} = ?" for name in fields)
            try:
                conn.execute(
                    f"UPDATE product_releases SET {assignments} WHERE id = ?",
                    (*fields.values(), release_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ReleaseServiceError(409, "release version already exists") from exc
        if entries is not None:
            conn.execute("DELETE FROM product_release_entries WHERE release_id = ?", (release_id,))
            _insert_entries(conn, release_id, entries, _now())
        updated_row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, updated_row)
        _audit(
            conn,
            release_id=release_id,
            actor=actor,
            action="update_draft",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def delete_release_draft(
    release_id: str,
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> None:
    init_local_db()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "draft":
            raise ReleaseServiceError(409, "only draft releases can be deleted")
        before = _serialize_release(conn, row)
        desktops = list(before.get("desktop_releases") or [])
        desktop_id = str((desktops[0] if desktops else {}).get("id") or "")
        # Audit first: the audit table intentionally has no FK so a deleted draft
        # remains permanently attributable.
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=desktop_id,
            actor=actor,
            action="delete_draft",
            reason=reason,
            before=before,
            git_commit=str(before.get("online_commit") or ""),
        )
        if desktops:
            conn.execute("DELETE FROM desktop_releases WHERE release_id = ?", (release_id,))
        conn.execute("DELETE FROM product_releases WHERE id = ?", (release_id,))


def _desktop_release_root(
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> Path:
    platform, architecture = normalize_desktop_target(platform, architecture)
    if platform == "windows":
        configured = os.getenv("APP_DESKTOP_RELEASE_DIR", "").strip()
        fallback = PROJECT_ROOT / "downloads" / "desktop" / "windows"
    else:
        configured = os.getenv("APP_DESKTOP_MACOS_ARM64_RELEASE_DIR", "").strip()
        fallback = PROJECT_ROOT / "downloads" / "desktop" / "macos" / architecture
    return Path(configured).resolve() if configured else fallback.resolve()


def _desktop_release_url_prefix(
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> str:
    platform, architecture = normalize_desktop_target(platform, architecture)
    if platform == "windows":
        configured = os.getenv("APP_DESKTOP_RELEASE_URL_PREFIX", "").strip()
        prefix = configured or "/downloads/desktop/windows"
        env_name = "APP_DESKTOP_RELEASE_URL_PREFIX"
    else:
        configured = os.getenv("APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX", "").strip()
        prefix = configured or f"/downloads/desktop/macos/{architecture}"
        env_name = "APP_DESKTOP_MACOS_ARM64_RELEASE_URL_PREFIX"
    if not prefix.startswith("/") or "://" in prefix or "?" in prefix or "#" in prefix:
        raise ReleaseServiceError(500, f"{env_name} must be a local absolute URL path")
    return prefix.rstrip("/") or "/"


def _is_safe_artifact_within_root(candidate: Path, root: Path) -> bool:
    abs_root = Path(os.path.abspath(str(root.resolve())))
    lexical = Path(os.path.abspath(str(candidate)))
    try:
        lexical.relative_to(abs_root)
    except ValueError:
        return False
    try:
        resolved = lexical.resolve()
    except OSError:
        return False
    try:
        resolved.relative_to(abs_root)
        return True
    except ValueError:
        xgc_pool = Path("/.xgcos/.links")
        if lexical.is_symlink() and xgc_pool.is_dir():
            try:
                resolved.relative_to(xgc_pool.resolve())
                return True
            except ValueError:
                return False
        return False


def _resolve_artifact_path(
    raw_path: str,
    *,
    required: bool = False,
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> Path | None:
    normalized = str(raw_path or "").strip()
    if not normalized:
        if required:
            raise ReleaseServiceError(422, "installer_path is required for a desktop release")
        return None
    root = _desktop_release_root(platform, architecture)
    raw_candidate = Path(normalized)
    lexical = Path(os.path.abspath(str(raw_candidate if raw_candidate.is_absolute() else (root / raw_candidate))))
    if not _is_safe_artifact_within_root(lexical, root):
        raise ReleaseServiceError(422, "desktop artifact path must stay inside its configured target directory")
    return lexical if lexical.is_symlink() else lexical.resolve()


def _validate_served_url(
    raw_url: str,
    *,
    path: Path | None,
    kind: str,
    required: bool = False,
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> str:
    """Accept only an nginx-local URL that names the registered artifact.

    The API never fetches a caller-provided URL: this prevents release metadata
    from advertising an unrelated host or a file outside the configured served
    directory.  ``latest`` is retained as the documented installer alias.
    """

    value = str(raw_url or "").strip()
    if not value:
        if required:
            raise ReleaseServiceError(422, f"{kind}_url is required")
        return ""
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ReleaseServiceError(422, f"{kind}_url must be a local artifact URL without query parameters")
    decoded_path = unquote(parsed.path)
    prefix = _desktop_release_url_prefix(platform, architecture)
    prefix_with_separator = prefix if prefix.endswith("/") else prefix + "/"
    if not decoded_path.startswith(prefix_with_separator):
        raise ReleaseServiceError(422, f"{kind}_url must use the configured desktop download prefix")
    relative = decoded_path[len(prefix_with_separator) :]
    if not relative or "\\" in relative or any(part in {"", ".", ".."} for part in relative.split("/")):
        raise ReleaseServiceError(422, f"{kind}_url contains an unsafe path")
    if path is not None:
        filename = path.name
        offered_name = relative.rsplit("/", 1)[-1]
        aliases = {filename}
        if kind == "installer":
            aliases.add("latest")
        if offered_name not in aliases:
            raise ReleaseServiceError(422, f"{kind}_url must name the registered {kind} file")
    return decoded_path


def _normalize_hash(value: Any, *, algorithm: str, field: str) -> str:
    normalized = str(value or "").strip().lower()
    pattern = _SHA256_RE if algorithm == "sha256" else _SHA512_RE
    if normalized and not pattern.fullmatch(normalized):
        raise ReleaseServiceError(422, f"{field} must be a lowercase hexadecimal {algorithm.upper()} digest")
    return normalized


def _desktop_release_trust_mode() -> str:
    """Return the explicitly selected trust model, failing closed on typos.

    Production defaults to Authenticode.  Local development keeps the legacy
    optional-Authenticode behaviour when no new mode is configured, but the
    detached mode is *never* selected implicitly.
    """

    explicit = os.getenv("APP_DESKTOP_RELEASE_TRUST_MODE", "").strip().lower()
    if explicit:
        if explicit not in _DESKTOP_RELEASE_TRUST_MODES:
            raise ReleaseServiceError(
                503,
                "APP_DESKTOP_RELEASE_TRUST_MODE must be authenticode or detached_ed25519",
            )
        return explicit
    return "authenticode"


def _signature_required() -> bool:
    trust_mode = _desktop_release_trust_mode()
    if trust_mode == "detached_ed25519":
        return False
    if os.getenv("APP_DESKTOP_RELEASE_TRUST_MODE", "").strip():
        return True
    if os.getenv("APP_ENV", "").strip().lower() in {"production", "prod"}:
        return True
    explicit = os.getenv("APP_DESKTOP_REQUIRE_CODE_SIGNATURE", "").strip().lower()
    return bool(explicit and explicit in {"1", "true", "yes", "on"})


def _detached_metadata_signature_required() -> bool:
    return bool(os.getenv("APP_DESKTOP_RELEASE_TRUST_MODE", "").strip()) or (
        os.getenv("APP_ENV", "").strip().lower() in {"production", "prod"}
    )


def _signature_ca_file() -> Path | None:
    """Return the explicit/system trust bundle used by Linux Authenticode verification.

    ``osslsigncode`` can validate the PE digest without a CA file, but that only
    proves that the file matches *some* embedded certificate.  A production
    release must also prove that the signer chains to the container's trusted
    roots, so verification fails closed when the trust bundle is unavailable.
    """

    configured = os.getenv("APP_DESKTOP_SIGNATURE_CA_FILE", "").strip()
    candidates = [
        Path(configured) if configured else None,
        Path("/etc/ssl/certs/ca-certificates.crt"),
        Path("/etc/pki/tls/certs/ca-bundle.crt"),
    ]
    for candidate in candidates:
        if candidate is not None and candidate.is_file():
            return candidate.resolve()
    return None


def _osslsigncode_runtime_status(verifier: str) -> tuple[bool, str]:
    """Reject vulnerable system packages before parsing an untrusted PE file."""

    try:
        completed = subprocess.run(
            [verifier, "--version"],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return False, "osslsigncode version check failed"
    output = "\n".join(filter(None, (completed.stdout, completed.stderr)))
    match = re.search(r"(?i)osslsigncode\s+([0-9]+(?:\.[0-9]+)+)", output)
    if completed.returncode != 0 or not match:
        return False, "osslsigncode version could not be determined"
    try:
        detected = Version(match.group(1))
    except InvalidVersion:
        return False, "osslsigncode version is invalid"
    if detected < _MIN_OSSLSIGNCODE_VERSION:
        return False, (
            f"osslsigncode {detected} is below the secure minimum "
            f"{_MIN_OSSLSIGNCODE_VERSION}"
        )
    return True, str(detected)


def _verify_windows_signature_with_osslsigncode(path: Path) -> dict[str, str]:
    verifier = shutil.which("osslsigncode")
    if not verifier:
        return {
            "status": "unavailable",
            "method": "osslsigncode",
            "detail": "osslsigncode verifier unavailable",
        }
    runtime_ok, runtime_detail = _osslsigncode_runtime_status(verifier)
    if not runtime_ok:
        return {
            "status": "unavailable",
            "method": "osslsigncode",
            "detail": runtime_detail,
        }
    ca_file = _signature_ca_file()
    if ca_file is None:
        return {
            "status": "unavailable",
            "method": "osslsigncode",
            "detail": "trusted CA bundle unavailable",
        }
    expected_sha1 = os.getenv("APP_DESKTOP_EXPECTED_SIGNER_SHA1", "").replace(" ", "").upper()
    if expected_sha1 and not re.fullmatch(r"[0-9A-F]{40}", expected_sha1):
        return {
            "status": "unavailable",
            "method": "osslsigncode",
            "detail": "configured signer SHA-1 thumbprint is invalid",
        }
    command = [
        verifier,
        "verify",
        "-CAfile",
        str(ca_file),
        "-TSA-CAfile",
        str(ca_file),
    ]
    if expected_sha1:
        # osslsigncode computes the SHA-1 over the leaf certificate DER,
        # which is the same identity represented by the Windows thumbprint.
        command.extend(("-require-leaf-hash", f"sha1:{expected_sha1}"))
    command.extend(("-in", str(path)))
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return {
            "status": "unavailable",
            "method": "osslsigncode",
            "detail": "osslsigncode verification failed to run",
        }
    output = "\n".join(filter(None, (completed.stdout, completed.stderr)))
    subject_match = re.search(r"(?mi)^\s*Subject:\s*(.+?)\s*$", output)
    result = {
        "status": "valid" if completed.returncode == 0 else "invalid",
        "method": "osslsigncode",
    }
    if subject_match:
        result["signer_subject"] = subject_match.group(1).strip()[:500]
    if expected_sha1 and completed.returncode == 0:
        result["signer_thumbprint"] = expected_sha1
        result["identity_pinned"] = True
    if completed.returncode != 0:
        result["detail"] = f"osslsigncode rejected the signature (exit {completed.returncode})"
    return result


def _verify_windows_signature(path: Path) -> dict[str, str]:
    """Return verifier evidence; never promote client-provided signature status."""

    if os.name != "nt":
        return _verify_windows_signature_with_osslsigncode(path)
    command = (
        "$s=Get-AuthenticodeSignature -LiteralPath $args[0];"
        "[pscustomobject]@{Status=[string]$s.Status;Subject=[string]$s.SignerCertificate.Subject;"
        "Thumbprint=[string]$s.SignerCertificate.Thumbprint;Timestamped=[bool]$s.TimeStamperCertificate}"
        "|ConvertTo-Json -Compress"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command, str(path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if completed.returncode != 0:
            return {"status": "unavailable", "method": "authenticode", "detail": "PowerShell verification failed"}
        data = json.loads(completed.stdout or "{}")
        status = "valid" if str(data.get("Status") or "").lower() == "valid" else "invalid"
        return {
            "status": status,
            "method": "authenticode",
            "signer_subject": str(data.get("Subject") or "")[:500],
            "signer_thumbprint": str(data.get("Thumbprint") or "").replace(" ", "").upper()[:128],
            "timestamped": bool(data.get("Timestamped")),
        }
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return {"status": "unavailable", "method": "authenticode", "detail": "signature verifier unavailable"}


def _enforce_expected_signer(signature: dict[str, Any]) -> None:
    if not _signature_required():
        return
    expected_subject = os.getenv("APP_DESKTOP_EXPECTED_SIGNER_SUBJECT", "").strip()
    expected_sha1 = os.getenv("APP_DESKTOP_EXPECTED_SIGNER_SHA1", "").replace(" ", "").upper()
    if expected_sha1 and not re.fullmatch(r"[0-9A-F]{40}", expected_sha1):
        raise ReleaseServiceError(503, "configured desktop signer SHA-1 thumbprint is invalid")
    if not expected_subject and not expected_sha1:
        raise ReleaseServiceError(503, "trusted desktop signer identity is not configured")
    if signature.get("status") != "valid":
        return
    if expected_subject:
        actual_subject = str(signature.get("signer_subject") or "")

        def normalize_subject(value: str) -> str:
            return re.sub(r"\s+", "", value).casefold()

        if normalize_subject(actual_subject) != normalize_subject(expected_subject):
            raise ReleaseServiceError(
                422,
                "desktop installer signer subject does not match the pinned product signer",
            )
    if expected_sha1:
        actual_sha1 = str(signature.get("signer_thumbprint") or "").replace(" ", "").upper()
        if not actual_sha1:
            raise ReleaseServiceError(
                503,
                "signature verifier cannot confirm the pinned signer thumbprint",
            )
        if actual_sha1 != expected_sha1:
            raise ReleaseServiceError(
                422,
                "desktop installer signer thumbprint does not match the pinned product signer",
            )


def _metadata_sha512_matches(value: Any, installer_sha512: str) -> bool:
    normalized = str(value or "").strip()
    expected_base64 = base64.b64encode(bytes.fromhex(installer_sha512)).decode("ascii")
    return normalized == expected_base64 or (
        bool(_SHA512_RE.fullmatch(normalized.lower()))
        and normalized.lower() == installer_sha512
    )


def _metadata_artifact_name(value: Any) -> str:
    parsed = urlsplit(str(value or "").strip())
    return Path(unquote(parsed.path)).name


def _load_updater_metadata(metadata: Path) -> dict[str, Any]:
    try:
        text = metadata.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ReleaseServiceError(422, "updater metadata must be UTF-8 text") from exc
    if len(text.encode("utf-8")) > 1024 * 1024:
        raise ReleaseServiceError(422, "updater metadata exceeds the 1 MiB safety limit")
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ReleaseServiceError(422, "updater metadata is not valid YAML") from exc
    if not isinstance(document, dict):
        raise ReleaseServiceError(422, "updater metadata root must be an object")
    return document


def _validate_metadata_coherence(
    metadata: Path | None,
    desktop: dict[str, Any],
    installer_sha512: str,
    *,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if metadata is None:
        raise ReleaseServiceError(422, "desktop updater metadata latest.yml is required")
    document = document if document is not None else _load_updater_metadata(metadata)
    # KB-AI distributes a full NSIS installer. electron-updater's optional
    # `packages` entry represents a second web-installer payload, which is not
    # bound by the v1 signed payload. Reject it instead of validating one EXE
    # and allowing another artifact to reach the installer.
    if document.get("packages") is not None:
        raise ReleaseServiceError(422, "updater metadata web-installer packages are not supported")
    if not document.get("version"):
        raise ReleaseServiceError(422, "updater metadata is missing version")
    metadata_version = normalize_semver(str(document["version"]), field="metadata version")
    if metadata_version != str(desktop.get("desktop_version") or ""):
        raise ReleaseServiceError(422, "updater metadata version does not match desktop_version")
    installer_name = Path(str(desktop.get("installer_path") or "")).name
    if not document.get("path"):
        raise ReleaseServiceError(422, "updater metadata is missing installer path")
    if _metadata_artifact_name(document.get("path")) != installer_name:
        raise ReleaseServiceError(422, "updater metadata does not reference the registered installer")
    if not document.get("sha512"):
        raise ReleaseServiceError(422, "updater metadata is missing installer SHA-512")
    if not _metadata_sha512_matches(document.get("sha512"), installer_sha512):
        raise ReleaseServiceError(422, "updater metadata SHA-512 does not match the registered installer")

    files = document.get("files")
    if not isinstance(files, list) or len(files) != 1:
        raise ReleaseServiceError(422, "updater metadata must contain exactly one full installer file entry")
    matches = [
        (index, item)
        for index, item in enumerate(files)
        if isinstance(item, dict)
        and _metadata_artifact_name(item.get("url") or item.get("path")) == installer_name
    ]
    if len(matches) != 1:
        raise ReleaseServiceError(422, "updater metadata must contain exactly one matching installer entry")
    file_index, installer_entry = matches[0]
    if set(installer_entry) != {"url", "sha512", "size"}:
        raise ReleaseServiceError(
            422,
            "updater metadata installer entry may contain only url, sha512, and size",
        )
    if not _metadata_sha512_matches(installer_entry.get("sha512"), installer_sha512):
        raise ReleaseServiceError(422, "updater metadata installer entry SHA-512 does not match")
    try:
        metadata_size = int(installer_entry.get("size"))
    except (TypeError, ValueError) as exc:
        raise ReleaseServiceError(422, "updater metadata installer entry size is required") from exc
    installer_size = int(desktop.get("installer_size") or 0)
    if installer_size <= 0:
        installer_path = _resolve_artifact_path(str(desktop.get("installer_path") or ""), required=True)
        assert installer_path is not None
        installer_size = installer_path.stat().st_size
    if metadata_size != installer_size:
        raise ReleaseServiceError(422, "updater metadata installer entry size does not match")
    return {
        "checked": True,
        "version": metadata_version,
        "references_installer": True,
        "installer_sha512_matched": True,
        "installer_size_matched": True,
        "installer_file_index": file_index,
    }


def _desktop_update_public_keys() -> dict[str, Ed25519PublicKey]:
    raw = os.getenv("APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON", "").strip()
    if not raw:
        raise ReleaseServiceError(503, "detached desktop update public keys are not configured")
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReleaseServiceError(503, "APP_DESKTOP_UPDATE_PUBLIC_KEYS_JSON is not valid JSON") from exc
    if not isinstance(parsed, dict) or not parsed or len(parsed) > 64:
        raise ReleaseServiceError(503, "desktop update public keys must be a non-empty JSON object")
    result: dict[str, Ed25519PublicKey] = {}
    for raw_key_id, raw_key in parsed.items():
        key_id = str(raw_key_id or "")
        if not _DESKTOP_SIGNING_KEY_ID_RE.fullmatch(key_id) or not isinstance(raw_key, str):
            raise ReleaseServiceError(503, "desktop update public key configuration is invalid")
        try:
            der = base64.b64decode(raw_key, validate=True)
            if base64.b64encode(der).decode("ascii") != raw_key:
                raise ValueError("non-canonical base64")
            public_key = serialization.load_der_public_key(der)
        except (TypeError, ValueError) as exc:
            raise ReleaseServiceError(503, f"desktop update public key {key_id} is invalid") from exc
        if not isinstance(public_key, Ed25519PublicKey):
            raise ReleaseServiceError(503, f"desktop update public key {key_id} is not Ed25519")
        result[key_id] = public_key
    return result


def _decode_base64url_no_padding(value: Any, *, field: str, max_bytes: int) -> bytes:
    if not isinstance(value, str) or not value or "=" in value or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ReleaseServiceError(422, f"{field} must be unpadded base64url text")
    if len(value) % 4 == 1:
        raise ReleaseServiceError(422, f"{field} is not valid base64url")
    try:
        decoded = base64.urlsafe_b64decode(value + ("=" * (-len(value) % 4)))
    except (ValueError, TypeError) as exc:
        raise ReleaseServiceError(422, f"{field} is not valid base64url") from exc
    if len(decoded) > max_bytes:
        raise ReleaseServiceError(422, f"{field} exceeds its safety limit")
    canonical = base64.urlsafe_b64encode(decoded).decode("ascii").rstrip("=")
    if canonical != value:
        raise ReleaseServiceError(422, f"{field} is not canonical base64url")
    return decoded


def _canonical_desktop_signed_payload(
    *,
    desktop_version: str,
    installer_name: str,
    installer_size: int,
    installer_sha512: str,
) -> tuple[dict[str, Any], bytes]:
    payload = {
        "schema": _DESKTOP_SIGNED_PAYLOAD_SCHEMA,
        "channel": "stable",
        "version": desktop_version,
        "filename": installer_name,
        "size": installer_size,
        "sha512": base64.b64encode(bytes.fromhex(installer_sha512)).decode("ascii"),
    }
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return payload, canonical


def _verify_pe_certificate_directory_is_empty(path: Path) -> dict[str, Any]:
    """Parse PE headers and require an empty Authenticode certificate table."""

    try:
        file_size = path.stat().st_size
        with path.open("rb") as handle:
            dos = handle.read(64)
            if len(dos) != 64 or dos[:2] != b"MZ":
                raise ReleaseServiceError(422, "detached desktop installer is not a valid PE executable")
            pe_offset = struct.unpack_from("<I", dos, 0x3C)[0]
            if pe_offset < 64 or pe_offset > min(file_size - 24, 16 * 1024 * 1024):
                raise ReleaseServiceError(422, "detached desktop installer has an invalid PE header offset")
            handle.seek(pe_offset)
            header = handle.read(24)
            if len(header) != 24 or header[:4] != b"PE\0\0":
                raise ReleaseServiceError(422, "detached desktop installer has an invalid PE signature")
            optional_size = struct.unpack_from("<H", header, 20)[0]
            if optional_size <= 0 or optional_size > 4096:
                raise ReleaseServiceError(422, "detached desktop installer has an invalid optional header")
            optional = handle.read(optional_size)
    except OSError as exc:
        raise ReleaseServiceError(422, "detached desktop installer PE headers could not be read") from exc
    if len(optional) != optional_size:
        raise ReleaseServiceError(422, "detached desktop installer optional header is truncated")
    magic = struct.unpack_from("<H", optional, 0)[0] if len(optional) >= 2 else 0
    if magic == 0x10B:
        directory_count_offset, directory_offset = 92, 96
    elif magic == 0x20B:
        directory_count_offset, directory_offset = 108, 112
    else:
        raise ReleaseServiceError(422, "detached desktop installer uses an unsupported PE format")
    if optional_size < directory_count_offset + 4:
        raise ReleaseServiceError(422, "detached desktop installer data-directory header is truncated")
    directory_count = struct.unpack_from("<I", optional, directory_count_offset)[0]
    certificate_offset = 0
    certificate_size = 0
    if directory_count > 4:
        certificate_entry_offset = directory_offset + (4 * 8)
        if optional_size < certificate_entry_offset + 8:
            raise ReleaseServiceError(422, "detached desktop installer certificate directory is truncated")
        certificate_offset, certificate_size = struct.unpack_from(
            "<II", optional, certificate_entry_offset
        )
    if certificate_offset != 0 or certificate_size != 0:
        raise ReleaseServiceError(
            422,
            "detached desktop installer must be strictly unsigned (PE certificate directory is not empty)",
        )
    return {
        "checked": True,
        "certificate_directory_empty": True,
        "pe_format": "PE32+" if magic == 0x20B else "PE32",
    }


def _verify_detached_ed25519_metadata(
    document: dict[str, Any],
    *,
    desktop_version: str,
    installer_name: str,
    installer_size: int,
    installer_sha512: str,
) -> dict[str, Any]:
    """Verify the release-owned signature over a strict, canonical payload."""

    expected_payload, canonical_payload = _canonical_desktop_signed_payload(
        desktop_version=desktop_version,
        installer_name=installer_name,
        installer_size=installer_size,
        installer_sha512=installer_sha512,
    )
    encoded_payload = document.get("kbSignedPayload")
    canonical_from_metadata = _decode_base64url_no_padding(
        encoded_payload,
        field="kbSignedPayload",
        max_bytes=4096,
    )
    if canonical_from_metadata != canonical_payload:
        raise ReleaseServiceError(422, "kbSignedPayload is not the exact canonical desktop payload")
    try:
        payload = json.loads(canonical_from_metadata.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReleaseServiceError(422, "kbSignedPayload is not canonical UTF-8 JSON") from exc
    if not isinstance(payload, dict) or set(payload) != _DESKTOP_SIGNED_PAYLOAD_KEYS:
        raise ReleaseServiceError(422, "kbSignedPayload must contain exactly the v1 signed fields")
    if isinstance(payload.get("size"), bool) or not isinstance(payload.get("size"), int):
        raise ReleaseServiceError(422, "kbSignedPayload size must be an integer")
    if payload != expected_payload:
        raise ReleaseServiceError(422, "kbSignedPayload does not match the verified desktop artifact")
    if document.get("sha512") != expected_payload["sha512"]:
        raise ReleaseServiceError(422, "detached signature requires canonical base64 updater SHA-512")

    signatures = document.get("kbSignatures")
    if not isinstance(signatures, list) or not signatures or len(signatures) > 32:
        raise ReleaseServiceError(422, "kbSignatures must be a non-empty signature list")
    public_keys = _desktop_update_public_keys()
    seen_key_ids: set[str] = set()
    verified_key_ids: list[str] = []
    unknown_key_ids: list[str] = []
    for item in signatures:
        if not isinstance(item, dict) or set(item) != _DESKTOP_SIGNATURE_KEYS:
            raise ReleaseServiceError(422, "each kbSignatures entry must contain exactly keyId, algorithm, signature")
        key_id = item.get("keyId")
        if not isinstance(key_id, str) or not _DESKTOP_SIGNING_KEY_ID_RE.fullmatch(key_id):
            raise ReleaseServiceError(422, "kbSignatures contains an invalid keyId")
        if key_id in seen_key_ids:
            raise ReleaseServiceError(422, "kbSignatures contains a duplicate keyId")
        seen_key_ids.add(key_id)
        if item.get("algorithm") != "ed25519":
            raise ReleaseServiceError(422, "kbSignatures algorithm must be ed25519")
        raw_signature = item.get("signature")
        if not isinstance(raw_signature, str):
            raise ReleaseServiceError(422, "kbSignatures signature must be base64 text")
        signature = _decode_base64url_no_padding(
            raw_signature,
            field="kbSignatures signature",
            max_bytes=64,
        )
        if len(signature) != 64:
            raise ReleaseServiceError(422, "kbSignatures signature must be 64 bytes")
        public_key = public_keys.get(key_id)
        if public_key is None:
            unknown_key_ids.append(key_id)
            continue
        try:
            public_key.verify(signature, canonical_payload)
        except InvalidSignature as exc:
            raise ReleaseServiceError(422, f"detached desktop signature is invalid for key {key_id}") from exc
        verified_key_ids.append(key_id)
    if not verified_key_ids:
        raise ReleaseServiceError(422, "no detached desktop signature matches a trusted key")
    return {
        "status": "unsigned",
        "method": "detached_ed25519",
        "detached_signature_valid": True,
        "verified_key_ids": sorted(verified_key_ids),
        "unknown_key_ids": sorted(unknown_key_ids),
        "payload_sha256": hashlib.sha256(canonical_payload).hexdigest(),
        "payload_schema": _DESKTOP_SIGNED_PAYLOAD_SCHEMA,
    }


def set_desktop_artifact(
    release_id: str,
    payload: dict[str, Any],
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    desktop_version = normalize_semver(str(payload.get("desktop_version") or ""), field="desktop_version")
    platform, architecture = normalize_desktop_target(
        payload.get("platform"), payload.get("architecture")
    )
    installer_path = _resolve_artifact_path(
        str(payload.get("installer_path") or ""),
        required=True,
        platform=platform,
        architecture=architecture,
    )
    assert installer_path is not None
    blockmap_path = _resolve_artifact_path(
        str(payload.get("blockmap_path") or ""),
        platform=platform,
        architecture=architecture,
    )
    metadata_path = _resolve_artifact_path(
        str(payload.get("metadata_path") or ""),
        platform=platform,
        architecture=architecture,
    )
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        release_row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if release_row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(release_row["status"]) != "draft":
            raise ReleaseServiceError(409, "desktop artifact metadata is immutable after draft validation")
        before = _desktop_for_connection(
            conn, release_id, platform=platform, architecture=architecture
        )
        artifact_id = str((before or {}).get("id") or f"desktop_release_{uuid.uuid4().hex}")
        values = {
            "desktop_version": desktop_version,
            "platform": platform,
            "architecture": architecture,
            "installer_path": str(installer_path),
            "installer_filename": str(payload.get("installer_filename") or installer_path.name).strip()[:500],
            "installer_size": max(0, int(payload.get("installer_size") or 0)),
            "installer_sha256": _normalize_hash(payload.get("installer_sha256"), algorithm="sha256", field="installer_sha256"),
            "installer_sha512": _normalize_hash(payload.get("installer_sha512"), algorithm="sha512", field="installer_sha512"),
            "installer_url": _validate_served_url(
                str(payload.get("installer_url") or ""), path=installer_path, kind="installer",
                platform=platform, architecture=architecture,
            ),
            "blockmap_path": str(blockmap_path or ""),
            "blockmap_size": max(0, int(payload.get("blockmap_size") or 0)),
            "blockmap_sha512": _normalize_hash(payload.get("blockmap_sha512"), algorithm="sha512", field="blockmap_sha512"),
            "blockmap_url": _validate_served_url(
                str(payload.get("blockmap_url") or ""), path=blockmap_path, kind="blockmap",
                platform=platform, architecture=architecture,
            ),
            "metadata_path": str(metadata_path or ""),
            "metadata_url": _validate_served_url(
                str(payload.get("metadata_url") or ""), path=metadata_path, kind="metadata",
                platform=platform, architecture=architecture,
            ),
            # Signature claims from the browser are deliberately not persisted as
            # proof.  Validation writes evidence from the local verifier instead.
            "signature_status": "unknown",
            "signer_subject": "",
        }
        if bool(blockmap_path) != bool(values["blockmap_url"]):
            raise ReleaseServiceError(422, "blockmap path and served URL must be supplied together")
        if bool(metadata_path) != bool(values["metadata_url"]):
            raise ReleaseServiceError(422, "metadata path and served URL must be supplied together")
        try:
            conn.execute(
                """
                INSERT INTO desktop_releases (
                    id, release_id, desktop_version, platform, architecture,
                    installer_path, installer_filename, installer_size,
                    installer_sha256, installer_sha512, installer_url,
                    blockmap_path, blockmap_size, blockmap_sha512, blockmap_url,
                    metadata_path, metadata_url, signature_status, signer_subject,
                    validation_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)
                ON CONFLICT(release_id, platform, architecture) DO UPDATE SET
                    desktop_version=excluded.desktop_version,
                    platform=excluded.platform,
                    architecture=excluded.architecture,
                    installer_path=excluded.installer_path,
                    installer_filename=excluded.installer_filename,
                    installer_size=excluded.installer_size,
                    installer_sha256=excluded.installer_sha256,
                    installer_sha512=excluded.installer_sha512,
                    installer_url=excluded.installer_url,
                    blockmap_path=excluded.blockmap_path,
                    blockmap_size=excluded.blockmap_size,
                    blockmap_sha512=excluded.blockmap_sha512,
                    blockmap_url=excluded.blockmap_url,
                    metadata_path=excluded.metadata_path,
                    metadata_url=excluded.metadata_url,
                    signature_status=excluded.signature_status,
                    signer_subject=excluded.signer_subject,
                    validation_json='{}',
                    updated_at=excluded.updated_at
                """,
                (
                    artifact_id,
                    release_id,
                    values["desktop_version"],
                    values["platform"],
                    values["architecture"],
                    values["installer_path"],
                    values["installer_filename"],
                    values["installer_size"],
                    values["installer_sha256"],
                    values["installer_sha512"],
                    values["installer_url"],
                    values["blockmap_path"],
                    values["blockmap_size"],
                    values["blockmap_sha512"],
                    values["blockmap_url"],
                    values["metadata_path"],
                    values["metadata_url"],
                    values["signature_status"],
                    values["signer_subject"],
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ReleaseServiceError(409, "desktop_version already belongs to another release for this target") from exc
        conn.execute(
            """
            UPDATE product_releases
            SET contains_desktop_update = 1, desktop_commit = ?, updated_at = ?
            WHERE id = ?
            """,
            (str(payload.get("desktop_commit") or release_row["desktop_commit"] or "")[:128], now, release_id),
        )
        after = _desktop_for_connection(
            conn, release_id, platform=platform, architecture=architecture
        )
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=artifact_id,
            actor=actor,
            action="set_desktop_artifact",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(payload.get("desktop_commit") or release_row["desktop_commit"] or ""),
        )
    return get_release(release_id)


def remove_desktop_artifact(
    release_id: str,
    *,
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    platform, architecture = normalize_desktop_target(platform, architecture)
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        release_row = conn.execute(
            "SELECT * FROM product_releases WHERE id = ?", (release_id,)
        ).fetchone()
        if release_row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(release_row["status"]) != "draft":
            raise ReleaseServiceError(409, "desktop artifact is immutable after draft validation")
        before = _desktop_for_connection(
            conn, release_id, platform=platform, architecture=architecture
        )
        if before is None:
            raise ReleaseServiceError(404, "desktop artifact not found")
        artifact_id = str(before["id"])
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=artifact_id,
            actor=actor,
            action="remove_desktop_artifact",
            reason=reason,
            before=before,
            git_commit=str(release_row["desktop_commit"] or ""),
        )
        conn.execute("DELETE FROM desktop_releases WHERE id = ?", (artifact_id,))
        remaining = conn.execute(
            "SELECT COUNT(1) FROM desktop_releases WHERE release_id = ?", (release_id,)
        ).fetchone()[0]
        conn.execute(
            """
            UPDATE product_releases
            SET contains_desktop_update = ?, desktop_commit = CASE WHEN ? = 0 THEN '' ELSE desktop_commit END,
                updated_at = ?
            WHERE id = ?
            """,
            (1 if remaining else 0, remaining, _now(), release_id),
        )
    return get_release(release_id)


def _hash_file(path: Path) -> tuple[int, str, str]:
    before_stat = path.stat()
    sha256 = hashlib.sha256()
    sha512 = hashlib.sha512()
    size = 0
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            size += len(chunk)
            sha256.update(chunk)
            sha512.update(chunk)
    after_stat = path.stat()
    if (
        before_stat.st_size != after_stat.st_size
        or before_stat.st_mtime_ns != after_stat.st_mtime_ns
    ):
        raise ReleaseServiceError(409, f"artifact changed while it was being validated: {path.name}")
    return size, sha256.hexdigest(), sha512.hexdigest()


def _verify_desktop_artifact(desktop: dict[str, Any]) -> dict[str, Any]:
    platform, architecture = normalize_desktop_target(
        desktop.get("platform"), desktop.get("architecture")
    )
    installer = _resolve_artifact_path(
        str(desktop.get("installer_path") or ""), required=True,
        platform=platform, architecture=architecture,
    )
    assert installer is not None
    if not installer.is_file():
        raise ReleaseServiceError(422, f"desktop installer does not exist: {installer.name}")
    installer_size, installer_sha256, installer_sha512 = _hash_file(installer)
    declared_size = int(desktop.get("installer_size") or 0)
    declared_sha256 = _normalize_hash(desktop.get("installer_sha256"), algorithm="sha256", field="installer_sha256")
    declared_sha512 = _normalize_hash(desktop.get("installer_sha512"), algorithm="sha512", field="installer_sha512")
    if declared_size and declared_size != installer_size:
        raise ReleaseServiceError(422, "desktop installer size does not match registered metadata")
    if declared_sha256 and declared_sha256 != installer_sha256:
        raise ReleaseServiceError(422, "desktop installer SHA-256 does not match registered metadata")
    if declared_sha512 and declared_sha512 != installer_sha512:
        raise ReleaseServiceError(422, "desktop installer SHA-512 does not match registered metadata")
    _validate_served_url(
        str(desktop.get("installer_url") or ""), path=installer, kind="installer", required=True,
        platform=platform, architecture=architecture,
    )

    if platform == "macos":
        if installer.suffix.lower() != ".dmg":
            raise ReleaseServiceError(422, "macOS manual installer must be a DMG file")
        if any(
            str(desktop.get(field) or "").strip()
            for field in ("blockmap_path", "blockmap_url", "metadata_path", "metadata_url")
        ):
            raise ReleaseServiceError(
                422,
                "unsigned macOS manual downloads cannot register auto-update metadata",
            )
        signature = {
            "status": "unsigned",
            "method": "manual_dmg",
            "signer_subject": "",
            "note": "manual install only; in-app auto-update is disabled",
        }
        return {
            "desktop_artifact_checked": True,
            "installer_size": installer_size,
            "installer_sha256": installer_sha256,
            "installer_sha512": installer_sha512,
            "blockmap_size": 0,
            "blockmap_sha512": "",
            "metadata": {},
            "metadata_signature_verification": None,
            "trust_mode": "manual_unsigned",
            "signature_enforced": False,
            "signature_verification": signature,
            "signature_status": "unsigned",
            "stored_signature_status": "unsigned",
            "auto_update_supported": False,
        }

    blockmap_size = 0
    blockmap_sha512 = ""
    blockmap_path = _resolve_artifact_path(
        str(desktop.get("blockmap_path") or ""), platform=platform, architecture=architecture
    )
    if blockmap_path is not None:
        if not blockmap_path.is_file():
            raise ReleaseServiceError(422, "registered blockmap does not exist")
        _validate_served_url(
            str(desktop.get("blockmap_url") or ""), path=blockmap_path, kind="blockmap", required=True,
            platform=platform, architecture=architecture,
        )
        blockmap_size, _, blockmap_sha512 = _hash_file(blockmap_path)
        if int(desktop.get("blockmap_size") or 0) not in {0, blockmap_size}:
            raise ReleaseServiceError(422, "blockmap size does not match registered metadata")
        declared_blockmap_sha = _normalize_hash(desktop.get("blockmap_sha512"), algorithm="sha512", field="blockmap_sha512")
        if declared_blockmap_sha and declared_blockmap_sha != blockmap_sha512:
            raise ReleaseServiceError(422, "blockmap SHA-512 does not match registered metadata")

    metadata_path = _resolve_artifact_path(
        str(desktop.get("metadata_path") or ""), platform=platform, architecture=architecture
    )
    metadata_document: dict[str, Any] | None = None
    if metadata_path is not None:
        if not metadata_path.is_file():
            raise ReleaseServiceError(422, "registered updater metadata does not exist")
        _validate_served_url(
            str(desktop.get("metadata_url") or ""), path=metadata_path, kind="metadata", required=True,
            platform=platform, architecture=architecture,
        )
        metadata_document = _load_updater_metadata(metadata_path)
    metadata_report = _validate_metadata_coherence(
        metadata_path,
        desktop,
        installer_sha512,
        document=metadata_document,
    )
    trust_mode = _desktop_release_trust_mode()
    required = _signature_required()
    detached_metadata_verification: dict[str, Any] | None = None
    has_detached_metadata = bool(
        metadata_document
        and (
            "kbSignedPayload" in metadata_document
            or "kbSignatures" in metadata_document
        )
    )
    if _detached_metadata_signature_required() or has_detached_metadata:
        assert metadata_document is not None
        detached_metadata_verification = _verify_detached_ed25519_metadata(
            metadata_document,
            desktop_version=str(desktop.get("desktop_version") or ""),
            installer_name=installer.name,
            installer_size=installer_size,
            installer_sha512=installer_sha512,
        )
    pe_unsigned_verification: dict[str, Any] | None = None
    if trust_mode == "detached_ed25519":
        assert metadata_document is not None
        pe_unsigned_verification = _verify_pe_certificate_directory_is_empty(installer)
        assert detached_metadata_verification is not None
        signature = dict(detached_metadata_verification)
        signature["pe_unsigned_verification"] = pe_unsigned_verification
    else:
        signature = _verify_windows_signature(installer)
        _enforce_expected_signer(signature)
        if required and signature["status"] != "valid":
            raise ReleaseServiceError(422, "a locally verified valid Windows code signature is required")
        if detached_metadata_verification is not None:
            signature["metadata_signature_verification"] = detached_metadata_verification
    return {
        "desktop_artifact_checked": True,
        "installer_size": installer_size,
        "installer_sha256": installer_sha256,
        "installer_sha512": installer_sha512,
        "blockmap_size": blockmap_size,
        "blockmap_sha512": blockmap_sha512,
        "metadata": metadata_report,
        "metadata_signature_verification": detached_metadata_verification,
        "trust_mode": trust_mode,
        "signature_enforced": required,
        "signature_verification": signature,
        "signature_status": signature["status"],
        "stored_signature_status": (
            signature["status"]
            if signature["status"] in {"unsigned", "valid", "invalid"}
            else "unknown"
        ),
    }


def _desktop_artifact_identity(desktop: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Capture a quick post-hash identity without holding the SQLite write lock."""

    result: dict[str, dict[str, int]] = {}
    for label, field in (
        ("installer", "installer_path"),
        ("blockmap", "blockmap_path"),
        ("metadata", "metadata_path"),
    ):
        path = _resolve_artifact_path(
            str(desktop.get(field) or ""),
            platform=str(desktop.get("platform") or DEFAULT_DESKTOP_PLATFORM),
            architecture=str(desktop.get("architecture") or DEFAULT_DESKTOP_ARCHITECTURE),
        )
        if path is None:
            continue
        try:
            stat = path.stat()
        except OSError as exc:
            raise ReleaseServiceError(409, f"artifact changed before publication: {path.name}") from exc
        result[label] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    return result


def _require_detached_unsigned_approval(
    release: dict[str, Any],
    desktop: dict[str, Any] | None,
    *,
    approve_unsigned_desktop_version: str,
    reason: str,
) -> None:
    if _desktop_release_trust_mode() != "detached_ed25519" or not bool(
        release.get("contains_desktop_update")
    ):
        return
    desktop_version = str((desktop or {}).get("desktop_version") or "")
    if not str(reason or "").strip():
        raise ReleaseServiceError(422, "a non-empty reason is required to approve an unsigned desktop release")
    if approve_unsigned_desktop_version != desktop_version:
        raise ReleaseServiceError(
            422,
            "approve_unsigned_desktop_version must exactly match the desktop version",
        )


def _ensure_unsigned_release_is_non_forcing(
    release: dict[str, Any] | sqlite3.Row,
    *,
    unsigned: bool,
) -> None:
    if not unsigned:
        return
    if str(release["update_policy"] or "") == "required":
        raise ReleaseServiceError(422, "unsigned desktop releases cannot use required update policy")
    if str(release["min_supported_desktop_version"] or ""):
        raise ReleaseServiceError(
            422,
            "unsigned desktop releases cannot set min_supported_desktop_version",
        )


def _unsigned_approval_evidence(
    actor: dict[str, Any],
    desktop_version: str,
    *,
    approved_at: str | None = None,
) -> dict[str, str]:
    normalized_actor = normalize_actor(actor)
    return {
        "desktop_version": desktop_version,
        "actor_type": normalized_actor["actor_type"],
        "actor_id": normalized_actor["actor_id"],
        "actor_name": normalized_actor["actor_name"],
        "approved_at": approved_at or _now(),
    }


def validate_release(
    release_id: str,
    *,
    actor: dict[str, Any],
    reason: str = "",
    approve_unsigned_desktop_version: str = "",
) -> dict[str, Any]:
    """Validate a draft, including potentially expensive artifact hashing.

    API callers must dispatch this synchronous function through a thread pool.
    """

    init_local_db()
    snapshot = get_release(release_id)
    if snapshot["status"] != "draft":
        raise ReleaseServiceError(409, "only draft releases can be validated")
    normalize_semver(str(snapshot["version"]))
    entries = list(snapshot.get("entries") or [])
    if not entries:
        raise ReleaseServiceError(422, "a release requires at least one update-log entry")
    _ensure_release_copy_is_user_facing(snapshot, entries)

    validation: dict[str, Any] = {
        "validated_at": _now(),
        "entry_count": len(entries),
        "desktop_artifact_checked": False,
        "signature_enforced": _signature_required(),
    }
    desktops = list(snapshot.get("desktop_releases") or [])
    windows_desktop = next(
        (
            item for item in desktops
            if item.get("platform") == "windows" and item.get("architecture") == "x64"
        ),
        None,
    )
    artifact_validations: dict[str, dict[str, Any]] = {}
    if bool(snapshot.get("contains_desktop_update")):
        if not desktops:
            raise ReleaseServiceError(422, "contains_desktop_update requires desktop artifact metadata")
        if windows_desktop is not None:
            _require_detached_unsigned_approval(
                snapshot,
                windows_desktop,
                approve_unsigned_desktop_version=approve_unsigned_desktop_version,
                reason=reason,
            )
            _ensure_unsigned_release_is_non_forcing(
                snapshot,
                unsigned=_desktop_release_trust_mode() == "detached_ed25519",
            )
        for desktop in desktops:
            target_key = f"{desktop['platform']}/{desktop['architecture']}"
            artifact_validation = _verify_desktop_artifact(desktop)
            if artifact_validation.get("trust_mode") == "detached_ed25519":
                artifact_validation["unsigned_desktop_approval"] = (
                    _unsigned_approval_evidence(actor, approve_unsigned_desktop_version)
                )
            artifact_validations[target_key] = artifact_validation
        validation["desktop_artifacts"] = artifact_validations
        # Preserve the old top-level evidence shape for Windows-only clients/tests.
        primary_validation = artifact_validations.get("windows/x64") or next(
            iter(artifact_validations.values())
        )
        validation.update(primary_validation)
        if primary_validation.get("trust_mode") == "detached_ed25519":
            validation["unsigned_desktop_approval"] = _unsigned_approval_evidence(
                actor, approve_unsigned_desktop_version
            )

    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "draft":
            raise ReleaseServiceError(409, "release changed while validation was running")
        _ensure_min_supported_is_offered(conn, row)
        _ensure_monotonic_desktop_version(conn, row)
        compared_release_fields = (
            "version",
            "display_version",
            "title",
            "summary",
            "channel",
            "update_policy",
            "min_supported_desktop_version",
            "force_after",
            "force_scope",
            "staging_percentage",
            "online_commit",
            "desktop_commit",
            "contains_desktop_update",
            "updated_at",
        )
        if any(row[name] != snapshot.get(name) for name in compared_release_fields) or (
            _entries_for_connection(conn, release_id) != entries
        ):
            raise ReleaseServiceError(409, "release draft changed while validation was running")
        current_desktops = _desktops_for_connection(conn, release_id)
        if bool(snapshot.get("contains_desktop_update")):
            compared_fields = (
                "id",
                "desktop_version",
                "installer_path",
                "installer_size",
                "installer_sha256",
                "installer_sha512",
                "installer_url",
                "blockmap_path",
                "blockmap_size",
                "blockmap_sha512",
                "blockmap_url",
                "metadata_path",
                "metadata_url",
                "signature_status",
                "updated_at",
            )
            expected_by_target = {
                (item.get("platform"), item.get("architecture")): item for item in desktops
            }
            current_by_target = {
                (item.get("platform"), item.get("architecture")): item for item in current_desktops
            }
            if expected_by_target.keys() != current_by_target.keys() or any(
                any(current_by_target[target].get(name) != desktop.get(name) for name in compared_fields)
                for target, desktop in expected_by_target.items()
            ):
                raise ReleaseServiceError(409, "desktop artifact changed while validation was running")
        for desktop in desktops:
            target_key = f"{desktop['platform']}/{desktop['architecture']}"
            artifact_validation = artifact_validations.get(target_key)
            if artifact_validation is None or not artifact_validation.get("desktop_artifact_checked"):
                continue
            conn.execute(
                """
                UPDATE desktop_releases
                SET installer_size = ?, installer_sha256 = ?, installer_sha512 = ?,
                    blockmap_size = ?, blockmap_sha512 = ?, signature_status = ?, signer_subject = ?,
                    validation_json = ?, updated_at = ?
                WHERE release_id = ? AND platform = ? AND architecture = ?
                """,
                (
                    artifact_validation["installer_size"],
                    artifact_validation["installer_sha256"],
                    artifact_validation["installer_sha512"],
                    artifact_validation["blockmap_size"],
                    artifact_validation["blockmap_sha512"],
                    artifact_validation["stored_signature_status"],
                    str(artifact_validation.get("signature_verification", {}).get("signer_subject") or ""),
                    _json(artifact_validation),
                    now,
                    release_id,
                    desktop["platform"],
                    desktop["architecture"],
                ),
            )
        conn.execute(
            """
            UPDATE product_releases
            SET status = 'validated', validation_json = ?, validated_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (_json(validation), now, now, release_id),
        )
        after_row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, after_row)
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=str((desktops[0] if desktops else {}).get("id") or ""),
            actor=actor,
            action="validate_release",
            reason=reason,
            before=snapshot,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def publish_release(
    release_id: str,
    *,
    actor: dict[str, Any],
    reason: str = "",
    approve_unsigned_desktop_version: str = "",
) -> dict[str, Any]:
    init_local_db()

    # Freeze a database snapshot first, then release the connection before the
    # potentially expensive 400 MB hash and Authenticode verification.  Holding
    # BEGIN IMMEDIATE during that work would block every task/project writer in
    # the shared SQLite database.
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "validated":
            raise ReleaseServiceError(409, "release must pass validation before publishing")
        before = _serialize_release(conn, row)
        publish_entries = _entries_for_connection(conn, release_id)
        if not publish_entries:
            raise ReleaseServiceError(422, "a release requires at least one update-log entry")
        _ensure_release_copy_is_user_facing(before, publish_entries)
        desktop_snapshots = _desktops_for_connection(conn, release_id)
        windows_desktop_snapshot = next(
            (
                item for item in desktop_snapshots
                if item.get("platform") == "windows" and item.get("architecture") == "x64"
            ),
            None,
        )
        if bool(row["contains_desktop_update"]) and not desktop_snapshots:
            raise ReleaseServiceError(422, "desktop release metadata is missing")
        if windows_desktop_snapshot is not None:
            _require_detached_unsigned_approval(
                before,
                windows_desktop_snapshot,
                approve_unsigned_desktop_version=approve_unsigned_desktop_version,
                reason=reason,
            )
            _ensure_unsigned_release_is_non_forcing(
                row,
                unsigned=bool(
                    str(windows_desktop_snapshot.get("signature_status") or "") == "unsigned"
                    or _desktop_release_trust_mode() == "detached_ed25519"
                ),
            )
        _ensure_monotonic_publish_version(conn, row)
        _ensure_min_supported_is_offered(conn, row)
        _ensure_monotonic_desktop_version(conn, row)

    publish_validation = dict(before.get("validation") or {})
    verified_by_target: dict[str, dict[str, Any]] = {}
    verified_identities: dict[str, dict[str, dict[str, int]]] = {}
    if bool(before.get("contains_desktop_update")):
        for desktop_snapshot in desktop_snapshots:
            target_key = f"{desktop_snapshot['platform']}/{desktop_snapshot['architecture']}"
            verified_by_target[target_key] = _verify_desktop_artifact(desktop_snapshot)
            verified_identities[target_key] = _desktop_artifact_identity(desktop_snapshot)

    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "validated":
            raise ReleaseServiceError(409, "release changed while publication was being verified")
        current_snapshot = _serialize_release(conn, row)
        if current_snapshot != before:
            raise ReleaseServiceError(409, "release changed while publication was being verified; validate again")
        if not _entries_for_connection(conn, release_id):
            raise ReleaseServiceError(422, "a release requires at least one update-log entry")
        desktops = _desktops_for_connection(conn, release_id)
        if bool(row["contains_desktop_update"]) and not desktops:
            raise ReleaseServiceError(422, "desktop release metadata is missing")
        _ensure_monotonic_publish_version(conn, row)
        _ensure_min_supported_is_offered(conn, row)
        _ensure_monotonic_desktop_version(conn, row)

        publish_revalidations: dict[str, dict[str, Any]] = {}
        for desktop in desktops:
            target_key = f"{desktop['platform']}/{desktop['architecture']}"
            verified = verified_by_target.get(target_key)
            if verified is None:
                raise ReleaseServiceError(409, "desktop target changed after publication verification")
            if _desktop_artifact_identity(desktop) != verified_identities.get(target_key):
                raise ReleaseServiceError(409, "desktop artifact changed after publication verification")
            publish_revalidation = {
                "validated_at": now,
                "installer_sha256": verified["installer_sha256"],
                "installer_sha512": verified["installer_sha512"],
                "blockmap_sha512": verified["blockmap_sha512"],
                "signature_verification": verified["signature_verification"],
            }
            if verified.get("trust_mode") == "detached_ed25519":
                publish_revalidation["unsigned_desktop_approval"] = (
                    _unsigned_approval_evidence(
                        actor,
                        approve_unsigned_desktop_version,
                        approved_at=now,
                    )
                )
            publish_revalidations[target_key] = publish_revalidation
            conn.execute(
                """
                UPDATE desktop_releases
                SET installer_size = ?, installer_sha256 = ?, installer_sha512 = ?,
                    blockmap_size = ?, blockmap_sha512 = ?, signature_status = ?, signer_subject = ?,
                    validation_json = ?, updated_at = ?
                WHERE release_id = ? AND platform = ? AND architecture = ?
                """,
                (
                    verified["installer_size"], verified["installer_sha256"], verified["installer_sha512"],
                    verified["blockmap_size"], verified["blockmap_sha512"], verified["stored_signature_status"],
                    str(verified.get("signature_verification", {}).get("signer_subject") or ""),
                    _json({"publish_revalidation": publish_revalidation, "publish_artifact": verified}),
                    now, release_id, desktop["platform"], desktop["architecture"],
                ),
            )
        if publish_revalidations:
            publish_validation["publish_revalidations"] = publish_revalidations
            publish_validation["publish_revalidation"] = (
                publish_revalidations.get("windows/x64")
                or next(iter(publish_revalidations.values()))
            )

        previous_rows = conn.execute(
            """
            SELECT * FROM product_releases
            WHERE channel = ? AND status IN ('published', 'paused') AND id != ?
            """,
            (row["channel"], release_id),
        ).fetchall()
        for previous in previous_rows:
            previous_before = _serialize_release(conn, previous)
            conn.execute(
                """
                UPDATE product_releases
                SET status = 'replaced', replaced_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, previous["id"]),
            )
            previous_after_row = conn.execute(
                "SELECT * FROM product_releases WHERE id = ?", (previous["id"],)
            ).fetchone()
            _audit(
                conn,
                release_id=str(previous["id"]),
                actor=actor,
                action="replace_release",
                reason=f"superseded by {row['version']}",
                before=previous_before,
                after=_serialize_release(conn, previous_after_row),
                git_commit=str(row["online_commit"] or ""),
            )
        release_date = str(row["release_date"] or "") or now[:10]
        conn.execute(
            """
            UPDATE product_releases
            SET status = 'published', published_at = ?, release_date = ?, paused_at = '',
                validation_json = ?, updated_at = ?
            WHERE id = ?
            """,
            (now, release_date, _json(publish_validation), now, release_id),
        )
        published_row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, published_row)
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=str(((after.get("desktop_releases") or [{}])[0]).get("id") or ""),
            actor=actor,
            action="publish_release",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def reopen_release_draft(
    release_id: str,
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"]) != "validated":
            raise ReleaseServiceError(409, "only validated, unpublished releases can be reopened")
        before = _serialize_release(conn, row)
        conn.execute(
            """
            UPDATE product_releases
            SET status = 'draft', validation_json = '{}', validated_at = '', updated_at = ?
            WHERE id = ?
            """,
            (now, release_id),
        )
        conn.execute(
            "UPDATE desktop_releases SET validation_json = '{}', updated_at = ? WHERE release_id = ?",
            (now, release_id),
        )
        updated = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, updated)
        _audit(
            conn,
            release_id=release_id,
            desktop_release_id=str((after.get("desktop_release") or {}).get("id") or ""),
            actor=actor,
            action="reopen_draft",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def set_release_paused(
    release_id: str,
    *,
    paused: bool,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    init_local_db()
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        status = str(row["status"])
        historical_desktop = status == "replaced" and bool(
            _desktops_for_connection(conn, release_id)
        )
        already_paused = bool(str(row["paused_at"] or ""))
        if paused:
            if status == "published":
                target = "paused"
            elif historical_desktop and not already_paused:
                # A desktop binary can remain the active updater target after
                # a newer online-only product release supersedes its owner.
                # Keep the product-history status while revoking the binary.
                target = "replaced"
            else:
                raise ReleaseServiceError(
                    409,
                    "only a published release or active historical desktop release can be paused",
                )
        else:
            if status == "paused":
                target = "published"
            elif historical_desktop and already_paused:
                target = "replaced"
            else:
                raise ReleaseServiceError(
                    409,
                    "only a paused release or revoked historical desktop release can be resumed",
                )
        if not paused and status == "paused":
            newer = conn.execute(
                """
                SELECT id FROM product_releases
                WHERE channel = ? AND status = 'published' AND id != ?
                LIMIT 1
                """,
                (row["channel"], release_id),
            ).fetchone()
            if newer is not None:
                raise ReleaseServiceError(409, "a newer published release prevents resuming this version")
        before = _serialize_release(conn, row)
        conn.execute(
            """
            UPDATE product_releases
            SET status = ?, paused_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (target, now if paused else "", now, release_id),
        )
        updated = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        after = _serialize_release(conn, updated)
        _audit(
            conn,
            release_id=release_id,
            actor=actor,
            action="pause_release" if paused else "resume_release",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def withdraw_replaced_release(
    release_id: str,
    *,
    actor: dict[str, Any],
    reason: str,
) -> dict[str, Any]:
    """Hide an invalid online-only historical release without deleting its audit trail.

    Published release contents stay immutable.  Withdrawal is deliberately
    narrower than pause/delete: a newer release must already have replaced the
    target, the target must never have owned a desktop artifact, and an operator
    reason is mandatory.  The admin record and append-only audit remain visible
    while public changelog/update queries stop offering the withdrawn record.
    """

    normalized_reason = str(reason or "").strip()
    if not normalized_reason:
        raise ReleaseServiceError(422, "withdrawal reason is required")
    init_local_db()
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        if str(row["status"] or "") != "replaced":
            raise ReleaseServiceError(409, "only a replaced historical release can be withdrawn")
        if str(row["withdrawn_at"] or ""):
            raise ReleaseServiceError(409, "release is already withdrawn")
        if bool(row["contains_desktop_update"]):
            raise ReleaseServiceError(409, "a desktop release cannot be withdrawn")
        if _desktops_for_connection(conn, release_id):
            raise ReleaseServiceError(409, "a release with a desktop artifact cannot be withdrawn")
        before = _serialize_release(conn, row)
        conn.execute(
            "UPDATE product_releases SET withdrawn_at = ?, updated_at = ? WHERE id = ?",
            (now, now, release_id),
        )
        updated = conn.execute(
            "SELECT * FROM product_releases WHERE id = ?", (release_id,)
        ).fetchone()
        after = _serialize_release(conn, updated)
        _audit(
            conn,
            release_id=release_id,
            actor=actor,
            action="withdraw_release",
            reason=normalized_reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def update_rollout(
    release_id: str,
    payload: dict[str, Any],
    *,
    actor: dict[str, Any],
    reason: str = "",
) -> dict[str, Any]:
    allowed = {
        "update_policy",
        "min_supported_desktop_version",
        "force_after",
        "force_scope",
        "staging_percentage",
    }
    unknown = set(payload) - allowed
    if unknown:
        raise ReleaseServiceError(422, f"unsupported rollout fields: {', '.join(sorted(unknown))}")
    fields = _normalized_release_fields(payload, partial=True)
    if not fields:
        raise ReleaseServiceError(422, "at least one rollout field is required")
    init_local_db()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        if row is None:
            raise ReleaseServiceError(404, "release not found")
        status = str(row["status"])
        historical_desktop = status == "replaced" and bool(
            _desktops_for_connection(conn, release_id)
        )
        if status not in {"validated", "published", "paused"} and not historical_desktop:
            raise ReleaseServiceError(409, "rollout policy can be changed only after validation")
        before = _serialize_release(conn, row)
        prospective = dict(row)
        prospective.update(fields)
        desktop = _desktop_for_connection(conn, release_id)
        _ensure_unsigned_release_is_non_forcing(
            prospective,
            unsigned=bool(
                desktop and str(desktop.get("signature_status") or "") == "unsigned"
            ),
        )
        fields["updated_at"] = _now()
        conn.execute(
            f"UPDATE product_releases SET {', '.join(f'{key} = ?' for key in fields)} WHERE id = ?",
            (*fields.values(), release_id),
        )
        updated = conn.execute("SELECT * FROM product_releases WHERE id = ?", (release_id,)).fetchone()
        _ensure_min_supported_is_offered(conn, updated)
        after = _serialize_release(conn, updated)
        _audit(
            conn,
            release_id=release_id,
            actor=actor,
            action="update_rollout",
            reason=reason,
            before=before,
            after=after,
            git_commit=str(after.get("online_commit") or ""),
        )
    return get_release(release_id)


def list_release_audits(
    *,
    release_id: str = "",
    page: int = 1,
    page_size: int = 50,
) -> dict[str, Any]:
    init_local_db()
    safe_page = max(1, int(page))
    safe_size = max(1, min(int(page_size), 200))
    where = "WHERE release_id = ?" if release_id else ""
    params: tuple[Any, ...] = (release_id,) if release_id else ()
    with get_connection() as conn:
        total = int(conn.execute(f"SELECT COUNT(1) FROM desktop_release_audits {where}", params).fetchone()[0])
        rows = conn.execute(
            f"""
            SELECT * FROM desktop_release_audits
            {where}
            ORDER BY datetime(created_at) DESC, rowid DESC
            LIMIT ? OFFSET ?
            """,
            (*params, safe_size, (safe_page - 1) * safe_size),
        ).fetchall()
    items: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["before"] = _load_json(item.pop("before_json", "{}"), {})
        item["after"] = _load_json(item.pop("after_json", "{}"), {})
        items.append(item)
    return {"items": items, "total": total, "page": safe_page, "page_size": safe_size}


def get_current_release(*, channel: str = "stable") -> dict[str, Any] | None:
    init_local_db()
    with get_connection() as conn:
        row = conn.execute(
            """
            SELECT * FROM product_releases
            WHERE channel = ? AND status IN ('published', 'paused') AND withdrawn_at = ''
            ORDER BY datetime(published_at) DESC, rowid DESC
            LIMIT 1
            """,
            (channel,),
        ).fetchone()
        return _serialize_release(conn, row) if row is not None else None


def get_latest_desktop_release(
    *,
    channel: str = "stable",
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> dict[str, Any] | None:
    """Return the newest released desktop binary, even after online-only releases.

    Product releases and desktop binaries intentionally have different cadences.
    An old client must still jump to the newest available binary when the latest
    product release contains only online code.
    """

    init_local_db()
    platform, architecture = normalize_desktop_target(platform, architecture)
    if platform == "macos":
        signature_filter = "AND d.signature_status IN ('valid', 'unsigned')"
    else:
        signature_filter = (
            "AND d.signature_status IN ('valid', 'unsigned')"
            if _desktop_release_trust_mode() == "detached_ed25519"
            else "AND d.signature_status = 'valid'"
        )
    with get_connection() as conn:
        row = conn.execute(
            f"""
            SELECT d.*, p.version AS product_version, p.display_version,
                   p.status AS product_release_status, p.published_at,
                   p.update_policy, p.min_supported_desktop_version,
                   p.force_after, p.force_scope, p.staging_percentage,
                   p.channel, p.title AS product_title
            FROM desktop_releases d
            JOIN product_releases p ON p.id = d.release_id
            WHERE p.channel = ?
              AND d.platform = ?
              AND d.architecture = ?
              AND p.status IN ('published', 'paused', 'replaced')
              AND p.paused_at = ''
              AND p.withdrawn_at = ''
              {signature_filter}
            ORDER BY datetime(p.published_at) DESC, p.rowid DESC
            LIMIT 1
            """,
            (channel, platform, architecture),
        ).fetchone()
    if row is None:
        return None
    return _serialize_desktop_row(row)


def public_release_snapshot(release: dict[str, Any] | None) -> dict[str, Any] | None:
    if release is None:
        return None
    init_local_db()
    with get_connection() as conn:
        result = _apply_public_release_copy(conn, dict(release))
    for key in (
        "validation",
        "online_commit",
        "created_by_actor_id",
        "created_by_actor_name",
        "created_by_actor_type",
        "desktop_commit",
    ):
        result.pop(key, None)
    result["entries"] = [
        {
            "section_title": str(entry.get("section_title") or ""),
            "section_type": str(entry.get("section_type") or "other"),
            "title": str(entry.get("title") or ""),
            "detail": str(entry.get("detail") or ""),
        }
        for entry in result.get("entries") or []
    ]
    def public_artifact(desktop: dict[str, Any]) -> dict[str, Any] | None:
        signature_status = str(desktop.get("signature_status") or "")
        trusted_statuses = {"valid", "unsigned"} if (
            desktop.get("platform") == "macos"
            or _desktop_release_trust_mode() == "detached_ed25519"
        ) else {"valid"}
        if signature_status not in trusted_statuses:
            return None
        public_desktop = dict(desktop)
        for key in (
            "installer_path",
            "blockmap_path",
            "metadata_path",
            "validation",
            "signer_subject",
        ):
            public_desktop.pop(key, None)
        return public_desktop

    desktops = [
        public
        for item in result.get("desktop_releases") or []
        if isinstance(item, dict) and (public := public_artifact(item)) is not None
    ]
    result["desktop_releases"] = desktops
    desktop = result.get("desktop_release")
    result["desktop_release"] = public_artifact(desktop) if isinstance(desktop, dict) else None
    return result


def public_desktop_snapshot(desktop: dict[str, Any] | None) -> dict[str, Any] | None:
    if desktop is None:
        return None
    result = dict(desktop)
    for key in (
        "installer_path",
        "blockmap_path",
        "metadata_path",
        "validation",
        "signer_subject",
    ):
        result.pop(key, None)
    return result


def _staging_eligible(release_id: str, installation_id: str, percentage: int) -> bool:
    if percentage >= 100:
        return True
    if percentage <= 0 or not installation_id:
        return False
    digest = hashlib.sha256(f"{release_id}:{installation_id}".encode("utf-8")).digest()
    bucket = int.from_bytes(digest[:8], "big") % 100
    return bucket < percentage


def get_update_policy(
    *,
    desktop_version: str = "",
    product_version: str = "",
    installation_id: str = "",
    channel: str = "stable",
    platform: str = DEFAULT_DESKTOP_PLATFORM,
    architecture: str = DEFAULT_DESKTOP_ARCHITECTURE,
) -> dict[str, Any]:
    platform, architecture = normalize_desktop_target(platform, architecture)
    current = get_current_release(channel=channel)
    if current is None:
        return {
            "available": False,
            "desktop_update_available": False,
            "reason": "no_published_release",
            "current_release": None,
        }
    desktop = get_latest_desktop_release(
        channel=channel, platform=platform, architecture=architecture
    )
    online_paused = str(current.get("status")) == "paused"
    target_desktop_version = str((desktop or {}).get("desktop_version") or "")
    desktop_owner_id = str((desktop or {}).get("release_id") or "")
    staging = int((desktop or {}).get("staging_percentage") or 0)
    eligible = bool(desktop) and _staging_eligible(desktop_owner_id, installation_id, staging)
    unsigned_desktop = bool(
        desktop and str(desktop.get("signature_status") or "") == "unsigned"
    )
    min_supported = "" if unsigned_desktop else str(
        (desktop or {}).get("min_supported_desktop_version") or ""
    )
    below_minimum = bool(
        desktop_version
        and min_supported
        and _version_is_older(desktop_version, min_supported)
    )
    rollout_eligible = eligible or below_minimum
    desktop_update = bool(
        platform == "windows"
        and desktop
        and rollout_eligible
        and _version_is_older(desktop_version, target_desktop_version)
    )
    manual_download = bool(
        platform == "macos"
        and desktop
        and rollout_eligible
        and _version_is_older(desktop_version, target_desktop_version)
    )
    online_update = bool(
        not online_paused
        and product_version
        and _version_is_older(product_version, str(current["version"]))
    )
    configured_policy = str((desktop or {}).get("update_policy") or "optional")
    if unsigned_desktop and configured_policy == "required":
        configured_policy = "recommended"
    effective_policy = configured_policy
    force_after = str((desktop or {}).get("force_after") or "")
    force_due = not bool(force_after)
    if force_after:
        try:
            deadline = datetime.fromisoformat(force_after.replace("Z", "+00:00"))
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            force_due = datetime.now(timezone.utc) >= deadline.astimezone(timezone.utc)
        except ValueError:
            force_due = False
    required = bool(desktop_update and (below_minimum or (configured_policy == "required" and force_due)))
    if configured_policy == "required" and not required:
        effective_policy = "recommended"
    reason = "update_available"
    if manual_download:
        reason = "manual_download_available"
    elif desktop_update:
        reason = "update_available"
    elif not desktop:
        reason = "release_paused" if online_paused else "online_only_release"
    elif not rollout_eligible:
        reason = "outside_staging_rollout" if installation_id else "installation_id_required"
    elif not _version_is_older(desktop_version, target_desktop_version):
        reason = "desktop_current"
    elif online_paused:
        reason = "release_paused"
    return {
        "available": bool(online_update or desktop_update or manual_download),
        "online_update_available": online_update,
        "desktop_update_available": desktop_update,
        "manual_download_available": manual_download,
        "reason": reason,
        "configured_policy": configured_policy,
        "effective_policy": "required" if required else effective_policy,
        "required": required,
        "force_due": force_due,
        "force_after": force_after,
        "force_scope": str((desktop or {}).get("force_scope") or "local_features"),
        "min_supported_desktop_version": min_supported,
        "below_minimum": below_minimum,
        "staging_percentage": staging,
        "staging_eligible": eligible,
        "minimum_version_rollout_override": bool(below_minimum and not eligible),
        "target_product_version": str(current["version"]),
        "target_desktop_version": target_desktop_version,
        "target_platform": platform,
        "target_architecture": architecture,
        "desktop_release": public_desktop_snapshot(desktop),
        "current_release": public_release_snapshot(current),
    }


def _event_pseudonym(value: str, *, purpose: str) -> str:
    secret = os.getenv("APP_DESKTOP_EVENT_HMAC_KEY", "").strip()
    production = os.getenv("APP_ENV", "").strip().lower() in {"production", "prod"}
    if production and not secret:
        raise ReleaseServiceError(503, "desktop update telemetry is not configured")
    message = f"{purpose}:{value}".encode("utf-8")
    if secret:
        return hmac.new(secret.encode("utf-8"), message, hashlib.sha256).hexdigest()
    # Local development remains usable, but production must configure the HMAC
    # secret above so installation values cannot be correlated with raw hashes.
    return hashlib.sha256(message if purpose != "installation" else value.encode("utf-8")).hexdigest()


def _validate_update_event_target(conn: sqlite3.Connection, to_version: str) -> None:
    if not to_version:
        raise ReleaseServiceError(422, "to_version is required for a desktop update event")
    row = conn.execute(
        """
        SELECT 1 FROM product_releases
        WHERE version = ? AND status IN ('published', 'paused', 'replaced') AND withdrawn_at = ''
        UNION ALL
        SELECT 1 FROM desktop_releases d JOIN product_releases p ON p.id = d.release_id
        WHERE d.desktop_version = ? AND p.status IN ('published', 'paused', 'replaced')
          AND p.withdrawn_at = ''
        LIMIT 1
        """,
        (to_version, to_version),
    ).fetchone()
    if row is None:
        raise ReleaseServiceError(422, "to_version is not a released update target")


def _enforce_update_event_rate_limit(conn: sqlite3.Connection, source_ip: str) -> None:
    limit = max(1, min(int(os.getenv("APP_DESKTOP_EVENT_RATE_LIMIT_PER_MINUTE", "120")), 10000))
    now = datetime.now(timezone.utc)
    window = now.strftime("%Y-%m-%dT%H:%M")
    bucket = _event_pseudonym(source_ip or "unknown", purpose="source")
    row = conn.execute(
        "SELECT event_count FROM desktop_update_event_rate_limits WHERE bucket_key = ? AND window_start = ?",
        (bucket, window),
    ).fetchone()
    count = int(row["event_count"] or 0) if row is not None else 0
    if count >= limit:
        raise ReleaseServiceError(429, "too many desktop update events; retry later")
    conn.execute(
        """
        INSERT INTO desktop_update_event_rate_limits (bucket_key, window_start, event_count)
        VALUES (?, ?, 1)
        ON CONFLICT(bucket_key, window_start) DO UPDATE SET event_count = event_count + 1
        """,
        (bucket, window),
    )


def record_update_event(payload: dict[str, Any], *, source_ip: str = "") -> dict[str, Any]:
    event = str(payload.get("event") or "").strip().lower()
    if event not in UPDATE_EVENTS:
        raise ReleaseServiceError(422, "unsupported desktop update event")
    installation_id = str(payload.get("installation_id") or "").strip()
    if not installation_id:
        raise ReleaseServiceError(422, "installation_id is required for desktop update telemetry")
    installation_hash = _event_pseudonym(installation_id, purpose="installation")
    from_version = normalize_semver(
        str(payload.get("from_version") or ""), field="from_version", allow_empty=True
    )
    to_version = normalize_semver(
        str(payload.get("to_version") or ""), field="to_version", allow_empty=True
    )
    occurred_at = str(payload.get("occurred_at") or "").strip() or _now()
    try:
        datetime.fromisoformat(occurred_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReleaseServiceError(422, "occurred_at must be an ISO-8601 timestamp") from exc
    event_id = f"desktop_update_event_{uuid.uuid4().hex}"
    idempotency_key = hashlib.sha256(
        f"{installation_hash}|{from_version}|{to_version}|{event}|{occurred_at}|{payload.get('error_code') or ''}".encode("utf-8")
    ).hexdigest()
    init_local_db()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _validate_update_event_target(conn, to_version)
        existing = conn.execute(
            "SELECT event_id FROM desktop_update_event_dedup WHERE idempotency_key = ?", (idempotency_key,)
        ).fetchone()
        if existing is not None:
            return {"id": str(existing["event_id"]), "accepted": True, "idempotent": True}
        _enforce_update_event_rate_limit(conn, source_ip)
        conn.execute(
            """
            INSERT INTO desktop_update_events (
                id, installation_id_hash, from_version, to_version, event,
                error_code, error_summary, occurred_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                installation_hash,
                from_version,
                to_version,
                event,
                str(payload.get("error_code") or "")[:128],
                str(payload.get("error_summary") or "")[:1000],
                occurred_at,
                _now(),
            ),
        )
        conn.execute(
            "INSERT INTO desktop_update_event_dedup (idempotency_key, event_id, created_at) VALUES (?, ?, ?)",
            (idempotency_key, event_id, _now()),
        )
    return {"id": event_id, "accepted": True, "idempotent": False}


def list_update_events(
    *,
    page: int = 1,
    page_size: int = 50,
    to_version: str = "",
    event: str = "",
) -> dict[str, Any]:
    init_local_db()
    safe_page = max(1, int(page))
    safe_size = max(1, min(int(page_size), 200))
    clauses: list[str] = []
    params: list[Any] = []
    if to_version:
        normalize_semver(to_version, field="to_version")
        clauses.append("to_version = ?")
        params.append(to_version)
    if event:
        if event not in UPDATE_EVENTS:
            raise ReleaseServiceError(422, "unsupported desktop update event")
        clauses.append("event = ?")
        params.append(event)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with get_connection() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(1) FROM desktop_update_events {where}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT id, installation_id_hash, from_version, to_version, event,
                   error_code, error_summary, occurred_at, created_at
            FROM desktop_update_events
            {where}
            ORDER BY datetime(occurred_at) DESC, rowid DESC
            LIMIT ? OFFSET ?
            """,
            (*params, safe_size, (safe_page - 1) * safe_size),
        ).fetchall()
        count_rows = conn.execute(
            f"""
            SELECT event, COUNT(1) AS count
            FROM desktop_update_events
            {where}
            GROUP BY event
            """,
            params,
        ).fetchall()
    counts = {str(row["event"]): int(row["count"]) for row in count_rows}
    successes = counts.get("install_succeeded", 0)
    failures = counts.get("install_failed", 0)
    decided = successes + failures
    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "counts": counts,
        "installation_success_rate": round(successes / decided, 4) if decided else None,
    }


def get_changelog_path() -> Path:
    return CHANGELOG_PATH if CHANGELOG_PATH.is_file() else LEGACY_CHANGELOG_PATH


def seed_public_changelog_from_bundle(seed_path: Path | None = None) -> int:
    """Seed sanitized user-facing 57-version public changelog bundle into an empty release DB."""

    bundle_file = Path(seed_path) if seed_path is not None else PUBLIC_CHANGELOG_SEED_PATH
    if not bundle_file.is_file():
        return 0
    bundle = json.loads(bundle_file.read_text(encoding="utf-8"))
    if bundle.get("schema") != "kb-ai-public-releases-sync/v1":
        return 0
    tables_data: dict[str, list[dict[str, Any]]] = bundle.get("tables") or {}
    releases_rows = tables_data.get("product_releases") or []
    if not releases_rows:
        return 0

    init_local_db()
    now = _now()
    guarded = (
        "product_releases",
        "product_release_entries",
        "product_release_public_overrides",
        "product_release_entry_public_overrides",
    )
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        placeholders = ",".join("?" for _ in guarded)
        trig_rows = conn.execute(
            f"SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN ({placeholders}) AND sql IS NOT NULL ORDER BY name ASC",
            guarded,
        ).fetchall()
        saved_trigs = [(str(r["name"]), str(r["sql"])) for r in trig_rows]
        for t_name, _ in saved_trigs:
            esc = t_name.replace('"', '""')
            conn.execute(f'DROP TRIGGER IF EXISTS "{esc}"')
        for tbl in reversed(guarded):
            conn.execute(f"DELETE FROM {tbl}")
        for tbl in guarded:
            rows = tables_data.get(tbl) or []
            if not rows:
                continue
            cols = [str(c[1]) for c in conn.execute(f"PRAGMA table_info({tbl})").fetchall()]
            col_sql = ", ".join(cols)
            val_sql = ", ".join("?" for _ in cols)
            ins_sql = f"INSERT INTO {tbl} ({col_sql}) VALUES ({val_sql})"
            for r in rows:
                conn.execute(ins_sql, [r.get(c) for c in cols])
        for meta in bundle.get("app_meta") or []:
            k = str(meta.get("key") or "")
            if k:
                conn.execute(
                    "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                    (k, str(meta.get("value") or ""), str(meta.get("updated_at") or now)),
                )
        conn.execute(
            "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (LEGACY_IMPORT_META_KEY, _json({"source": "public_changelog_seed.json", "count": len(releases_rows)}), now),
        )
        for _, t_sql in saved_trigs:
            conn.execute(t_sql)
    return len(releases_rows)


def _hash_file_pair(path: Path) -> tuple[int, str, str]:
    sha256 = hashlib.sha256()
    sha512 = hashlib.sha512()
    size = 0
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            sha256.update(chunk)
            sha512.update(chunk)
    return size, sha256.hexdigest(), sha512.hexdigest()


def _pick_newest_bundled_installer(directory: Path, pattern: re.Pattern[str]) -> tuple[str, Path] | None:
    if not directory.is_dir():
        return None
    resolved_dir = directory.resolve()
    candidates: list[tuple[Version, str, Path]] = []
    for entry in resolved_dir.iterdir():
        if not entry.is_file():
            continue
        match = pattern.fullmatch(entry.name)
        if not match:
            continue
        ver_str = match.group(1)
        if not SEMVER_PATTERN.fullmatch(ver_str):
            continue
        if not _is_safe_artifact_within_root(entry, resolved_dir):
            continue
        try:
            candidates.append((Version(ver_str), ver_str, entry if entry.is_symlink() else entry.resolve()))
        except InvalidVersion:
            continue
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    _, best_ver, best_path = candidates[0]
    return best_ver, best_path


def ensure_bundled_desktop_releases_registered() -> int:
    """Auto-register bundled Windows (.exe) and macOS (.dmg) installers when present on disk."""

    ensure_legacy_changelog_imported()
    win_root = _desktop_release_root("windows", "x64")
    mac_root = _desktop_release_root("macos", "arm64")

    win_found = _pick_newest_bundled_installer(
        win_root,
        re.compile(r"^KB-AI-Desktop-Setup-([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)\.exe$"),
    )
    mac_found = _pick_newest_bundled_installer(
        mac_root,
        re.compile(r"^KB-AI-Desktop-([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?)-mac-arm64\.dmg$"),
    )
    if win_found is None and mac_found is None:
        return 0

    init_local_db()
    with get_connection() as conn:
        owner = conn.execute(
            """
            SELECT id FROM product_releases
            WHERE channel = 'stable' AND status = 'published' AND paused_at = '' AND withdrawn_at = ''
            ORDER BY datetime(CASE WHEN published_at != '' THEN published_at ELSE created_at END) DESC,
                     rowid DESC
            LIMIT 1
            """
        ).fetchone()
        if owner is None:
            return 0
        owner_release_id = str(owner["id"])

        specs: list[dict[str, Any]] = []
        for platform, arch, found in (
            ("windows", "x64", win_found),
            ("macos", "arm64", mac_found),
        ):
            if found is None:
                continue
            found_ver, installer_path = found
            existing = conn.execute(
                """
                SELECT id, desktop_version, installer_path FROM desktop_releases
                WHERE platform = ? AND architecture = ?
                ORDER BY rowid DESC LIMIT 1
                """,
                (platform, arch),
            ).fetchone()
            if existing is not None:
                existing_path = Path(str(existing["installer_path"] or ""))
                try:
                    existing_newer_or_equal = Version(str(existing["desktop_version"])) >= Version(found_ver)
                except InvalidVersion:
                    existing_newer_or_equal = False
                if existing_path.is_file() and existing_path.name == installer_path.name and existing_newer_or_equal:
                    continue

            inst_size, inst_sha256, inst_sha512 = _hash_file_pair(installer_path)
            url_prefix = _desktop_release_url_prefix(platform, arch)
            installer_url = f"{url_prefix}/{installer_path.name}"

            blockmap_path_str = ""
            blockmap_size = 0
            blockmap_sha512 = ""
            blockmap_url = ""
            metadata_path_str = ""
            metadata_url = ""

            if platform == "windows":
                bm = installer_path.parent / f"{installer_path.name}.blockmap"
                if bm.is_file():
                    bm_size, _, bm_sha512 = _hash_file_pair(bm)
                    blockmap_path_str = str(bm.resolve())
                    blockmap_size = bm_size
                    blockmap_sha512 = bm_sha512
                    blockmap_url = f"{url_prefix}/{bm.name}"
                ym = installer_path.parent / "latest.yml"
                if ym.is_file():
                    metadata_path_str = str(ym.resolve())
                    metadata_url = f"{url_prefix}/{ym.name}"

            specs.append(
                {
                    "id": str(existing["id"]) if existing is not None else f"desktop_release_{uuid.uuid4().hex}",
                    "release_id": owner_release_id,
                    "desktop_version": found_ver,
                    "platform": platform,
                    "architecture": arch,
                    "installer_path": str(installer_path),
                    "installer_filename": installer_path.name,
                    "installer_size": inst_size,
                    "installer_sha256": inst_sha256,
                    "installer_sha512": inst_sha512,
                    "installer_url": installer_url,
                    "blockmap_path": blockmap_path_str,
                    "blockmap_size": blockmap_size,
                    "blockmap_sha512": blockmap_sha512,
                    "blockmap_url": blockmap_url,
                    "metadata_path": metadata_path_str,
                    "metadata_url": metadata_url,
                }
            )

        if not specs:
            return 0

        now = _now()
        guarded_tables = ("product_releases", "desktop_releases")
        conn.execute("BEGIN IMMEDIATE")
        trig_rows = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN (?, ?) AND sql IS NOT NULL ORDER BY name ASC",
            guarded_tables,
        ).fetchall()
        saved_trigs = [(str(r["name"]), str(r["sql"])) for r in trig_rows]
        for t_name, _ in saved_trigs:
            esc = t_name.replace('"', '""')
            conn.execute(f'DROP TRIGGER IF EXISTS "{esc}"')

        for item in specs:
            conn.execute(
                "DELETE FROM desktop_releases WHERE platform = ? AND architecture = ?",
                (item["platform"], item["architecture"]),
            )
            conn.execute(
                """
                INSERT INTO desktop_releases (
                    id, release_id, desktop_version, platform, architecture,
                    installer_path, installer_filename, installer_size,
                    installer_sha256, installer_sha512, installer_url,
                    blockmap_path, blockmap_size, blockmap_sha512, blockmap_url,
                    metadata_path, metadata_url, signature_status, signer_subject,
                    validation_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unsigned', '', '{}', ?, ?)
                """,
                (
                    item["id"],
                    item["release_id"],
                    item["desktop_version"],
                    item["platform"],
                    item["architecture"],
                    item["installer_path"],
                    item["installer_filename"],
                    item["installer_size"],
                    item["installer_sha256"],
                    item["installer_sha512"],
                    item["installer_url"],
                    item["blockmap_path"],
                    item["blockmap_size"],
                    item["blockmap_sha512"],
                    item["blockmap_url"],
                    item["metadata_path"],
                    item["metadata_url"],
                    now,
                    now,
                ),
            )

        conn.execute(
            """
            UPDATE product_releases
            SET contains_desktop_update = 1,
                staging_percentage = CASE WHEN staging_percentage <= 0 THEN 100 ELSE staging_percentage END,
                updated_at = ?
            WHERE id = ?
            """,
            (now, owner_release_id),
        )
        for _, t_sql in saved_trigs:
            conn.execute(t_sql)
    return len(specs)


def ensure_legacy_changelog_imported(path: Path | None = None) -> int:
    """Import the historical Markdown or public seed bundle exactly once."""

    from app.services.changelog_parser import parse_changelog

    init_local_db()
    with get_connection() as conn:
        marker = conn.execute(
            "SELECT 1 FROM app_meta WHERE key = ?", (LEGACY_IMPORT_META_KEY,)
        ).fetchone()
        existing_count = int(conn.execute("SELECT COUNT(1) FROM product_releases").fetchone()[0] or 0)
        if marker is not None:
            return 0
    source = Path(path) if path is not None else get_changelog_path()
    default_md = (PROJECT_ROOT / "CHANGELOG.md").resolve()
    if (
        existing_count == 0
        and PUBLIC_CHANGELOG_SEED_PATH.is_file()
        and source.is_file()
        and source.resolve() == default_md
    ):
        seeded = seed_public_changelog_from_bundle()
        if seeded > 0:
            return seeded
    if not source.is_file():
        return 0
    text = source.read_text(encoding="utf-8")
    parsed = parse_changelog(text)
    releases = list(parsed.get("releases") or [])
    imported = 0
    now = _now()
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        marker = conn.execute("SELECT value FROM app_meta WHERE key = ?", (LEGACY_IMPORT_META_KEY,)).fetchone()
        if marker is not None:
            return 0
        # Oldest first gives stable, monotonically increasing migration versions.
        for chronological_index, legacy in enumerate(reversed(releases), start=1):
            release_date = str(legacy.get("date") or "").strip()
            date_token = re.sub(r"[^0-9]", "", release_date)[:8] or f"{chronological_index:08d}"
            version = f"0.0.{chronological_index}+legacy.{date_token}"
            release_id = f"release_legacy_{date_token}_{chronological_index}"
            display_version = str(legacy.get("version") or version)
            published_at = f"{release_date}T00:00:00+08:00" if re.fullmatch(r"\d{4}-\d{2}-\d{2}", release_date) else now
            conn.execute(
                """
                INSERT OR IGNORE INTO product_releases (
                    id, version, display_version, title, summary, status, channel,
                    update_policy, staging_percentage, contains_desktop_update,
                    release_date, created_by_actor_type, created_by_actor_name,
                    created_at, updated_at, validated_at, published_at
                ) VALUES (?, ?, ?, ?, '', 'published', 'stable', 'optional', 100, 0,
                          ?, 'migration', ?, ?, ?, ?, ?)
                """,
                (
                    release_id,
                    version,
                    display_version,
                    f"{release_date} 更新",
                    release_date,
                    source.name,
                    published_at,
                    published_at,
                    published_at,
                    published_at,
                ),
            )
            entry_payloads: list[dict[str, Any]] = []
            for section_order, section in enumerate(legacy.get("sections") or []):
                for entry_order, entry in enumerate(section.get("entries") or []):
                    entry_payloads.append(
                        {
                            "section_title": str(section.get("title") or "更新内容"),
                            "section_type": str(section.get("type") or "other"),
                            "scope": "all",
                            "title": str(entry.get("title") or "更新"),
                            "detail": str(entry.get("detail") or ""),
                            "section_order": section_order,
                            "entry_order": entry_order,
                        }
                    )
            if not conn.execute(
                "SELECT 1 FROM product_release_entries WHERE release_id = ? LIMIT 1", (release_id,)
            ).fetchone():
                _insert_entries(conn, release_id, normalize_entries(entry_payloads), published_at)
            _audit(
                conn,
                release_id=release_id,
                actor={"actor_type": "migration", "actor_name": source.name},
                action="legacy_import",
                after={"version": version, "display_version": display_version, "date": release_date},
            )
            imported += 1
        conn.execute(
            """
            INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
            """,
            (LEGACY_IMPORT_META_KEY, _json({"source_sha256": hashlib.sha256(text.encode()).hexdigest(), "count": imported}), now),
        )
    return imported


def changelog_from_database() -> dict[str, Any] | None:
    from app.services.changelog_parser import public_timeline_version

    init_local_db()
    with get_connection() as conn:
        rows = conn.execute(
            """
            SELECT * FROM product_releases
            WHERE status IN ('published', 'paused', 'replaced') AND withdrawn_at = ''
            ORDER BY datetime(CASE WHEN published_at != '' THEN published_at ELSE created_at END) DESC,
                     rowid DESC
            """
        ).fetchall()
        if not rows:
            return None
        current_version = normalize_release_display_version(
            rows[0]["version"], rows[0]["display_version"]
        )
        releases: list[dict[str, Any]] = []
        total_entries = 0
        section_counts: dict[str, int] = {}
        for row in rows:
            release_override = _latest_release_public_override(conn, str(row["id"]))
            if release_override is not None and not bool(release_override.get("is_visible")):
                continue
            raw_entries = _entries_for_connection(conn, str(row["id"]))
            entries = _public_entries_for_connection(conn, raw_entries)
            if raw_entries and not entries:
                continue
            sections_by_key: dict[tuple[int, str, str], dict[str, Any]] = {}
            for entry in entries:
                key = (
                    int(entry.get("section_order") or 0),
                    str(entry.get("section_title") or "更新内容"),
                    str(entry.get("section_type") or "other"),
                )
                section = sections_by_key.setdefault(
                    key,
                    {"title": key[1], "type": key[2], "entries": []},
                )
                section["entries"].append(
                    {"title": str(entry.get("title") or ""), "detail": str(entry.get("detail") or "")}
                )
                total_entries += 1
                section_counts[key[2]] = section_counts.get(key[2], 0) + 1
            releases.append(
                {
                    "date": str(row["release_date"] or row["published_at"] or "")[:10],
                    "sections": list(sections_by_key.values()),
                }
            )
    release_count = len(releases)
    for index, release in enumerate(releases):
        release["version"] = public_timeline_version(release_count - index - 1)
    return {
        # Keep the top-level engine/product label on the immutable SemVer for
        # existing sidebar consumers. Only timeline rows use public numbering.
        "version": str(current_version),
        "latest_date": str(releases[0]["date"]) if releases else "",
        "total_entries": total_entries,
        "section_counts": section_counts,
        "releases": releases,
    }
