"""Audited one-time backfill for missing product changelog milestones."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.local_db import get_connection, init_local_db
from app.services.release_service import _audit, _insert_entries, normalize_entries


BACKFILL_META_KEY = "product_release_history_backfill_20260617_20260718_v1"

HISTORICAL_RELEASES: tuple[dict[str, Any], ...] = (
    {
        "id": "release_history_20260617_v1",
        "version": "0.0.617+legacy.20260617",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-06-17",
        "title": "配音方案与全球语种",
        "summary": "补录配音方案二和全球语种能力的重点更新。",
        "online_commit": "ec561d7a743e6036727736dda26716c833d32290",
        "entries": (
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "新增配音方案二",
                "detail": "支持参考音色克隆，可按不同内容选择合适的配音方案。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "支持全球多语种配音",
                "detail": "增加完整语种选择和中文化名称，支持跨语言口播与参考音色朗读。",
            },
            {
                "section_title": "体验优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "完善读音与语言设置",
                "detail": "优化多音字拼音提示、语种排序和配音设置界面，降低配置门槛。",
            },
        ),
    },
    {
        "id": "release_history_20260627_v1",
        "version": "0.0.627+legacy.20260627",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-06-27",
        "title": "多用户服务端与任务队列",
        "summary": "补录多用户服务端、后台队列和运营管理能力。",
        "online_commit": "550641bb309ece835ccbab0531574c2424ef0c3c",
        "entries": (
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "上线多用户服务端",
                "detail": "账号、项目、素材和任务按用户隔离，支持多人同时在线制作。",
            },
            {
                "section_title": "稳定性优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "耗时操作统一进入后台任务队列",
                "detail": "配音、数字人、字幕和封面等任务离开页面后仍会继续执行，并支持异常恢复。",
            },
            {
                "section_title": "性能优化",
                "section_type": "performance",
                "scope": "all",
                "title": "增加分队列并发与任务优先级",
                "detail": "不同类型任务按资源分流，交互操作可优先处理，提升多人并发稳定性。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "完善管理后台运营工具",
                "detail": "增加激活码、任务队列、执行日志和服务运行状态管理。",
            },
        ),
    },
    {
        "id": "release_history_20260701_v1",
        "version": "0.0.701+legacy.20260701",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-07-01",
        "title": "任务执行详情与进度",
        "summary": "补录任务日志、进度恢复和长任务阶段提示。",
        "online_commit": "ea22fee9ef2c5c6f0b0f7c29b104a47c3bf21971",
        "entries": (
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "增加任务实时执行详情",
                "detail": "用户可以查看当前处理阶段、后台执行记录和明确的失败原因。",
            },
            {
                "section_title": "稳定性优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "刷新后继续跟踪后台任务",
                "detail": "任务状态和进度持续保存，刷新页面或短暂断网后可自动恢复跟踪。",
            },
            {
                "section_title": "体验优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "优化长任务阶段提示",
                "detail": "数字人、视频转码等任务展示更准确的阶段和进度，等待过程更清晰。",
            },
        ),
    },
    {
        "id": "release_history_20260704_v1",
        "version": "0.0.704+legacy.20260704",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-07-04",
        "title": "上传体验、内容安全与桌面发布",
        "summary": "补录上传进度、内容安全和 PC 桌面发布能力。",
        "online_commit": "0b4aefdf02b25dfe611f3b4acb00c5930d28e731",
        "entries": (
            {
                "section_title": "体验优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "上传过程显示真实进度",
                "detail": "视频、音频、素材和模板上传统一显示百分比、速度与预计剩余时间。",
            },
            {
                "section_title": "安全更新",
                "section_type": "security",
                "scope": "all",
                "title": "增加图片和视频内容安全检测",
                "detail": "上传与发布前自动检查疑似违规画面，并在后台保留检测记录。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "desktop",
                "title": "PC 桌面端支持本机发布",
                "detail": "可调用本机浏览器完成账号扫码和视频发布，线上制作结果可继续在桌面端操作。",
            },
            {
                "section_title": "体验优化",
                "section_type": "improvement",
                "scope": "desktop",
                "title": "完善桌面安装与窗口适配",
                "detail": "优化安装包启动、应用图标和不同屏幕尺寸下的窗口显示。",
            },
        ),
    },
    {
        "id": "release_history_20260713_v1",
        "version": "0.0.713+legacy.20260713",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-07-13",
        "title": "字幕与封面编辑升级",
        "summary": "补录字幕时间轴、统一渲染和封面编辑能力。",
        "online_commit": "fe79b0ee8b40e0b2fd83fef3f28bdf265f3ce4b9",
        "entries": (
            {
                "section_title": "质量优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "提升字幕时间轴准确性",
                "detail": "改善停顿、空隙、换行和画中画场景下的字幕切分与对齐。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "字幕与封面统一渲染效果",
                "detail": "编辑预览、模板预览和最终成片使用同一套渲染结果，减少前后不一致。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "丰富字幕样式和动画",
                "detail": "支持智能换行、描边、阴影、关键词效果以及多种入场和退场动画。",
            },
            {
                "section_title": "体验优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "升级字幕与封面编辑交互",
                "detail": "支持更精准的拖拽、缩放、旋转、吸附和边界控制。",
            },
            {
                "section_title": "性能优化",
                "section_type": "performance",
                "scope": "all",
                "title": "加快封面字体加载",
                "detail": "按实际文字缓存所需字形，明显缩短大字体首次与重复生成时间。",
            },
        ),
    },
    {
        "id": "release_history_20260718_v1",
        "version": "0.0.718+legacy.20260718",
        "display_version": "kb-口播-1.5",
        "release_date": "2026-07-18",
        "title": "自动任务流水线与并发稳定性",
        "summary": "补录连续添加任务、多用户公平调度和并发稳定性优化。",
        "online_commit": "5b3f1631e2edab6125fc2d0ccfa38ce3d4429174",
        "entries": (
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "创作页支持连续添加任务",
                "detail": "可把当前设置加入任务队列，继续准备下一条内容，后台会自动完成后续制作。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "任务队列支持完整生命周期管理",
                "detail": "自动保存八步设置，并支持暂停、继续、取消、失败重试和执行日志查看。",
            },
            {
                "section_title": "稳定性优化",
                "section_type": "improvement",
                "scope": "all",
                "title": "增加多用户公平调度",
                "detail": "避免单个用户大量提交后长期占用资源，让不同用户的任务公平轮转。",
            },
            {
                "section_title": "功能更新",
                "section_type": "feature",
                "scope": "all",
                "title": "封面支持多个文字图层",
                "detail": "可自由添加、编辑、排列和单独设置多个文字内容。",
            },
            {
                "section_title": "性能优化",
                "section_type": "performance",
                "scope": "all",
                "title": "优化并发生成资源调度",
                "detail": "优化字幕合成、内容安全复核和显存调度，降低高并发任务失败风险。",
            },
        ),
    },
)


class ReleaseHistoryBackfillError(RuntimeError):
    """Raised when the backfill marker or deterministic rows conflict."""


def _manifest_sha256() -> str:
    payload = json.dumps(
        HISTORICAL_RELEASES,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _load_marker(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ReleaseHistoryBackfillError("historical changelog marker is invalid") from exc
    if not isinstance(value, dict):
        raise ReleaseHistoryBackfillError("historical changelog marker is invalid")
    return value


def _assert_applied_rows(conn: Any) -> None:
    for release in HISTORICAL_RELEASES:
        row = conn.execute(
            """
            SELECT version, display_version, release_date, status, title, summary, online_commit
            FROM product_releases WHERE id = ?
            """,
            (release["id"],),
        ).fetchone()
        if row is None:
            raise ReleaseHistoryBackfillError(
                f"historical changelog marker exists but {release['id']} is missing"
            )
        expected = (
            release["version"],
            release["display_version"],
            release["release_date"],
            "replaced",
            release["title"],
            release["summary"],
            release["online_commit"],
        )
        actual = tuple(
            row[key]
            for key in (
                "version",
                "display_version",
                "release_date",
                "status",
                "title",
                "summary",
                "online_commit",
            )
        )
        if actual != expected:
            raise ReleaseHistoryBackfillError(f"historical changelog row conflicts: {release['id']}")
        entry_rows = conn.execute(
            """
            SELECT section_title, section_type, scope, title, detail, section_order, entry_order
            FROM product_release_entries
            WHERE release_id = ?
            ORDER BY section_order ASC, entry_order ASC, rowid ASC
            """,
            (release["id"],),
        ).fetchall()
        expected_entries = sorted(
            normalize_entries(release["entries"]),
            key=lambda item: (item["section_order"], item["entry_order"]),
        )
        actual_entries = [dict(entry_row) for entry_row in entry_rows]
        if actual_entries != expected_entries:
            raise ReleaseHistoryBackfillError(
                f"historical changelog entries conflict: {release['id']}"
            )
        audit = conn.execute(
            """
            SELECT 1 FROM desktop_release_audits
            WHERE release_id = ? AND action = 'changelog_backfill'
            LIMIT 1
            """,
            (release["id"],),
        ).fetchone()
        if audit is None:
            raise ReleaseHistoryBackfillError(
                f"historical changelog audit is missing: {release['id']}"
            )


def plan_release_history_backfill() -> dict[str, Any]:
    """Return an idempotent plan without changing the database."""

    init_local_db()
    digest = _manifest_sha256()
    with get_connection() as conn:
        marker = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?", (BACKFILL_META_KEY,)
        ).fetchone()
        if marker is not None:
            stored = _load_marker(str(marker["value"] or ""))
            if str(stored.get("manifest_sha256") or "") != digest:
                raise ReleaseHistoryBackfillError("historical changelog manifest hash changed")
            _assert_applied_rows(conn)
            return {
                "status": "already_applied",
                "manifest_sha256": digest,
                "release_count": len(HISTORICAL_RELEASES),
                "entry_count": sum(len(item["entries"]) for item in HISTORICAL_RELEASES),
            }

        for release in HISTORICAL_RELEASES:
            conflict = conn.execute(
                "SELECT id FROM product_releases WHERE id = ? OR version = ?",
                (release["id"], release["version"]),
            ).fetchone()
            if conflict is not None:
                raise ReleaseHistoryBackfillError(
                    f"historical changelog identity already exists: {conflict['id']}"
                )
        return {
            "status": "ready",
            "manifest_sha256": digest,
            "release_count": len(HISTORICAL_RELEASES),
            "entry_count": sum(len(item["entries"]) for item in HISTORICAL_RELEASES),
            "dates": [item["release_date"] for item in HISTORICAL_RELEASES],
        }


def apply_release_history_backfill(*, git_commit: str, actor_name: str = "Codex") -> dict[str, Any]:
    """Insert the historical rows atomically and record append-only audits."""

    commit = str(git_commit or "").strip()
    if not commit:
        raise ReleaseHistoryBackfillError("git_commit is required")
    plan = plan_release_history_backfill()
    if plan["status"] == "already_applied":
        return plan

    digest = str(plan["manifest_sha256"])
    replaced_at = "2026-07-19T00:00:00+08:00"
    actor = {"actor_type": "migration", "actor_name": actor_name}
    with get_connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        marker = conn.execute(
            "SELECT value FROM app_meta WHERE key = ?", (BACKFILL_META_KEY,)
        ).fetchone()
        if marker is not None:
            stored = _load_marker(str(marker["value"] or ""))
            if str(stored.get("manifest_sha256") or "") != digest:
                raise ReleaseHistoryBackfillError("historical changelog manifest hash changed")
            _assert_applied_rows(conn)
            return {**plan, "status": "already_applied"}

        for release in HISTORICAL_RELEASES:
            conflict = conn.execute(
                "SELECT id FROM product_releases WHERE id = ? OR version = ?",
                (release["id"], release["version"]),
            ).fetchone()
            if conflict is not None:
                raise ReleaseHistoryBackfillError(
                    f"historical changelog identity already exists: {conflict['id']}"
                )
            published_at = f"{release['release_date']}T23:59:59+08:00"
            conn.execute(
                """
                INSERT INTO product_releases (
                    id, version, display_version, title, summary, status, channel,
                    update_policy, staging_percentage, online_commit,
                    contains_desktop_update, release_date, validation_json,
                    created_by_actor_type, created_by_actor_name,
                    created_at, updated_at, validated_at, published_at, replaced_at
                ) VALUES (?, ?, ?, ?, ?, 'replaced', 'stable', 'optional', 100, ?,
                          0, ?, '{}', 'migration', ?, ?, ?, ?, ?, ?)
                """,
                (
                    release["id"],
                    release["version"],
                    release["display_version"],
                    release["title"],
                    release["summary"],
                    release["online_commit"],
                    release["release_date"],
                    actor_name,
                    published_at,
                    published_at,
                    published_at,
                    published_at,
                    replaced_at,
                ),
            )
            entries = normalize_entries(release["entries"])
            _insert_entries(conn, release["id"], entries, published_at)
            _audit(
                conn,
                release_id=release["id"],
                actor=actor,
                action="changelog_backfill",
                reason="补齐 2026-06-16 至 2026-07-20 区间内缺失的重点更新节点",
                after={
                    "version": release["version"],
                    "display_version": release["display_version"],
                    "release_date": release["release_date"],
                    "entry_count": len(entries),
                },
                git_commit=commit,
            )

        marker_value = {
            "manifest_sha256": digest,
            "release_count": len(HISTORICAL_RELEASES),
            "entry_count": sum(len(item["entries"]) for item in HISTORICAL_RELEASES),
            "git_commit": commit,
        }
        conn.execute(
            "INSERT INTO app_meta (key, value, updated_at) VALUES (?, ?, datetime('now'))",
            (BACKFILL_META_KEY, json.dumps(marker_value, ensure_ascii=False, sort_keys=True)),
        )

    return {**plan, "status": "applied", "git_commit": commit}
